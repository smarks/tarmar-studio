"""What a fighter may do on the workbench without taking an action (issue
#597): which of them is offered when, what each does and leaves alone, the line
it writes and its undo, and the older lines that say the same things."""

import re
from typing import Any

from django.core.exceptions import PermissionDenied
from django.utils.html import escape

from characters.models import Character
from expeditions import action_due, action_view, combat, free_options, undo, workbench
from expeditions.models import (
    KIND_ACTION,
    KIND_READIED,
    KIND_STANCE,
    ActionDue,
    ExpeditionEvent,
    Seat,
)
from expeditions.panels import ACTION_PANELS, PANEL_COMBAT
from expeditions.seating import (
    DEFENDING,
    DODGING,
    LAST_SHOT_SPENT,
    NOBODY,
    PRONE,
    SEAT_ID,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    WEAPON,
    seated,
    weapon_kept,
)
from expeditions.services import PAYLOAD_CHARACTER, ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import (
    ON_THE_CARD,
    action_form,
    action_shown,
    boxes_in_use,
    do_freely,
    stopped_by_the_dead,
)
from .older_release import make_ready_on_the_card, set_stance_on_the_card
from .test_encounter_views import found
from .test_refine import form_fields
from .test_resolve import Named
from .test_turn_end import TurnEndTestCase
from .test_workbench_resolve import DAMAGE_FACE

STOP_DEFENDING = free_options.STOP_DEFENDING
STOP_DODGING = free_options.STOP_DODGING
GOES_DOWN = free_options.GOES_DOWN
READY_AGAIN = free_options.READY_AGAIN

#: The engine's letters for Defend, and for a fighter down standing up.
DEFEND = "k"
STAND_UP = "p"


class FreeOptionsTestCase(TurnEndTestCase):
    """Kael, then Mira, then the wolf, in the turn's order."""

    def faces(self, actor: str, target: str = NOBODY) -> workbench.WorkbenchReading:
        """An actor and whom they face, chosen."""
        self.choose(actor="")
        self.choose(actor=actor)
        return self.choose(actor=actor, target=target)

    def free(self, read: workbench.WorkbenchReading) -> list[str]:
        """The codes of those offered, in the page's order."""
        return [option.letter for option in read.options if option.is_free]

    def takes_freely(
        self, actor: str, code: str, target: str = NOBODY
    ) -> ExpeditionEvent:
        """Choose one of them and accept it, as a page just drawn would."""
        self.faces(actor, target)
        self.choose(actor=actor, target=target, letter=code)
        return self.resolve_now()

    def defends(self, actor: str, target: str) -> ExpeditionEvent:
        """Defend taken as the actor's action."""
        self.faces(actor, target)
        self.choose(actor=actor, target=target, letter=DEFEND)
        return self.resolve_now()

    def seat_of(self, ref: str) -> Seat | None:
        (seat,) = (
            seat
            for seat in combat.seats_at_the_table(self.expedition)
            if combat.seat_ref(seat) == ref
        )
        return Seat.objects.filter(pk=seat.pk).first()

    def state_of(self, ref: str) -> dict[str, Any]:
        seat = self.seat_of(ref)
        return {} if seat is None else seat.table_state

    def holds(self, ref: str, **state: Any) -> None:
        """What the table keeps of a fighter, written straight to it."""
        (seat,) = (
            seat
            for seat in combat.seats_at_the_table(self.expedition)
            if combat.seat_ref(seat) == ref
        )
        seat.table_state = state
        seat.save()

    def reloads(self, turns: int = 2) -> dict[str, Any]:
        """Kael's crossbow, shot, with turns of reloading left.

        Returns:
            The table state that keeps it.
        """
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": "light_crossbow", "quantity": 1}]
        )
        self.holds(self.kael_ref)
        seat = self.seat_of(self.kael_ref)
        assert seat is not None
        weapon = seated(seat, combat.ATTACKER_ID).weapon
        weapon.reload_turns_left = turns
        state = {WEAPON: weapon_kept(weapon), LAST_SHOT_SPENT: True}
        self.holds(self.kael_ref, **state)
        return state


