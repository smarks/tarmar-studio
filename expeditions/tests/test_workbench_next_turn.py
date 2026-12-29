"""Next turn puts the workbench on the first fighter who can act (#545).

The turn before leaves the workbench on whoever acted last. These tests hold
Next turn to moving it to the first fighter in the new turn's order who can
act, with nothing chosen for them, and to moving nobody else's.
"""

from typing import Any

from django.utils.html import escape

from characters.models import Character
from expeditions import action_due, combat, due, initiative, workbench
from expeditions.dice import HeldDie
from expeditions.models import (
    KIND_INITIATIVE_ROLLED,
    Expedition,
    Pairing,
    Workbench,
)
from expeditions.panels import TURN_PANELS
from expeditions.seating import DEFENDING, figure_ref, seat_ref
from expeditions.services import ExpeditionRefusal, MovedOn, live_fights
from expeditions.wording import words
from parties.models import PartyMembership

from .helpers import LiveBoard, action_shown, begin_next_turn, waits_for_initiative
from .older_release import hold_the_old_way
from .test_resolve import Named
from .test_workbench import WorkbenchPanelTestCase
from .test_workbench_resolve import ResolveTestCase

#: Initiative dice, in the table's order (Kael, Mira, the wolf), that put
#: Mira first; each test that turns on it holds the order kept to it.
MIRA_FIRST = ((2,), (6,), (1,))
#: Where the workbench writes what it waits for before anyone is chosen.
WAITS_FOR = "expedition-workbench-target-why-not"
#: What a draft holds of everything chosen after the actor, with nothing
#: chosen.
NOTHING_CHOSEN = ("", "", "", workbench.ARC_FRONT, None, 0)


def after_the_actor(draft: Workbench) -> tuple[Any, ...]:
    """What a draft holds of everything chosen after the actor."""
    return tuple(getattr(draft, field) for field in workbench.DRAFT_FIELDS[1:])


class NextTurnTestCase(LiveBoard, ResolveTestCase):
    def begin(self, *dice: tuple[int, ...]) -> None:
        """Next turn, and the initiative it asks for rolled with the dice
        given; none is rolled when none are."""
        self.next_turn()
        if dice:
            self.roll_initiative_as_shown(Named(*dice))

    def rolled_order(self) -> list[str]:
        order = initiative.of_turn(Expedition.objects.get(pk=self.expedition.pk))
        assert order is not None
        return [entry[initiative.REF] for entry in order]

    def actions_order(self) -> list[str]:
        return [
            seat_ref(seat)
            for seat in initiative.actions_order(
                combat.seats_at_the_table(self.expedition)
            )
        ]

    def fell_the_wolf(self) -> None:
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])

    def assert_on(self, ref: str) -> None:
        """The workbench is on a fighter with nothing chosen for them, as
        its draft is read and as the page reads it."""
        draft = workbench.draft_of(
            Expedition.objects.get(pk=self.expedition.pk), self.game_master
        )
        self.assertEqual(draft.actor, ref)
        self.assertEqual(after_the_actor(draft), NOTHING_CHOSEN)
        read = self.read()
        self.assertEqual(read.actor, ref)
        self.assertEqual((read.target, read.letter, read.response), ("", "", ""))
        self.assertEqual(read.actor_acted, "")


