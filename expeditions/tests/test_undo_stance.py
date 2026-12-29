"""Undo of a Defend or a Dodge taken by hand (tarmar-studio #583).

The press takes the fighter's action, and letting the stance go does not give it
back. Undo does: the stance goes back as it was and the action is theirs again,
until the turn is over. No other stance's line is undone, nor one written before
a stance could be.
"""

from expeditions import combat, undo, workbench
from expeditions.models import (
    KIND_ACTION,
    KIND_STANCE,
    ExpeditionEvent,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.seating import (
    DEFENDING,
    DODGING,
    PRONE,
    TABLE_STATE_BEFORE,
)
from expeditions.services import ExpeditionRefusal
from expeditions.wording import words

from .helpers import (
    keeping_nothing,
    roll_member_save,
    start_over,
    survival_save_showing,
)
from .test_turn_end import TurnEndTestCase
from .test_workbench_resolve import DAMAGE_FACE


class UndoStanceTestCase(TurnEndTestCase):
    def acted(self) -> list[str]:
        """Who has a deed beside their name."""
        return [ref for ref, (_acting, deed, _cannot) in self.marks().items() if deed]

    def state_of(self, seat_of: str) -> dict[str, object]:
        """What the table keeps of the wolf, or of a member."""
        seat = (
            Seat.objects.filter(figure=self.wolf)
            if seat_of == self.wolf_ref
            else Seat.objects.filter(
                member=self.kael if seat_of == self.kael_ref else self.mira
            )
        ).first()
        return {} if seat is None else seat.table_state

    def offered(self) -> ExpeditionEvent | None:
        self.expedition.refresh_from_db()
        return undo.offer(self.expedition).event


class TheActionGoesBackTest(UndoStanceTestCase):
    def test_the_whole_story_of_a_defend_pressed_by_mistake(self) -> None:
        """On the last fighter to act it ends the turn; Undo takes back the
        press and not the blow before it, and the workbench is where it was."""
        self.strike(self.kael_ref, self.wolf_ref)
        self.strike(self.mira_ref, self.wolf_ref)
        self.choose(actor=self.wolf_ref)
        before = self.choose(actor=self.wolf_ref, target=self.kael_ref)
        blow = self.offered()
        self.takes(self.wolf_ref, DEFENDING)
        self.assertTrue(self.standing().is_over)

        offered = self.offered()
        assert offered is not None
        self.assertEqual(offered.kind, KIND_STANCE)
        self.undo_last()
        self.assertFalse(self.standing().is_over)
        self.assertEqual(self.refs_to_act(), [self.wolf_ref])
        self.assertEqual(self.state_of(self.wolf_ref), {})
        after = self.read()
        self.assertEqual((after.actor, after.target), (before.actor, before.target))
        self.assertEqual(after.actor_acted, "")
        self.assertEqual(self.acted(), [self.kael_ref, self.mira_ref])
        # The blow before it stands, and is what Undo offers next.
        self.assertEqual(self.offered(), blow)
        self.strike(self.wolf_ref, self.kael_ref)
        self.assertTrue(self.standing().is_over)

    def test_either_stance_of_either_kind_of_fighter(self) -> None:
        for ref in (self.kael_ref, self.wolf_ref):
            for stance in (DEFENDING, DODGING):
                with self.subTest(ref=ref, stance=stance):
                    self.takes(ref, stance)
                    self.assertEqual(self.acted(), [ref])
                    self.undo_last()
                    self.assertEqual((self.acted(), self.state_of(ref)), ([], {}))

    def test_one_corrected_goes_back_a_press_at_a_time(self) -> None:
        self.takes(self.kael_ref, DODGING)
        self.takes(self.kael_ref, DEFENDING)
        self.undo_last()
        self.assertEqual(self.state_of(self.kael_ref), {DODGING: True})
        self.assertEqual(self.acted(), [self.kael_ref])
        self.undo_last()
        self.assertEqual((self.state_of(self.kael_ref), self.acted()), ({}, []))

    def test_let_go_by_hand_first_the_action_still_goes_back(self) -> None:
        self.takes(self.kael_ref, DEFENDING)
        self.takes(self.kael_ref, DEFENDING, on=False)
        self.assertEqual(self.acted(), [self.kael_ref])
        line = self.undo_last()
        self.assertEqual((self.state_of(self.kael_ref), self.acted()), ({}, []))
        self.assertEqual(line.lines, [])

    def test_what_else_the_table_knows_of_them_is_left(self) -> None:
        self.takes(self.kael_ref, DEFENDING)
        self.takes(self.kael_ref, PRONE)
        self.undo_last()
        self.assertEqual(self.state_of(self.kael_ref), {PRONE: True})

    def test_the_seat_the_press_made_is_handed_back(self) -> None:
        self.assertFalse(Seat.objects.exists())
        self.takes(self.kael_ref, DEFENDING)
        self.assertTrue(Seat.objects.exists())
        self.undo_last()
        self.assertFalse(Seat.objects.exists())

    def test_a_response_goes_back_with_its_action(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
        self.assertCountEqual(self.acted(), [self.kael_ref, self.wolf_ref])
        self.assertEqual(self.state_of(self.wolf_ref), {DEFENDING: True})
        self.undo_last()
        self.assertEqual((self.acted(), self.state_of(self.wolf_ref)), ([], {}))

    def test_the_first_mover_nobody_chose_is_there_again(self) -> None:
        self.assertFalse(Workbench.objects.exists())
        self.takes(self.kael_ref, DEFENDING)
        self.assertEqual(self.read().actor, self.mira_ref)
        self.undo_last()
        self.assertEqual(self.read().actor, self.kael_ref)


class WithCombatEndedSinceTest(UndoStanceTestCase):
    def test_who_has_acted_and_who_is_next_are_as_they_were(self) -> None:
        self.strike(self.kael_ref, self.wolf_ref)
        self.takes(self.mira_ref, DEFENDING)
        acted, reading = self.acted(), self.read()
        self.assertEqual(acted, [self.kael_ref, self.mira_ref])
        combat.end_combat(self.expedition.pk, self.game_master)
        self.undo_last()
        self.assertEqual(self.acted(), acted)
        after = self.read()
        self.assertEqual((after.actor, after.target), (reading.actor, reading.target))
        # And the stance, whose turn is not over after all, goes back next.
        offered = self.offered()
        assert offered is not None
        self.assertEqual(offered.kind, KIND_STANCE)
        self.undo_last()
        self.assertEqual(self.acted(), [self.kael_ref])
        self.assertEqual(self.state_of(self.mira_ref), {})


class WhatStaysPassedOverTest(UndoStanceTestCase):
    def passes_over_in_silence(self) -> None:
        self.expedition.refresh_from_db()
        offered = undo.offer(self.expedition)
        assert offered.event is not None
        self.assertNotEqual(offered.event.kind, KIND_STANCE)
        self.assertEqual((offered.passed_over, offered.last_stands), ((), ""))

    def test_going_down_standing_up_and_letting_go(self) -> None:
        for stance, on in ((PRONE, True), (PRONE, False)):
            self.takes(self.kael_ref, stance, on)
            self.passes_over_in_silence()

    def test_one_written_before_it_could_be_undone(self) -> None:
        """The line as it was then written: no state before, not undoable."""
        self.takes(self.kael_ref, DEFENDING)
        line = ExpeditionEvent.objects.get(kind=KIND_STANCE)
        payload = {
            key: value
            for key, value in line.payload.items()
            if key != TABLE_STATE_BEFORE
        }
        ExpeditionEvent.objects.filter(pk=line.pk).update(
            payload=payload, undoable=False
        )
        self.passes_over_in_silence()
        self.assertEqual(self.acted(), [self.kael_ref])

    def test_once_its_turn_is_over(self) -> None:
        def next_turn() -> None:
            self.takes(self.mira_ref, DODGING)
            self.takes(self.wolf_ref, DODGING)
            line = combat.next_turn(self.expedition.pk, self.game_master, self.turn())
            keeping_nothing(line)

        def end_combat() -> None:
            line = combat.end_combat(self.expedition.pk, self.game_master)
            assert line is not None
            # As one from before Undo took it back, which stands.
            keeping_nothing(line)

        for over in (next_turn, end_combat):
            with self.subTest(over=over.__name__):
                self.takes(self.kael_ref, DEFENDING)
                over()
                self.expedition.refresh_from_db()
                offered = undo.offer(self.expedition)
                self.assertNotEqual(getattr(offered.event, "kind", None), KIND_STANCE)
                self.assertTrue(
                    any(
                        words().log.undo_passed_turn_over in reason
                        for reason in offered.passed_over
                    ),
                    offered.passed_over,
                )


class WhatStopsItTest(UndoStanceTestCase):
    def test_a_seal_on_the_character_holds_it(self) -> None:
        """A save failed since: the blows struck at the stance stand."""
        self.takes(self.kael_ref, DEFENDING)
        self.kael.fatigue_damage = self.kael.pools()[0] * 2
        self.kael.save(update_fields=["fatigue_damage"])
        with survival_save_showing(6, 6, 6):
            roll_member_save(self.expedition.pk, self.game_master, self.kael.pk)
        self.expedition.refresh_from_db()
        offered = undo.offer(self.expedition)
        self.assertTrue(offered.event is None or offered.event.kind != KIND_STANCE)
        sealed = [
            reason
            for reason in offered.passed_over
            if words().refusals.undo_sealed in reason
        ]
        self.assertEqual(len(sealed), 1, offered.passed_over)
        self.assertEqual(self.acted(), [self.kael_ref])

    def test_a_dead_monster_s_is_set_aside(self) -> None:
        self.takes(self.wolf_ref, DEFENDING)
        self.wolf.is_dead = True
        self.wolf.save(update_fields=["is_dead"])
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo_last()
        self.assertEqual(
            str(refused.exception),
            words().refusals.undo_dead.format(name=self.wolf_name),
        )
        offered = self.offered()
        self.assertTrue(offered is None or offered.kind != KIND_STANCE)


class WithDiceHeldTest(UndoStanceTestCase):
    """Kael's blow at the wolf, its first die held with a response, and a
    stance pressed on the wolf's card, in every order. The stance the response
    gives is provisional: only a blow resolved makes it the wolf's action."""

    def holds(self, response: str, attacker: str = "") -> None:
        """The first die of Kael's, or another's, held against the wolf, who
        answers with ``response``."""
        attacker = attacker or self.kael_ref
        self.choose(actor="")
        self.choose(actor=attacker)
        read = self.choose(actor=attacker, target=self.wolf_ref)
        letter = self.the_attack(read).letter
        for chosen in ("", response):
            self.choose(
                actor=attacker,
                target=self.wolf_ref,
                letter=letter,
                response=chosen,
            )
        self.state(self.hit())

    def starts_over(self) -> None:
        start_over(self.expedition.pk, self.game_master, Pairing.objects.get().pk)

    def resolves(self) -> None:
        self.state(DAMAGE_FACE)
        self.resolve_now()

    def assert_wolf(self, stance: str, *, acted: bool) -> None:
        """What the wolf holds, and whether its action is spent."""
        self.assertEqual(
            (self.state_of(self.wolf_ref), self.wolf_ref in self.acted()),
            ({stance: True} if stance else {}, acted),
        )

    def assert_waits_for_the_dice(
        self, kind: str = KIND_STANCE, attacker: str = "Kael"
    ) -> None:
        """Undo is stopped, says so before it is pressed, and takes nothing."""
        waits = words().refusals.undo_stance_dice_held.format(
            attacker=attacker, target=self.wolf_name
        )
        self.expedition.refresh_from_db()
        offered = undo.offer(self.expedition)
        assert offered.event is not None
        self.assertEqual((offered.event.kind, offered.why_not), (kind, waits))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.undo_last()
        self.assertEqual(str(refused.exception), waits)

    def test_pressed_then_held_the_dice_come_first(self) -> None:
        """They keep the stance to hand back, which is this line's: whether
        the response is another stance or none."""
        for response in (DEFENDING, workbench.RESPONSE_NONE):
            with self.subTest(response=response):
                self.takes(self.wolf_ref, DODGING)
                self.holds(response)
                self.assert_waits_for_the_dice()
                self.starts_over()
                self.assert_wolf(DODGING, acted=True)
                self.undo_last()
                self.assert_wolf("", acted=False)

    def test_pressed_then_held_with_the_stance_it_gave(self) -> None:
        """The dice changed no stance, so nothing waits for them."""
        self.takes(self.wolf_ref, DEFENDING)
        self.holds(DEFENDING)
        self.undo_last()
        self.assert_wolf("", acted=False)
        self.starts_over()
        self.assert_wolf("", acted=False)

    def test_pressed_then_held_then_resolved(self) -> None:
        self.takes(self.wolf_ref, DODGING)
        self.holds(DEFENDING)
        self.resolves()
        self.assert_wolf(DEFENDING, acted=True)
        self.undo_last()
        self.assert_wolf(DODGING, acted=True)
        self.undo_last()
        self.assert_wolf("", acted=False)

    def test_pressed_then_held_then_let_go_the_dice_still_come_first(self) -> None:
        """Whatever the wolf holds by then, the dice keep this line's stance:
        a Defend pressed later is the one they left, and they would hand the
        Dodge back in its place."""
        self.takes(self.wolf_ref, DODGING)
        self.holds(DEFENDING)
        self.takes(self.wolf_ref, DEFENDING, on=False)
        self.assert_waits_for_the_dice()
        self.takes(self.wolf_ref, DEFENDING)
        self.undo_last()
        self.assert_waits_for_the_dice()
        self.starts_over()
        self.undo_last()
        self.assert_wolf("", acted=False)

    def test_a_response_resolved_then_held_the_dice_come_first(self) -> None:
        """The same of a stance that was the response to a blow resolved."""
        self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
        self.holds(workbench.RESPONSE_NONE, self.mira_ref)
        self.assert_waits_for_the_dice(KIND_ACTION, "Mira")
        pairing = Pairing.objects.exclude(stated=[]).get()
        start_over(self.expedition.pk, self.game_master, pairing.pk)
        self.assert_wolf(DEFENDING, acted=True)
        self.undo_last()
        self.assert_wolf("", acted=False)

    def test_held_then_pressed_then_undone_first(self) -> None:
        """Undo is not stopped: the response's stance is back while its dice
        are held, and goes when they do."""
        self.holds(DEFENDING)
        self.assert_wolf(DEFENDING, acted=False)
        self.takes(self.wolf_ref, DODGING)
        self.assert_wolf(DODGING, acted=True)
        self.assertEqual(undo.offer(self.expedition).why_not, "")
        line = self.undo_last()
        self.assertEqual(line.lines, [])
        self.assert_wolf(DEFENDING, acted=False)
        self.starts_over()
        self.assert_wolf("", acted=False)

    def test_held_then_pressed_then_undone_then_resolved(self) -> None:
        self.holds(DEFENDING)
        self.takes(self.wolf_ref, DODGING)
        self.undo_last()
        self.resolves()
        self.assert_wolf(DEFENDING, acted=True)
        self.undo_last()
        self.assert_wolf("", acted=False)

    def test_held_then_pressed_then_started_over_first(self) -> None:
        """The case a review found: the response's stance never comes back."""
        self.holds(DEFENDING)
        self.takes(self.wolf_ref, DODGING)
        self.starts_over()
        self.assert_wolf(DODGING, acted=True)
        self.undo_last()
        self.assert_wolf("", acted=False)

    def test_held_then_pressed_then_resolved_first(self) -> None:
        """Another stance, and the dice held no longer fit it: Resolve is
        refused, and the same two ways out are left. The stance of the
        response, let go and pressed, and they do."""
        self.holds(DEFENDING)
        self.takes(self.wolf_ref, DODGING)
        with self.assertRaises(ExpeditionRefusal):
            self.resolves()
        self.assert_wolf(DODGING, acted=True)
        self.takes(self.wolf_ref, DEFENDING)
        self.resolves()
        self.assert_wolf(DEFENDING, acted=True)
        while self.wolf_ref in self.acted():
            self.undo_last()
        self.assert_wolf("", acted=False)

    def test_pressed_on_both_sides_of_the_dice(self) -> None:
        """The first press's Dodge is an action's, the response's Defend is
        not: whichever way the dice go, Undo of the second comes to the first."""
        for undone_first in (True, False):
            with self.subTest(undone_first=undone_first):
                self.takes(self.wolf_ref, DODGING)
                self.holds(DEFENDING)
                self.takes(self.wolf_ref, DODGING)
                if undone_first:
                    self.undo_last()
                    self.assert_wolf(DEFENDING, acted=True)
                    self.assert_waits_for_the_dice()
                    self.starts_over()
                else:
                    self.starts_over()
                    self.undo_last()
                self.assert_wolf(DODGING, acted=True)
                self.undo_last()
                self.assert_wolf("", acted=False)

    def test_held_then_pressed_and_let_go(self) -> None:
        for undone_first in (True, False):
            with self.subTest(undone_first=undone_first):
                self.holds(DEFENDING)
                self.takes(self.wolf_ref, DODGING)
                self.takes(self.wolf_ref, DODGING, on=False)
                for step in (
                    (self.undo_last, self.starts_over)
                    if undone_first
                    else (self.starts_over, self.undo_last)
                ):
                    step()
                self.assert_wolf("", acted=False)

    def test_held_with_no_response_then_the_other_pressed(self) -> None:
        """The dice took the Dodge away; the Defend pressed since is the whole
        of the wolf's stance, and starting over adds no Dodge to it."""
        for undone_first in (True, False):
            with self.subTest(undone_first=undone_first):
                self.takes(self.wolf_ref, DODGING)
                self.holds(workbench.RESPONSE_NONE)
                self.takes(self.wolf_ref, DEFENDING)
                if undone_first:
                    self.undo_last()
                    self.assert_wolf("", acted=True)
                    self.assert_waits_for_the_dice()
                    self.starts_over()
                else:
                    self.starts_over()
                    self.assert_wolf(DEFENDING, acted=True)
                    self.undo_last()
                self.assert_wolf(DODGING, acted=True)
                self.undo_last()
                self.assert_wolf("", acted=False)

    def test_a_response_resolved_then_held_then_the_other_pressed(self) -> None:
        """The same when the stance the dice took away was a response's."""
        for undone_first in (True, False):
            with self.subTest(undone_first=undone_first):
                self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
                self.holds(workbench.RESPONSE_NONE, self.mira_ref)
                self.takes(self.wolf_ref, DODGING)
                held = Pairing.objects.exclude(stated=[]).get()
                if undone_first:
                    self.undo_last()
                    self.assert_wolf("", acted=True)
                    self.assert_waits_for_the_dice(KIND_ACTION, "Mira")
                start_over(self.expedition.pk, self.game_master, held.pk)
                if not undone_first:
                    self.assert_wolf(DODGING, acted=True)
                    self.undo_last()
                self.assert_wolf(DEFENDING, acted=True)
                self.undo_last()
                self.assert_wolf("", acted=False)

    def test_a_blow_of_the_turn_before_brings_no_stance_back(self) -> None:
        """The blow took the wolf's Dodge away, and the turn has ended since,
        before Undo took a turn back: every stance ended with it."""
        self.takes(self.wolf_ref, DODGING)
        self.strike(self.kael_ref, self.wolf_ref, workbench.RESPONSE_NONE)
        self.assert_wolf("", acted=True)
        keeping_nothing(
            combat.end_turn(
                self.expedition.pk, self.game_master, self.turn(), self.standing().mark
            )
        )
        offered = self.offered()
        assert offered is not None
        self.assertEqual(offered.kind, KIND_ACTION)
        self.undo_last()
        self.assert_wolf("", acted=False)
