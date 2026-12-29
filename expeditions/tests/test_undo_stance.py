"""Undo of a Defend or a Dodge taken by a button on a fighter's card
(tarmar-studio #583), as the release before #597 had them: its lines are still
in the log. What took their place is test_free_options's.

The press takes the fighter's action, and letting the stance go does not give it
back. Undo does: the stance goes back as it was and the action is theirs again,
until the turn is over. Undo stops at any other stance's line, and at one written
before a stance could be undone: neither holds what stood before it.
"""

from characters.models import Character
from expeditions import combat, falls, services, undo, workbench
from expeditions.dice import HeldDie
from expeditions.models import (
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
from expeditions.wording import words
from parties.models import seat_character

from .helpers import (
    ON_THE_CARD,
    press_undo,
    roll_member_save,
    set_stance,
    stopped_by_the_dead,
    survival_save_showing,
)
from .older_release import hold_the_old_way, set_stance_on_the_card
from .test_turn_end import TurnEndTestCase


class UndoStanceTestCase(TurnEndTestCase):
    def takes(self, ref: str, stance: str, on: bool = True) -> None:
        """Press a stance's button on a fighter's card, as it then was."""
        set_stance_on_the_card(self.expedition.pk, self.game_master, ref, stance, on)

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

    def assert_wolf(self, stance: str, *, acted: bool) -> None:
        """What the wolf holds, and whether its action is spent."""
        self.assertEqual(
            (self.state_of(self.wolf_ref), self.wolf_ref in self.acted()),
            ({stance: True} if stance else {}, acted),
        )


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

    def test_let_go_elsewhere_first_the_action_still_goes_back(self) -> None:
        self.takes(self.kael_ref, DEFENDING)
        Seat.objects.filter(member=self.kael).update(table_state={})
        self.assertEqual(self.acted(), [self.kael_ref])
        line = self.undo_last()
        self.assertEqual((self.state_of(self.kael_ref), self.acted()), ({}, []))
        self.assertEqual(line.lines, [])

    def test_another_stance_held_since_is_left_and_the_undo_says_so(self) -> None:
        self.takes(self.kael_ref, DEFENDING)
        Seat.objects.filter(member=self.kael).update(table_state={DODGING: True})
        line = self.undo_last()
        self.assertEqual(self.state_of(self.kael_ref), {DODGING: True})
        self.assertEqual(line.lines, [words().log.undo_left_table.format(name="Kael")])

    def test_what_else_the_table_knows_of_them_is_left(self) -> None:
        self.takes(self.kael_ref, DEFENDING)
        Seat.objects.filter(member=self.kael).update(
            table_state={DEFENDING: True, PRONE: True}
        )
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


class WhereItStopsTest(UndoStanceTestCase):
    def assert_stops(self) -> None:
        line = self.expedition.events.last()
        assert line is not None
        self.assertEqual(line.kind, KIND_STANCE)
        self.assert_undo_stops(line, words().refusals.undo_not_held)

    def test_going_down_standing_up_and_letting_go(self) -> None:
        for stance, on in (
            (PRONE, True),
            (PRONE, False),
            (DEFENDING, True),
            (DEFENDING, False),
        ):
            self.takes(self.kael_ref, stance, on)
            if (stance, on) != (DEFENDING, True):
                with self.subTest(stance=stance, on=on):
                    self.assert_stops()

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
        self.assert_stops()
        self.assertEqual(self.acted(), [self.kael_ref])

    def test_a_save_failed_since_comes_first(self) -> None:
        """A death: revived, their save goes back, and then the stance."""
        self.takes(self.kael_ref, DEFENDING)
        self.kael.fatigue_damage = self.kael.pools()[0] * 2
        self.kael.save(update_fields=["fatigue_damage"])
        with survival_save_showing(6, 6, 6):
            save = roll_member_save(self.expedition.pk, self.game_master, self.kael.pk)
        dead = stopped_by_the_dead(self.kael.name)
        self.assert_undo_stops(save, dead)
        services.revive_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.undo_last()
        self.undo_last()
        self.assertEqual((self.acted(), self.state_of(self.kael_ref)), ([], {}))

    def test_a_dead_monster_s_waits_until_it_is_revived(self) -> None:
        self.takes(self.wolf_ref, DEFENDING)
        line = self.expedition.events.last()
        assert line is not None
        self.wolf.is_dead = True
        self.wolf.save(update_fields=["is_dead"])
        self.assert_undo_stops(line, stopped_by_the_dead(self.wolf_name, ON_THE_CARD))
        falls.revive(self.expedition.pk, self.game_master, self.wolf_ref)
        self.undo_last()
        self.assertEqual(self.state_of(self.wolf_ref), {})


class WithOldDiceHeldTest(UndoStanceTestCase):
    """Kael's blow at the wolf, its first die held with a response as the
    release before the Action Resolution panel held it, and a stance pressed
    on the wolf's card. The stance the response gave was provisional. Every
    press lets the dice go before it does its own work, so Undo is never
    stopped by them and never hands their stance back as the wolf's action."""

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
        hold_the_old_way(self.expedition.pk, self.game_master, HeldDie(self.hit()))

    def let_go(self) -> None:
        """What each press at the table does first
        (combat_views.fight_endpoint)."""
        combat.let_go_of_old_dice(self.expedition.pk, self.game_master)
        self.assertFalse(Pairing.objects.exclude(stated=[]).exists())

    def test_pressed_then_held_the_press_is_undone(self) -> None:
        """The dice hand the stance back, and Undo then takes it: whether the
        response was another stance, the same or none."""
        for pressed, response in (
            (DODGING, DEFENDING),
            (DEFENDING, DEFENDING),
            (DODGING, workbench.RESPONSE_NONE),
        ):
            with self.subTest(pressed=pressed, response=response):
                self.takes(self.wolf_ref, pressed)
                self.holds(response)
                self.let_go()
                self.assert_wolf(pressed, acted=True)
                self.assertEqual(undo.offer(self.expedition).why_not, "")
                self.undo_last()
                self.assert_wolf("", acted=False)

    def test_a_response_resolved_then_held_the_blow_is_undone(self) -> None:
        """The same of a stance that was the response to a blow resolved."""
        self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
        self.holds(workbench.RESPONSE_NONE, self.mira_ref)
        self.let_go()
        self.assert_wolf(DEFENDING, acted=True)
        self.undo_last()
        self.assert_wolf("", acted=False)

    def test_held_then_pressed_the_response_s_stance_never_comes_back(self) -> None:
        """The case a review found, with the press's stance left standing and
        with it let go."""
        for let_go_since in (False, True):
            with self.subTest(let_go_since=let_go_since):
                self.holds(DEFENDING)
                self.assert_wolf(DEFENDING, acted=False)
                self.let_go()
                self.assert_wolf("", acted=False)
                self.takes(self.wolf_ref, DODGING)
                self.assert_wolf(DODGING, acted=True)
                if let_go_since:
                    set_stance(
                        self.expedition.pk,
                        self.game_master,
                        self.wolf_ref,
                        DODGING,
                        False,
                    )
                    self.assert_wolf("", acted=True)
                    self.undo_last()
                    self.assert_wolf(DODGING, acted=True)
                self.undo_last()
                self.assert_wolf("", acted=False)

    def test_pressed_by_the_release_before_while_they_were_held(self) -> None:
        """That release let a stance be pressed over the dice, so they may go
        after it: what was pressed since stands, and Undo takes it back."""
        for before, response, since, left in (
            ("", DEFENDING, DODGING, ""),
            (DODGING, DEFENDING, DODGING, DODGING),
            (DODGING, workbench.RESPONSE_NONE, DEFENDING, DODGING),
        ):
            with self.subTest(before=before, response=response, since=since):
                if before:
                    self.takes(self.wolf_ref, before)
                self.holds(response)
                self.takes(self.wolf_ref, since)
                # That release's line named the stance no dice had given.
                line = self.expedition.events.filter(kind=KIND_STANCE).last()
                assert line is not None
                line.payload[combat.STANCE_OF_ITS_OWN] = before
                line.save(update_fields=["payload"])
                self.let_go()
                self.assert_wolf(since, acted=True)
                self.undo_last()
                self.assert_wolf(left, acted=bool(left))
                if left:
                    self.undo_last()
                    self.assert_wolf("", acted=False)


class AfterTheTurnTest(UndoStanceTestCase):
    def test_undone_then_a_blow_met_with_another_stance(self) -> None:
        self.takes(self.wolf_ref, DODGING)
        self.strike(self.kael_ref, self.wolf_ref, DEFENDING)
        self.assert_wolf(DEFENDING, acted=True)
        self.undo_last()
        self.assert_wolf(DODGING, acted=True)
        self.undo_last()
        self.assert_wolf("", acted=False)

    def test_a_blow_of_the_turn_before_brings_its_stance_back(self) -> None:
        """The blow took the wolf's Dodge away, and the turn has ended since:
        the turn goes back first, and then the blow in a turn that stands."""
        self.takes(self.wolf_ref, DODGING)
        self.strike(self.kael_ref, self.wolf_ref, workbench.RESPONSE_NONE)
        self.assert_wolf("", acted=True)
        combat.end_turn(
            self.expedition.pk, self.game_master, self.turn(), self.standing().mark
        )
        press_undo(self.expedition.pk, self.game_master)
        self.assert_wolf("", acted=True)
        self.undo_last()
        self.assert_wolf(DODGING, acted=True)

    def test_one_who_has_left_can_come_back_and_a_figure_gone_cannot(self) -> None:
        """A member added to the party again has the same place on the page. One
        whose place no line kept (the release before let it go so) stops Undo
        until then, and then goes back though they have no seat."""
        refusals = words().refusals
        for ref, leaves, why in (
            (
                self.kael_ref,
                self.party.memberships.filter(character=self.kael).delete,
                refusals.undo_left_party.format(name="Kael"),
            ),
            (self.wolf_ref, self.wolf.delete, refusals.undo_gone),
        ):
            with self.subTest(ref=ref):
                self.takes(ref, DEFENDING)
                line = self.expedition.events.last()
                assert line is not None
                leaves()
                Seat.objects.filter(member=self.kael).delete()
                self.assert_undo_stops(line, why)
                if ref == self.kael_ref:
                    # Deleted, they can be added to no party until restored.
                    kael = Character.objects.filter(pk=self.kael.pk)
                    kael.update(is_deleted=True)
                    self.assert_undo_stops(line, refusals.undo_changed_since)
                    kael.update(is_deleted=False)
                    seat_character(self.party, self.kael.pk, by=self.player)
                    self.assertEqual(undo.next_undo(self.expedition), (line, ""))
                    press_undo(self.expedition.pk, self.game_master)
                    self.assertFalse(Seat.objects.filter(member=self.kael).exists())
                self.nothing_to_undo()