class WaitingForInitiativeTest(NextTurnTestCase):
    """While rolls for the turn's initiative are owed, nobody is chosen."""

    def waits(self) -> str:
        return waits_for_initiative()

    def read_by(self, game_master: Any) -> workbench.WorkbenchReading:
        return workbench.reading(
            Expedition.objects.get(pk=self.expedition.pk), game_master
        )

    def assert_says(self, sentence: str) -> None:
        """What the page says in place of the choices that wait for an
        actor; with none of its own to say, that one is to be chosen, or,
        with one chosen, a target. The rolls for initiative are named in
        full once, and in a few words wherever else they are waited for."""
        said = words().workbench
        read = self.read()
        self.assertEqual(read.unchosen_why_not, sentence)
        first = said.choose_target_first if read.actor else said.choose_actor_first
        rest = said.waits_too if sentence == self.waits() else sentence or first
        self.assertEqual(
            {
                read.options_why_not,
                read.responses_why_not,
                workbench.action_why_not(read),
            },
            {rest},
        )

    def owing(self) -> list[str]:
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        order = initiative.of_turn(expedition) or ()
        seats = combat.seats_at_the_table(expedition)
        return [
            seat_ref(seat)
            for seat in initiative.joined(seats, order, live_fights(expedition))
        ]

    def accept_all_but(self, last: str) -> None:
        """Accept every roll owed but one fighter's, Mira's a 6 and the rest
        1s."""
        owing = self.owing()
        due.ensure(
            Expedition.objects.get(pk=self.expedition.pk),
            self.game_master,
            roller=Named(*((6 if ref == self.mira_ref else 1,) for ref in owing)),
        )
        for ref in owing:
            if ref != last:
                self.accept(ref)

    def accept(self, ref: str) -> None:
        """Accept one fighter's roll as the page shows it."""
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        drawn = due.bench_drawn(expedition, self.game_master).initiative
        assert drawn is not None
        roll = drawn.rolls[self.owing().index(ref)]
        due.accept_initiative(
            self.expedition.pk,
            self.game_master,
            due.RollShown(roll.key, roll.value, roll.mark, roll.sends[due.ASKED]),
        )

    def test_the_last_to_owe_a_roll_falls_or_leaves_and_the_first_is_chosen(self):
        """No roll is kept to choose them on: they are read."""

        def leaves() -> None:
            PartyMembership.objects.filter(character=self.kael).delete()

        for last, gone in (
            (self.wolf_ref, self.fell_the_wolf),
            (self.kael_ref, leaves),
        ):
            with self.subTest(last=last):
                self.stand()
                self.begin()
                self.assertIn(last, self.owing())
                self.accept_all_but(last)
                self.assert_on("")
                self.assert_says(self.waits())
                gone()
                self.assert_on(self.mira_ref)
                self.assert_says("")

    def test_undone_it_waits_again_and_another_set_puts_it_on_another(self):
        self.begin(*MIRA_FIRST)
        self.assert_on(self.mira_ref)
        self.undo_the_turn_s_initiative()
        self.assert_on("")
        self.assert_says(self.waits())
        self.roll_initiative_as_shown(Named((6,), (1,), (1,)))
        self.assertEqual(self.rolled_order()[0], self.kael_ref)
        self.assert_on(self.kael_ref)

    def test_another_game_master_s_empty_workbench_is_left_empty(self):
        """And their next press, from the page they have, is taken."""
        another = self.create_dm(username="another-gm")
        Workbench.objects.create(expedition=self.expedition, game_master=another)
        self.begin()
        drawn = self.read_by(another)
        self.assertEqual(
            (drawn.actor, drawn.unchosen_why_not, drawn.options_why_not),
            ("", "", words().workbench.choose_actor_first),
        )
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.assertEqual(self.read_by(another).actor, "")
        workbench.choose(
            self.expedition.pk, another, drawn.mark, {"actor": self.wolf_ref}
        )
        self.assertEqual(self.read_by(another).actor, self.wolf_ref)

    def test_a_workbench_cleared_by_hand_stays_so_whoever_joins_and_rolls(self):
        self.begin(*MIRA_FIRST)
        self.choose(actor="")
        self.assert_on("")
        self.assert_says("")
        self.stand()
        self.assert_says("")
        self.roll_initiative_as_shown(Named((6,)))
        self.assert_on("")
        self.assert_says("")

    def test_one_who_joins_leaves_it_waiting_and_may_be_first(self):
        """Nothing chosen since Next turn, so it follows the table."""
        self.begin((1,), (1,), (1,))
        first = self.read().actor
        (newcomer,) = self.stand()
        self.assert_on("")
        self.assert_says(self.waits())
        self.roll_initiative_as_shown(Named((6,)))
        self.assertEqual(self.rolled_order()[0], figure_ref(newcomer.pk))
        self.assert_on(figure_ref(newcomer.pk))
        self.assertNotEqual(self.read().actor, first)

    def test_a_target_chosen_for_the_first_mover_keeps_them(self):
        """The choice stores who it was made for: a later Undo and another
        order leave them."""
        self.begin(*MIRA_FIRST)
        self.choose(target=self.wolf_ref)
        draft = self.draft()
        self.assertEqual(
            (draft.actor, draft.target, draft.first_mover_open),
            (self.mira_ref, self.wolf_ref, False),
        )
        self.undo_the_turn_s_initiative()
        self.roll_initiative_as_shown(Named((6,), (1,), (1,)))
        self.assertEqual(self.read().actor, self.mira_ref)

    def test_a_press_from_a_page_showing_the_one_before_is_refused(self):
        self.begin(*MIRA_FIRST)
        seen = self.read().mark
        self.undo_the_turn_s_initiative()
        waiting = self.read().mark
        self.roll_initiative_as_shown(Named((6,), (1,), (1,)))
        for mark in (seen, waiting):
            with self.assertRaises(MovedOn) as refused:
                workbench.choose(
                    self.expedition.pk,
                    self.game_master,
                    mark,
                    {"target": self.wolf_ref},
                )
            self.assertEqual(
                str(refused.exception), words().refusals.workbench_moved_on
            )
        self.assert_on(self.kael_ref)

    def test_one_who_acts_unchosen_gives_way_to_the_next(self):
        """A stance taken on the first mover's own card is their action."""
        self.begin(*MIRA_FIRST)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.mira_ref, DEFENDING, True
        )
        self.assert_on(self.rolled_order()[1])

    def test_a_game_master_who_began_the_turn_before_follows_into_this_one(self):
        """Untouched since their own Next turn, theirs is still open."""
        another = self.create_dm(username="another-gm")
        begin_next_turn(self.expedition.pk, another, 0)
        self.begin(*MIRA_FIRST)
        self.assertEqual(self.read_by(another).actor, self.mira_ref)

    def test_next_turn_leaves_nobody_chosen_and_says_why(self):
        self.chosen(DEFENDING)
        self.begin()
        self.assert_on("")
        read = self.read()
        self.assertEqual(read.unchosen_why_not, self.waits())
        self.assertEqual(read.target_why_not, self.waits())
        self.assertEqual([one.ref for one in read.actors], self.actions_order())

    def test_an_actor_may_be_chosen_meanwhile_and_the_rolls_do_not_move_them(self):
        """By Next actor, down the Actions order, or by hand."""
        self.begin()
        self.choose(actor=self.wolf_ref)
        self.assertEqual(self.read().unchosen_why_not, "")
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.assert_on(self.wolf_ref)
        self.begin()
        workbench.next_actor(self.expedition.pk, self.game_master, self.read().mark)
        self.assert_on(self.actions_order()[0])

    def test_once_the_only_foe_has_fallen_it_waits_for_nothing(self):
        self.begin()
        self.assert_says(self.waits())
        self.fell_the_wolf()
        standing = [ref for ref in self.actions_order() if ref != self.wolf_ref]
        self.assert_on(standing[0])
        self.assert_says("")

    def test_before_the_first_turn_nothing_waits_and_a_roll_moves_nobody(self):
        self.choose(actor=self.wolf_ref)
        self.choose(actor="")
        self.assertEqual(self.read().unchosen_why_not, "")
        self.roll_initiative_as_shown(Named(*MIRA_FIRST))
        self.assert_on("")
        self.assert_says("")

    def test_whoever_takes_the_last_roll_the_one_who_pressed_next_turn_is_moved(self):
        """And the workbench of the one who took it stays on their actor."""
        another = self.create_dm(username="another-gm")
        Workbench.objects.create(
            expedition=self.expedition, game_master=another, actor=self.wolf_ref
        )
        self.begin()
        self.roll_initiative_as_shown(Named(*MIRA_FIRST), actor=another)
        self.assert_on(self.mira_ref)
        self.assertEqual(self.read_by(another).actor, self.wolf_ref)