class OnlyWhatWouldDoSomethingTest(FreeOptionsTestCase):
    def test_each_is_offered_exactly_while_it_would(self) -> None:
        for state, codes in (
            ({}, [GOES_DOWN]),
            ({DEFENDING: True}, [STOP_DEFENDING, GOES_DOWN]),
            ({DODGING: True}, [STOP_DODGING, GOES_DOWN]),
            ({PRONE: True}, []),
            ({PRONE: True, DEFENDING: True}, [STOP_DEFENDING]),
            ({LAST_SHOT_SPENT: True}, [GOES_DOWN, READY_AGAIN]),
        ):
            for ref in (self.kael_ref, self.wolf_ref):
                for target in (NOBODY, self.mira_ref):
                    with self.subTest(state=state, ref=ref, target=target):
                        self.holds(ref, **state)
                        self.assertEqual(self.free(self.faces(ref, target)), codes)

    def test_ready_again_says_what_it_would_do(self) -> None:
        said = words().free_options
        state = self.reloads()
        for kept, details in (
            (state, f"{said.ready_loads} {said.ready_last_shot}"),
            ({WEAPON: state[WEAPON]}, said.ready_loads),
            ({LAST_SHOT_SPENT: True}, said.ready_last_shot),
        ):
            with self.subTest(details=details):
                self.holds(self.kael_ref, **kept)
                (ready,) = (
                    option
                    for option in self.faces(self.kael_ref).options
                    if option.letter == READY_AGAIN
                )
                self.assertEqual(
                    (ready.name, ready.details), (said.ready_name, details)
                )

    def test_the_game_master_s_two_stand_apart_from_the_fighter_s_own(self) -> None:
        self.holds(self.kael_ref, **{DEFENDING: True, LAST_SHOT_SPENT: True})
        read = self.faces(self.kael_ref, self.wolf_ref)
        self.assertEqual(
            [option.letter for option in read.shown_calls], [GOES_DOWN, READY_AGAIN]
        )
        own = [option.letter for option in read.shown_options]
        self.assertIn(STOP_DEFENDING, own)
        self.assertFalse({GOES_DOWN, READY_AGAIN} & set(own))
        bench = self.bench_in(self.page())
        calls = found(
            r'<fieldset[^>]*id="expedition-workbench-calls".*?</fieldset>', bench
        )
        self.assertIn(escape(words().free_options.calls_legend), calls)
        self.assertEqual(
            re.findall(r'data-option="([^"]*)"', calls), [GOES_DOWN, READY_AGAIN]
        )
        self.assertNotRegex(calls, r"\bdisabled\b")

    def test_none_is_listed_until_a_target_or_nobody_is_chosen(self) -> None:
        self.holds(self.kael_ref, **{DEFENDING: True})
        self.choose(actor=self.kael_ref)
        self.assertEqual(self.read().options, ())
        self.assertNotIn("data-option=", self.bench_in(self.page()))

    def test_one_not_offered_is_refused(self) -> None:
        self.faces(self.kael_ref)
        for code in (STOP_DEFENDING, STOP_DODGING, READY_AGAIN):
            with (
                self.subTest(code=code),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.choose(actor=self.kael_ref, target=NOBODY, letter=code)
            self.assertEqual(
                str(refused.exception), words().refusals.workbench_option_not_offered
            )

    def test_the_dead_the_unconscious_and_one_in_a_battle_are_not_chosen(self) -> None:
        """The last with a save waiting: past the full pool, not yet dead."""

        def unconscious() -> None:
            self.the_wolf_falls()

        def dying() -> None:
            Character.objects.filter(pk=self.kael.pk).update(
                fatigue_damage=self.fatigue * 2
            )

        for out, ref in (
            (unconscious, self.wolf_ref),
            (dying, self.kael_ref),
            (lambda: self.dies(self.kael), self.kael_ref),
            (lambda: self.on_a_live_board(self.mira), self.mira_ref),
        ):
            out()
            with self.subTest(ref=ref):
                shown = [choice.ref for choice in self.read().shown_actors]
                self.assertNotIn(ref, shown)
                with self.assertRaises(ExpeditionRefusal):
                    self.choose(actor=ref)

    def test_before_anybody_has_rolled_for_initiative_they_are_offered_too(
        self,
    ) -> None:
        self.begins_the_next_turn()
        owed = set(self.initiative_shown())
        self.assertEqual(owed, {self.kael_ref, self.mira_ref, self.wolf_ref})
        self.takes_freely(self.mira_ref, GOES_DOWN)
        self.assertEqual(self.state_of(self.mira_ref), {PRONE: True})
        self.assertEqual(set(self.initiative_shown()), owed)

    def test_a_player_takes_none(self) -> None:
        self.game_master, by_right = self.player, self.game_master
        with self.assertRaises(PermissionDenied):
            do_freely(self.expedition.pk, self.player, self.kael_ref, GOES_DOWN)
        self.game_master = by_right
        self.assertEqual(self.state_of(self.kael_ref), {})


class ItTakesNoActionTest(FreeOptionsTestCase):
    def test_the_turn_and_the_two_chosen_are_where_they_were(self) -> None:
        for target in (NOBODY, self.wolf_ref):
            with self.subTest(target=target):
                self.holds(self.kael_ref, **{DEFENDING: True})
                self.faces(self.kael_ref, target)
                marks, still_to_act = self.marks(), self.refs_to_act()
                self.takes_freely(self.kael_ref, STOP_DEFENDING, target)
                read = self.read()
                self.assertEqual(
                    (read.actor, read.target, read.letter), (self.kael_ref, target, "")
                )
                self.assertEqual((read.actor_acted, self.marks()), ("", marks))
                self.assertEqual(self.refs_to_act(), still_to_act)
                # An action is still theirs to take.
                self.assertTrue([one for one in read.shown_options if not one.is_free])

    def test_letting_go_does_not_give_back_the_action_the_stance_took(self) -> None:
        self.defends(self.kael_ref, self.wolf_ref)
        read = self.faces(self.kael_ref, self.wolf_ref)
        self.assertEqual(self.free(read), [STOP_DEFENDING, GOES_DOWN])
        self.takes_freely(self.kael_ref, STOP_DEFENDING, self.wolf_ref)
        self.assertEqual(self.state_of(self.kael_ref), {})
        read = self.read()
        self.assertEqual((read.actor, self.free(read)), (self.kael_ref, [GOES_DOWN]))
        self.assertNotEqual(read.actor_acted, "")
        self.assertEqual(
            self.marks()[self.kael_ref][1], words().workbench.deed_defended
        )

    def test_one_who_has_acted_is_offered_these_alone_and_no_blow(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        read = self.faces(self.kael_ref, self.wolf_ref)
        self.assertEqual(
            [(option.letter, option.is_free) for option in read.options],
            [(GOES_DOWN, True)],
        )
        self.assertEqual(read.acted_note, words().workbench.acted_free_left)
        self.assertEqual((read.responses, read.facts_shown), ((), False))
        bench = self.bench_in(self.page())
        self.assertIn('id="expedition-workbench-calls"', bench)
        for gone in (
            'id="expedition-workbench-options"',
            'id="expedition-workbench-responses"',
            'id="expedition-action"',
            'name="arc"',
        ):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, bench)

    def test_no_dice_wait_for_one_who_has_acted_nor_once_the_turn_is_over(self) -> None:
        self.assertTrue(self.faces(self.kael_ref, self.wolf_ref).awaits_a_choice)
        self.strike(self.kael_ref, self.wolf_ref)
        self.assertFalse(self.faces(self.kael_ref, self.wolf_ref).awaits_a_choice)
        self.assertTrue(self.choose(actor="").awaits_a_choice)
        self.strike(self.mira_ref, self.wolf_ref)
        self.strike(self.wolf_ref, self.kael_ref)
        self.assertFalse(self.choose(actor="").awaits_a_choice)

    def test_with_nothing_left_it_says_so_and_offers_no_target(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        self.takes_freely(self.kael_ref, GOES_DOWN)
        read = self.read()
        self.assertEqual((read.actor, read.targets), (self.kael_ref, ()))
        nothing = words().workbench.acted_nothing_left.format(name="Kael")
        self.assertEqual(read.acted_note, nothing)
        bench = self.bench_in(self.page())
        self.assertIn(escape(nothing), bench)
        self.assertNotIn('id="expedition-workbench-target"', bench)
        self.assertNotIn('id="expedition-action"', bench)

    def test_once_the_turn_is_over_they_are_chosen_under_the_fold(self) -> None:
        self.everybody_acts()
        self.assertTrue(self.standing().is_over)
        event = self.takes_freely(self.wolf_ref, GOES_DOWN)
        self.assertEqual(event.kind, KIND_STANCE)
        self.assertEqual(self.state_of(self.wolf_ref), {PRONE: True})
        self.assertTrue(self.standing().is_over)

    def test_the_panel_has_accept_alone_and_the_press_draws_what_it_did(self) -> None:
        self.faces(self.kael_ref, self.wolf_ref)
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=GOES_DOWN)
        self.assertEqual(self.read().responses, ())
        panel = action_view.panel_of(self.expedition, self.read())
        self.assertEqual((panel.rows, panel.points, panel.effects), ((), None, ()))
        form = action_form(self.bench_in(self.page()))
        self.assertEqual(
            re.findall(r'<button[^>]*id="([^"]*)"', form), ["expedition-action-accept"]
        )
        self.assertNotRegex(form, r"<button[^>]* disabled")
        answer = self.post_json(self.url("action_accept"), form_fields(form))
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(
            answer.json()["said"],
            words().log.stance.format(
                name="Kael", stance=words().combat_panel.log_down
            ),
        )
        card = found(
            rf'<li class="expedition-fighter[^"]*" data-fighter="{self.kael_ref}">'
            r".*?</li>",
            answer.json()["panels"][PANEL_COMBAT],
        )
        self.assertIn(escape(words().combat_panel.down), card)

    def test_one_gone_down_may_stand_up_in_the_same_turn_as_their_action(self) -> None:
        self.takes_freely(self.kael_ref, GOES_DOWN, self.wolf_ref)
        read = self.read()
        self.assertEqual([option.letter for option in read.shown_options], [STAND_UP])
        self.assertEqual(self.free(read), [])
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=STAND_UP)
        event = self.resolve_now()
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertEqual(self.state_of(self.kael_ref), {})
        self.assertNotEqual(self.marks()[self.kael_ref][1], "")


