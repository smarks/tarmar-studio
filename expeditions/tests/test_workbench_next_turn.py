"""Next turn puts the workbench on the first fighter who can act (#545).

The turn before leaves the workbench on whoever acted last. These tests hold
Next turn to moving it to the first fighter in the new turn's order who can
act, with nothing chosen for them, and to moving nobody else's.
"""

from typing import Any

from characters.models import Character
from expeditions import combat, initiative, workbench
from expeditions.models import (
    KIND_INITIATIVE_ROLLED,
    Expedition,
    Pairing,
    Workbench,
)
from expeditions.panels import TURN_PANELS
from expeditions.seating import DEFENDING, seat_ref
from expeditions.services import ExpeditionRefusal
from expeditions.wording import words

from .helpers import LiveBoard
from .test_resolve import Named
from .test_workbench import WorkbenchPanelTestCase
from .test_workbench_resolve import ResolveTestCase

#: Initiative dice, in the table's order (Kael, Mira, the wolf), that put
#: Mira first; each test that turns on it holds the order kept to it.
MIRA_FIRST = ((2,), (6,), (1,))
#: What a draft holds of everything chosen after the actor, with nothing
#: chosen.
NOTHING_CHOSEN = ("", "", "", workbench.ARC_FRONT, None, 0)


def after_the_actor(draft: Workbench) -> tuple[Any, ...]:
    """What a draft holds of everything chosen after the actor."""
    return tuple(getattr(draft, field) for field in workbench.DRAFT_FIELDS[1:])


class NextTurnTestCase(LiveBoard, ResolveTestCase):
    def begin(self, *dice: tuple[int, ...]) -> None:
        """Next turn, its initiative rolled with the dice given, or with the
        site's own."""
        self.expedition.refresh_from_db()
        combat.next_turn(
            self.expedition.pk,
            self.game_master,
            self.expedition.turn,
            roller=Named(*dice) if dice else None,
        )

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
        """The workbench is on a fighter with nothing chosen for them, on
        the record and as it reads."""
        draft = self.draft()
        self.assertEqual(draft.actor, ref)
        self.assertEqual(after_the_actor(draft), NOTHING_CHOSEN)
        read = self.read()
        self.assertEqual(read.actor, ref)
        self.assertEqual((read.target, read.letter, read.response), ("", "", ""))
        self.assertEqual(read.actor_acted, "")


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
        """Mira rolls first, on the board of a live battle: the workbench
        goes where Next actor would."""
        self.on_a_live_board(self.mira)
        self.begin(*MIRA_FIRST)
        order = self.rolled_order()
        self.assertEqual(order[0], self.mira_ref)
        self.assert_on(order[1])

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

    def test_dice_held_are_let_go_first_and_do_not_hold_it_back(self):
        self.chosen(DEFENDING)
        self.state(self.hit())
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
        seen, held, asked = self.shown()
        self.begin(*MIRA_FIRST)
        lines = self.expedition.events.count()
        for press in (
            lambda: workbench.resolve_chosen(
                self.expedition.pk, self.game_master, seen, held, asked
            ),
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
            combat.next_turn(self.expedition.pk, self.game_master, 0)
        after = [getattr(self.draft(), field) for field in workbench.DRAFT_FIELDS]
        self.assertEqual(after, before)


class TheRollUndoneTest(NextTurnTestCase):
    def test_it_stays_on_the_same_fighter_undone_and_rolled_again(self):
        """Undo of the initiative, and a new roll, move nobody: whoever Next
        turn chose can still act, and nothing is lost to whoever now comes
        before them, whom Next actor goes round to."""
        self.begin(*MIRA_FIRST)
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
        answer = self.post("next_turn", {"turn": "0"})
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