class TheFirstOfTheNewTurnTest(NextTurnTestCase):
    def test_it_goes_to_the_first_in_the_initiative_just_rolled(self):
        """The turn's own roll decides, not the Actions order nor the order
        of the turn before."""
        self.begin((6,), (1,), (2,))
        self.chosen(DEFENDING)
        self.assertEqual(self.draft().actor, self.wolf_ref)
        Character.objects.filter(pk=self.kael.pk).update(dexterity=17)
        Character.objects.filter(pk=self.mira.pk).update(dexterity=14)
        self.begin((1,), (6,), (1,))
        first = self.rolled_order()[0]
        self.assertEqual(first, self.mira_ref)
        self.assertNotEqual(first, self.actions_order()[0])
        self.assert_on(first)

    def test_after_the_last_of_a_turn_has_acted(self):
        """The issue's own case: the last to act stays chosen until Next
        turn, which moves on."""
        self.begin(*MIRA_FIRST)
        for ref in (self.kael_ref, self.mira_ref, self.wolf_ref):
            combat.set_stance(
                self.expedition.pk, self.game_master, ref, DEFENDING, True
            )
        self.choose(actor=self.wolf_ref)
        self.assertNotEqual(self.read().actor_acted, "")
        self.begin(*MIRA_FIRST)
        self.assertEqual(self.rolled_order()[0], self.mira_ref)
        self.assert_on(self.mira_ref)

    def test_with_no_initiative_to_roll_it_is_the_actions_order(self):
        """The one foe is down, so there is no fight to order; the one at the
        head of the Actions order is dead, and passed over."""
        Character.objects.filter(pk=self.mira.pk).update(dexterity=17)
        self.choose(actor=self.kael_ref)
        self.fell_the_wolf()
        self.begin()
        self.assertFalse(
            self.expedition.events.filter(kind=KIND_INITIATIVE_ROLLED).exists()
        )
        self.assertEqual(self.actions_order()[0], self.mira_ref)
        self.assert_on(self.mira_ref)
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.assertEqual(self.actions_order()[0], self.mira_ref)
        self.begin()
        self.assert_on(self.kael_ref)

    def test_one_a_live_battle_holds_is_passed_over(self):
        """Mira, at the head of the Actions order, is on the board of a live
        battle: she rolls nothing (issue #580), and the workbench goes to the
        first of the rest."""
        Character.objects.filter(pk=self.mira.pk).update(dexterity=17)
        self.assertEqual(self.actions_order()[0], self.mira_ref)
        self.on_a_live_board(self.mira)
        self.begin((1,), (6,))
        order = self.rolled_order()
        self.assertCountEqual(order, [self.kael_ref, self.wolf_ref])
        self.assert_on(order[0])

    def test_a_first_mover_taken_onto_a_live_board_since_is_passed_over(self):
        self.begin(*MIRA_FIRST)
        self.assert_on(self.mira_ref)
        self.on_a_live_board(self.mira)
        self.assert_on(self.rolled_order()[1])
        self.assertEqual(self.read().unchosen_why_not, "")

    def test_with_nobody_who_can_act_it_has_no_actor_and_says_the_turn_is_over(self):
        self.choose(actor=self.kael_ref)
        self.fell_the_wolf()
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            is_alive=False, death_cause="a fall"
        )
        before = self.read().unchosen_why_not
        self.begin()
        self.assert_on("")
        said = words().workbench.turn_over.format(
            next_turn=words().combat_panel.next_turn_button
        )
        self.assertEqual((before, self.read().unchosen_why_not), (said, said))

    def test_dice_held_the_old_way_do_not_hold_it_back(self):
        """The press lets them go first (combat_views.fight_endpoint)."""
        self.chosen(DEFENDING)
        hold_the_old_way(self.expedition.pk, self.game_master, HeldDie(self.hit()))
        combat.let_go_of_old_dice(self.expedition.pk, self.game_master)
        self.begin(*MIRA_FIRST)
        self.assertFalse(Pairing.objects.exists())
        self.assert_on(self.mira_ref)

    def test_a_game_master_who_never_chose_is_put_on_them_too(self):
        self.assertFalse(Workbench.objects.exists())
        self.begin(*MIRA_FIRST)
        self.assert_on(self.mira_ref)