class TheLineAndItsUndoTest(FreeOptionsTestCase):
    def test_each_line_keeps_the_whole_state_and_undo_puts_it_back(self) -> None:
        kept = {**self.reloads(), DEFENDING: True}
        dodges = {**kept, DODGING: True}
        del dodges[DEFENDING]
        said, log = words().combat_panel, words().log
        for state, code, gone, come, sentence in (
            (kept, STOP_DEFENDING, {DEFENDING}, {}, said.log_not_defending),
            (dodges, STOP_DODGING, {DODGING}, {}, said.log_not_dodging),
            (kept, GOES_DOWN, set(), {PRONE: True}, said.log_down),
            (kept, READY_AGAIN, {WEAPON, LAST_SHOT_SPENT}, {}, ""),
        ):
            with self.subTest(code=code):
                self.holds(self.kael_ref, **state)
                acted = self.acted()
                after = {
                    key: value for key, value in state.items() if key not in gone
                } | come
                event = self.takes_freely(self.kael_ref, code)
                self.assertEqual(self.state_of(self.kael_ref), after)
                seat = self.seat_of(self.kael_ref)
                assert seat is not None
                payload = event.payload
                self.assertEqual(
                    (payload[TABLE_STATE_BEFORE], payload[TABLE_STATE_AFTER]),
                    (state, after),
                )
                self.assertEqual(
                    (payload[SEAT_ID], payload[PAYLOAD_CHARACTER]),
                    (seat.pk, self.kael.pk),
                )
                self.assertIs(payload[combat.STANCE_TAKES_ACTION], False)
                self.assertEqual(
                    (event.kind, event.message),
                    (KIND_STANCE, log.stance.format(name="Kael", stance=sentence))
                    if sentence
                    else (KIND_READIED, log.readied.format(name="Kael")),
                )
                self.assertTrue(event.undoable)
                self.assertEqual(self.shown_undo(), event.sequence)
                self.assertEqual(self.undo_last().lines, [])
                self.assertEqual(self.state_of(self.kael_ref), state)
                self.assertEqual(self.acted(), acted)

    def acted(self) -> list[str]:
        return [ref for ref, (_acting, deed, _cannot) in self.marks().items() if deed]

    def test_undo_moves_no_workbench_and_hands_back_the_seat_it_saved(self) -> None:
        self.assertIsNone(self.seat_of(self.mira_ref))
        self.takes_freely(self.mira_ref, GOES_DOWN)
        self.assertIsNotNone(self.seat_of(self.mira_ref))
        self.faces(self.wolf_ref, self.kael_ref)
        self.undo_last()
        self.assertIsNone(self.seat_of(self.mira_ref))
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.wolf_ref, self.kael_ref))

    def test_a_stop_undone_after_another_stance_leaves_the_newer_one(self) -> None:
        """Never both: a fighter holds one stance at a time."""
        self.holds(self.wolf_ref, **{DEFENDING: True})
        line = self.takes_freely(self.wolf_ref, STOP_DEFENDING)
        self.holds(self.wolf_ref, **{DODGING: True})
        self.assertEqual(self.shown_undo(), line.sequence)
        undone = self.undo_last()
        self.assertEqual(self.state_of(self.wolf_ref), {DODGING: True})
        self.assertEqual(
            undone.lines, [words().log.undo_left_table.format(name=self.wolf_name)]
        )

    def test_after_the_turn_or_the_fight_has_ended_each_goes_back_in_its_turn(
        self,
    ) -> None:
        """The end first, and then what was done before it, the stance as it
        stood when each was done."""
        for ends in (
            lambda: combat.end_turn(
                self.expedition.pk, self.game_master, self.turn(), self.standing().mark
            ),
            lambda: combat.end_combat(self.expedition.pk, self.game_master),
        ):
            self.holds(self.kael_ref, **{DEFENDING: True})
            self.takes_freely(self.kael_ref, GOES_DOWN)
            self.takes_freely(self.kael_ref, STOP_DEFENDING)
            ends()
            for state in (
                {PRONE: True},
                {PRONE: True, DEFENDING: True},
                {DEFENDING: True},
            ):
                with self.subTest(state=state):
                    self.assertEqual(self.undo_last().lines, [])
                    self.assertEqual(self.state_of(self.kael_ref), state)

    def test_undo_stops_at_one_dead_since(self) -> None:
        for ref, dies in (
            (self.kael_ref, lambda: self.dies(self.kael)),
            (self.wolf_ref, self.the_wolf_dies),
        ):
            with self.subTest(ref=ref):
                line = self.takes_freely(ref, GOES_DOWN)
                dies()
                why = (
                    stopped_by_the_dead("Kael")
                    if ref == self.kael_ref
                    else stopped_by_the_dead(self.wolf_name, ON_THE_CARD)
                )
                self.assertEqual(undo.next_undo(self.expedition), (line, why))
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.undo_last()
                self.assertEqual(str(refused.exception), why)
                self.assertEqual(self.state_of(ref), {PRONE: True})

    def the_wolf_dies(self) -> None:
        self.wolf.is_dead = True
        self.wolf.save(update_fields=["is_dead"])