class WhoseWorkbenchMovesTest(NextTurnTestCase):
    def test_another_game_master_s_keeps_what_they_chose_but_the_response(self):
        """The press is this Game Master's: the other's choices stand, less
        the response, which goes with the turn's stances."""
        letter = self.chosen(DEFENDING)
        another = self.create_dm(username="another-gm")
        Workbench.objects.update(game_master=another)
        self.begin(*MIRA_FIRST)
        self.assert_on(self.mira_ref)
        theirs = Workbench.objects.get(game_master=another)
        self.assertEqual(
            (theirs.actor, theirs.target, theirs.letter, theirs.response),
            (self.wolf_ref, self.kael_ref, letter, ""),
        )


class PagesDrawnBeforeTest(NextTurnTestCase):
    def test_a_workbench_drawn_before_the_turn_is_refused(self):
        self.chosen(DEFENDING)
        read = self.read()
        seen = read.mark
        thrown = action_due.reading(self.expedition, read)
        assert thrown is not None
        shown = action_shown(read, thrown)
        self.begin(*MIRA_FIRST)
        lines = self.expedition.events.count()
        for press in (
            lambda: action_due.accept(self.expedition.pk, self.game_master, shown, {}),
            lambda: workbench.choose(
                self.expedition.pk, self.game_master, seen, {"modifier": "1"}
            ),
            lambda: workbench.next_actor(self.expedition.pk, self.game_master, seen),
        ):
            with self.assertRaises(ExpeditionRefusal) as refused:
                press()
            self.assertEqual(
                str(refused.exception), words().refusals.workbench_moved_on
            )
        self.assertEqual(self.expedition.events.count(), lines)
        self.assert_on(self.mira_ref)

    def test_a_next_turn_refused_moves_nothing(self):
        self.begin(*MIRA_FIRST)
        self.chosen(DEFENDING)
        before = [getattr(self.draft(), field) for field in workbench.DRAFT_FIELDS]
        with self.assertRaises(ExpeditionRefusal):
            begin_next_turn(self.expedition.pk, self.game_master, 0)
        after = [getattr(self.draft(), field) for field in workbench.DRAFT_FIELDS]
        self.assertEqual(after, before)


class TheRollUndoneTest(NextTurnTestCase):
    def test_a_fighter_chosen_stays_undone_and_rolled_again(self):
        """Undo of the initiative, and a new roll, move nobody a Game Master
        chose: they can still act, and nothing is lost to whoever now comes
        before them, whom Next actor goes round to."""
        self.begin(*MIRA_FIRST)
        self.choose(actor="")
        self.choose(actor=self.mira_ref)
        self.undo_the_turn_s_initiative()
        self.assert_on(self.mira_ref)
        self.assertEqual(
            [choice.ref for choice in self.read().actors], self.actions_order()
        )
        self.roll_initiative_as_shown(Named((6,), (1,), (5,)))
        order = self.rolled_order()
        self.assertEqual(order[-1], self.mira_ref)
        self.assert_on(self.mira_ref)
        self.assertEqual(self.read().next_actor, order[0])


class NextTurnFromThePageTest(WorkbenchPanelTestCase):
    def test_the_answer_draws_the_workbench_on_the_first_fighter(self):
        self.post(
            "workbench_choose", {**self.form(self.bench()), "actor": self.wolf_ref}
        )
        answer = self.post_next_turn("0")
        self.assertEqual(answer.status_code, 200)
        panels = answer.json()["panels"]
        self.assertEqual(set(panels), set(TURN_PANELS))
        # Rolls for initiative are owed: nobody is chosen until they are in.
        bench = self.bench(panels["combat"])
        self.assertEqual(self.form(bench)["actor"], "")
        # What everything after the actor waits for is written in full once,
        # where Select target will be; the two boxes, still drawn, and the panel that
        # waits each say it in a few words.
        said = words().workbench
        waits = said.waits_for_initiative.format(next_actor=said.next_actor_button)
        self.assertEqual(panels["combat"].count(escape(waits)), 1)
        self.assertIn(f'id="{WAITS_FOR}">{escape(waits)}</p>', bench)
        self.assertNotIn('<select name="target"', bench)
        self.assert_the_action_waits(bench, said.waits_too)
        self.assertEqual(bench.count(f">{escape(said.waits_too)}</p>"), 3)
        for box in ("actor", "target"):
            self.assertIn(f'id="expedition-workbench-{box}-box"', bench)
        answer = self.post("roll_initiative", self.initiative_sent())
        self.assertEqual(answer.status_code, 200)
        panels = answer.json()["panels"]
        self.assertEqual(set(panels), set(TURN_PANELS))
        self.expedition.refresh_from_db()
        order = initiative.of_turn(self.expedition)
        assert order is not None
        bench = self.bench(panels["combat"])
        self.assertRegex(bench, rf'<option value="{order[0][initiative.REF]}" selected')
        self.assertEqual(self.form(bench)["target"], "")
        # The page just drawn is not stale: its next choice is taken.
        chosen = self.post(
            "workbench_choose", {**self.form(bench), "target": workbench.NOBODY}
        )
        self.assertEqual(chosen.status_code, 200)