class TwoAtOnceTest(FreeOptionsTestCase):
    """Dice proposed on one Game Master's page while another changes how a
    fighter stands."""

    def test_the_other_page_s_blow_at_one_gone_down_is_chosen_again(self) -> None:
        """A blow at a fighter down is another option of the engine's. The
        dice of a blow chosen again are those that fell for it."""
        self.faces(self.kael_ref, self.wolf_ref)
        letter = self.the_attack(self.read()).letter
        for response in ("", workbench.RESPONSE_NONE):
            read = self.choose(
                actor=self.kael_ref,
                target=self.wolf_ref,
                letter=letter,
                response=response,
            )
        thrown = action_due.throw(
            self.expedition.pk,
            self.game_master,
            roller=Named((self.hit(),), (DAMAGE_FACE,)),
        )
        assert thrown is not None
        behind = action_shown(read, thrown)
        do_freely(
            self.expedition.pk,
            self.create_dm(username="second-gm"),
            self.wolf_ref,
            GOES_DOWN,
        )
        with self.assertRaises(MovedOn) as refused:
            action_due.accept(self.expedition.pk, self.game_master, behind, {})
        self.assertEqual(str(refused.exception), words().refusals.workbench_moved_on)
        self.assertEqual(self.kinds().count(KIND_ACTION), 0)
        letter = self.the_attack(self.read()).letter
        for response in ("", workbench.RESPONSE_NONE):
            read = self.choose(
                actor=self.kael_ref,
                target=self.wolf_ref,
                letter=letter,
                response=response,
            )
        now = action_due.reading(self.expedition, read)
        assert now is not None
        self.assertEqual(
            [(row.slot, row.total) for row in now.rows],
            [(row.slot, row.total) for row in thrown.rows],
        )
        self.assertEqual(ActionDue.objects.count(), 1)

    def test_the_other_page_s_blow_by_one_gone_down_is_not_struck(self) -> None:
        """A fighter down has no blow to strike: the page that shows one is
        drawn again, and nothing is written."""
        self.chosen()
        thrown = action_due.throw(
            self.expedition.pk,
            self.game_master,
            roller=Named((self.hit(),), (DAMAGE_FACE,)),
        )
        assert thrown is not None
        behind = action_shown(self.read(), thrown)
        line = do_freely(
            self.expedition.pk,
            self.create_dm(username="second-gm"),
            self.wolf_ref,
            GOES_DOWN,
        )
        with self.assertRaises(MovedOn) as refused:
            action_due.accept(self.expedition.pk, self.game_master, behind, {})
        self.assertEqual(str(refused.exception), words().refusals.workbench_moved_on)
        self.assertEqual(self.expedition.events.last(), line)
        # Taken back, the same dice are there for the same blow.
        self.undo_last()
        now = action_due.reading(self.expedition, self.read())
        assert now is not None
        self.assertEqual((now.key, now.rows), (thrown.key, thrown.rows))

    def test_pressed_twice_it_is_done_once(self) -> None:
        self.faces(self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=NOBODY, letter=GOES_DOWN)
        thrown = action_due.reading(self.expedition, read)
        assert thrown is not None
        shown = action_shown(read, thrown)
        action_due.accept(self.expedition.pk, self.game_master, shown, {})
        with self.assertRaises(MovedOn):
            action_due.accept(self.expedition.pk, self.game_master, shown, {})
        self.assertEqual(self.kinds().count(KIND_STANCE), 1)

    def test_a_press_from_a_page_of_another_turn_is_refused_in_words(self) -> None:
        """With the workbench as the next turn found it, and with the same
        choice made in the new turn on another page."""
        kinds = {
            GOES_DOWN: {},
            STOP_DEFENDING: {DEFENDING: True},
            STOP_DODGING: {DODGING: True},
            READY_AGAIN: {LAST_SHOT_SPENT: True},
        }
        for code, state in kinds.items():
            self.holds(self.kael_ref, **state)
            self.faces(self.kael_ref)
            self.choose(actor=self.kael_ref, target=NOBODY, letter=code)
            behind = form_fields(boxes_in_use(action_form(self.bench_in(self.page()))))
            combat.end_turn(
                self.expedition.pk, self.game_master, self.turn(), self.standing().mark
            )
            # A stance taken last turn is over by itself.
            self.holds(self.kael_ref, **state)
            lines = self.kinds()
            for again in (False, True):
                if again:
                    self.faces(self.kael_ref)
                    self.choose(actor=self.kael_ref, target=NOBODY, letter=code)
                with self.subTest(code=code, again=again):
                    self.assert_refused(
                        self.post_json(self.url("action_accept"), behind),
                        words().action_panel.no_rolls_moved_on
                        if again
                        else words().refusals.workbench_moved_on,
                        ACTION_PANELS,
                    )
                    self.assertEqual(self.state_of(self.kael_ref), state)
                    self.assertEqual(self.kinds(), lines)


class EveryLineOfThisReleaseTest(FreeOptionsTestCase):
    def test_every_stance_line_goes_back_by_the_one_path(self) -> None:
        """Whoever does it, seated already or not: none of its lines lacks
        what Undo needs, and none is read as an old card's."""
        codes = {
            GOES_DOWN: {},
            STOP_DEFENDING: {DEFENDING: True},
            STOP_DODGING: {DODGING: True},
            READY_AGAIN: {LAST_SHOT_SPENT: True},
        }
        guard = self.a_person("guard")
        for ref in (self.kael_ref, self.wolf_ref, combat.figure_ref(guard.pk)):
            for code, state in codes.items():
                with self.subTest(ref=ref, code=code):
                    self.holds(ref, **state)
                    if not state:
                        Seat.objects.filter(expedition=self.expedition).delete()
                    line = self.takes_freely(ref, code)
                    self.assertIn(line.kind, (KIND_STANCE, KIND_READIED))
                    self.assertIn(TABLE_STATE_AFTER, line.payload)
                    self.assertEqual(undo.next_undo(self.expedition), (line, ""))
                    self.assertEqual(self.undo_last().lines, [])
                    self.assertEqual(self.state_of(ref), state)
                    self.assertIs(self.seat_of(ref) is None, not state)


class LinesOfTheReleaseBeforeTest(FreeOptionsTestCase):
    """What a fighter's card wrote while it had buttons: test_undo_stance has
    the Defend and the Dodge."""

    def test_a_readied_line_is_undone_as_it_was(self) -> None:
        state = self.reloads()
        line = make_ready_on_the_card(
            self.expedition.pk, self.game_master, self.kael_ref
        )
        self.assertEqual(self.state_of(self.kael_ref), {})
        self.assertEqual(self.shown_undo(), line.sequence)
        self.undo_last()
        self.assertEqual(self.state_of(self.kael_ref), state)

    def test_the_rest_read_as_they_did_and_undo_stops_at_them(self) -> None:
        for stance, taken, held in (
            (PRONE, True, {}),
            (PRONE, False, {PRONE: True}),
            (DEFENDING, False, {DEFENDING: True}),
            (DODGING, False, {DODGING: True}),
        ):
            with self.subTest(stance=stance, taken=taken):
                self.holds(self.kael_ref, **held)
                line = set_stance_on_the_card(
                    self.expedition.pk, self.game_master, self.kael_ref, stance, taken
                )
                assert line is not None
                self.assertEqual(
                    undo.next_undo(self.expedition),
                    (line, words().refusals.undo_not_held),
                )
                self.assertEqual(self.marks()[self.kael_ref][1], "")
                self.assertIn(escape(line.message), self.page())
