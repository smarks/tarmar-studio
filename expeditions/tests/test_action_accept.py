"""The presses on an action's dice (:mod:`expeditions.action_due`): Roll and
Reroll, numbers typed, points set by hand, and Accept, which writes the
action only as the page showed it."""

import inspect
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.db.models import F

from characters.models import MAX_INT_FIELD_VALUE, Character
from characters.services import MAX_POOL_DAMAGE
from expeditions import action_due, undo, workbench
from expeditions.damage_set import (
    LOSS_BODY,
    LOSS_FATIGUE,
    PAYLOAD_RULES_LOSS,
    PAYLOAD_SET_LOSS,
)
from expeditions.figures import STOPS
from expeditions.log_entries import entry_of
from expeditions.models import (
    ARC_FRONT,
    ARC_SIDE,
    ActionDue,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.resolve import PAYLOAD_SETUP, ROLL_AGAIN, ROLL_STATED, ROLLS
from expeditions.seating import DEFENDING
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.table import TableRunner
from expeditions.wording import words

from .helpers import with_fixed_wording
from .test_action_due import ActionDueTestCase
from .test_damage_set import STAND_IN_PURPOSE, a_craft_standing
from .test_resolve import Named
from .test_workbench_resolve import DAMAGE_FACE

#: The first attack's d20 and its first damage roll, as the action names them.
ATTACK_SLOT = "1-attack-1"
DAMAGE_SLOT = "1-damage-1"
#: A loss no wolf stands up from.
FELLS = (0, 500)


class PressTestCase(ActionDueTestCase):
    """The wolf's bite on Kael, or Kael's shots at the wolf, and the presses
    a page just drawn makes. Every die thrown is named: one more or one fewer
    fails."""

    def page(self, **changed: object) -> action_due.Shown:
        """What a page just drawn sends back with a press, or one that showed
        something else."""
        drawn = self.drawn()
        shown = action_due.Shown(
            self.read().mark, drawn.key, drawn.revision, drawn.result
        )
        return replace(shown, **changed)

    def press(self, press: Any, *given: Any, faces: tuple[int, ...] = ()) -> Any:
        dice = Named(*((face,) for face in faces))
        done = press(self.expedition.pk, self.game_master, *given, roller=dice)
        self.assertEqual(dice.waiting, [])
        return done

    def roll_again(self, slot: str | None, *faces: int) -> action_due.ActionReading:
        return self.press(action_due.roll, self.page(), slot, faces=faces)

    def change(
        self,
        totals: Mapping[str, object] | None = None,
        points: tuple[object, object] | None = None,
        faces: tuple[int, ...] = (),
    ) -> action_due.ActionReading:
        return self.press(
            action_due.change, self.page(), totals or {}, points, faces=faces
        )

    def accept(
        self,
        totals: Mapping[str, object] | None = None,
        points: tuple[object, object] | None = None,
        faces: tuple[int, ...] = (),
        shown: action_due.Shown | None = None,
    ) -> ExpeditionEvent:
        return self.press(
            action_due.accept,
            shown or self.page(),
            totals or {},
            points,
            faces=faces,
        )

    def pools(self) -> tuple[int | None, int | None]:
        kael = Character.objects.get(pk=self.kael.pk)
        return kael.current_fatigue, kael.current_body

    def bitten(self) -> action_due.ActionReading:
        self.chosen()
        self.face = self.hit()
        return self.throw(self.face, DAMAGE_FACE)

    def assert_nothing_recorded(self, kinds: list[str]) -> None:
        self.assertEqual(self.kinds(), kinds)
        self.assertFalse(Seat.objects.exists())
        self.assertFalse(Pairing.objects.exists())


@with_fixed_wording
class RollTest(PressTestCase):
    def setUp(self):
        super().setUp()
        self.bitten()

    def test_roll_throws_its_own_die_and_counts_the_press(self):
        attack = self.drawn().rows[0]
        reading = self.roll_again(DAMAGE_SLOT, 5)
        self.assertEqual(reading.rows[0], attack)
        self.assertEqual((reading.rows[1].total, reading.rows[1].rolled_again), (5, 1))
        self.assertEqual(self.drawn(), reading)

    def test_reroll_throws_every_die_an_unneeded_one_too(self):
        self.roll_again(ATTACK_SLOT, self.face - 1)
        reading = self.roll_again(None, self.face, 6)
        self.assertEqual(self.totals(reading), [self.face, 6])
        self.assertEqual([row.rolled_again for row in reading.rows], [2, 1])
        # Thrown for a miss, it is not left as it was.
        reading = self.roll_again(None, self.face - 1, 2)
        self.assertEqual([row.total for row in reading.unneeded], [2])

    def test_a_throw_lets_go_of_the_points_set(self):
        for slot, faces in ((DAMAGE_SLOT, (5,)), (None, (self.face, 5))):
            with self.subTest(slot=slot):
                self.assertTrue(self.change(points=(0, 1)).loss_is_set)
                reading = self.roll_again(slot, *faces)
                self.assertFalse(reading.loss_is_set)
                self.assertEqual(reading.loss, reading.dice_loss)

    def test_a_press_from_a_page_behind_changes_and_records_nothing(self):
        behind = self.page()
        now = self.roll_again(DAMAGE_SLOT, 5)
        kinds = self.kinds()
        said = words().action_panel
        for shown, refusal in (
            (behind, said.moved_on),
            (self.page(key="another choice"), said.moved_on),
            (self.page(result="another result"), said.result_moved_on),
            (self.page(seen="x"), words().refusals.workbench_moved_on),
        ):
            for press, given in (
                (action_due.roll, (DAMAGE_SLOT,)),
                (action_due.change, ({DAMAGE_SLOT: 1},)),
                (action_due.accept, ({DAMAGE_SLOT: 1},)),
            ):
                with (
                    self.subTest(refusal=refusal, press=press.__name__),
                    self.assertRaises(MovedOn) as refused,
                ):
                    self.press(press, shown, *given)
                self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.drawn(), now)
        self.assert_nothing_recorded(kinds)

    def test_a_fighter_changed_meanwhile_is_shown_before_it_is_accepted(self):
        behind = self.page()
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=1)
        with self.assertRaises(MovedOn) as refused:
            self.accept(shown=behind)
        self.assertEqual(str(refused.exception), words().action_panel.result_moved_on)

    def test_a_roll_the_action_does_not_ask_for_is_refused(self):
        self.roll_again(ATTACK_SLOT, self.face - 1)
        with self.assertRaises(MovedOn):
            self.roll_again(DAMAGE_SLOT)
        with self.assertRaises(MovedOn):
            self.change({DAMAGE_SLOT: 1})

    def test_a_number_typed_over_a_die_rolled_again_keeps_the_count(self):
        self.roll_again(DAMAGE_SLOT, 5)
        damage = self.change({DAMAGE_SLOT: 2}).rows[1]
        self.assertEqual(
            (damage.total, self.faces_of(damage), damage.rolled_again), (2, None, 1)
        )
        recorded = self.accept().payload[ROLLS][1]
        self.assertEqual((recorded[ROLL_STATED], recorded[ROLL_AGAIN]), (True, 1))

    def test_the_line_says_rolled_or_typed_and_how_often_roll_was_pressed(self):
        """More than none is said; none is not."""
        log = words().log
        miss = self.face - 1
        for presses, typed, accepted in (
            (0, None, log.rolled_faces.format(faces=miss, again="")),
            (1, None, log.rolled_faces.format(faces=miss, again=log.rolled_again_once)),
            (
                3,
                miss - 1,
                log.stated_faces.format(
                    total=miss - 1, again=log.rolled_again.format(times=3)
                ),
            ),
        ):
            with self.subTest(presses=presses):
                ActionDue.objects.all().delete()
                self.throw(miss)
                for _press in range(presses):
                    self.roll_again(ATTACK_SLOT, miss)
                if typed is not None:
                    self.change({ATTACK_SLOT: typed})
                event = self.accept()
                self.assertTrue(
                    any(f"1d20: {accepted}" in line for line in event.lines),
                    event.lines,
                )
                undo.undo(self.expedition.pk, self.game_master, event.sequence)
                self.chosen()

    def test_an_action_the_sheet_took_away_is_refused_and_the_page_drawn_again(self):
        """The sword laid down on the sheet after the page was drawn: it still
        shows the blow, so the answer draws what there is to choose now."""
        self.attack(self.kael_ref, self.wolf_ref)
        self.throw(self.hit(), 1)
        behind = self.page()
        self.kael_equipped()
        self.assertTrue(workbench.action_why_not(self.read()))
        kinds = self.kinds()
        for press, given in (
            (action_due.roll, (DAMAGE_SLOT,)),
            (action_due.change, ({DAMAGE_SLOT: 3},)),
            (action_due.accept, ({},)),
        ):
            with (
                self.subTest(press=press.__name__),
                self.assertRaises(MovedOn) as refused,
            ):
                self.press(press, behind, *given)
            self.assertEqual(
                str(refused.exception), words().refusals.workbench_moved_on
            )
        self.assert_nothing_recorded(kinds)

    def test_only_a_game_master_presses(self):
        """Every service of the module, found by its signature."""
        page, self.game_master = self.page(), self.create_player()
        calls = {
            action_due.throw: (),
            action_due.roll: (page,),
            action_due.change: (page, {}),
            action_due.accept: (page, {}),
        }
        for press, given in calls.items():
            with self.subTest(press=press), self.assertRaises(PermissionDenied):
                self.press(press, *given)
        services = {
            function
            for name, function in inspect.getmembers(action_due, inspect.isfunction)
            if function.__module__ == action_due.__name__
            and not name.startswith("_")
            and "game_master" in inspect.signature(function).parameters
        }
        self.assertEqual(services, set(calls))


@with_fixed_wording
class NumbersTest(PressTestCase):
    def test_a_number_typed_takes_the_die_s_place_and_brings_its_rolls(self):
        self.bitten()
        reading = self.change({ATTACK_SLOT: 20}, faces=(self.face - 1, 5))
        self.assertEqual(self.totals(reading), [20, self.face - 1, DAMAGE_FACE, 5])
        self.assertIsNone(self.faces_of(reading.rows[0]))

    def test_numbers_sent_as_shown_change_nothing(self):
        shown = self.bitten()
        totals = {row.slot: row.total for row in shown.rows}
        self.assertEqual(self.change(totals, shown.loss), shown)

    def test_a_number_the_dice_or_the_record_cannot_hold_is_refused(self):
        shown = self.bitten()
        kinds = self.kinds()
        amount = words().refusals.damage_set_amount
        past = words().refusals.damage_set_past_record.format(target="Kael")
        not_a_number = words().refusals.stated_not_a_number
        for totals, points, refusal in (
            ({ATTACK_SLOT: 21}, None, None),
            ({ATTACK_SLOT: "9"}, None, not_a_number),
            ({DAMAGE_SLOT: 0}, None, None),
            ({}, (-1, 0), amount),
            ({}, (0, "2"), amount),
            ({}, (None, 0), amount),
            ({}, (MAX_INT_FIELD_VALUE + 1, 0), past),
        ):
            for press in (self.change, self.accept):
                with (
                    self.subTest(totals=totals, points=points, press=press.__name__),
                    self.assertRaises(ExpeditionRefusal) as refused,
                ):
                    press(totals, points)
                if refusal is not None:
                    self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.drawn(), shown)
        self.assert_nothing_recorded(kinds)

    def test_a_number_for_a_roll_another_number_does_away_with_is_checked_too(self):
        """The critical typed as a plain hit asks for no second damage roll,
        so nothing but the check of the number itself refuses one no die
        shows; and kept, it would be there for the next critical."""
        self.chosen()
        hit = self.hit()
        shown = self.throw(20, hit - 1, DAMAGE_FACE, DAMAGE_FACE)
        with self.assertRaises(ExpeditionRefusal):
            self.change({ATTACK_SLOT: hit, "1-damage-2": 99})
        self.assertEqual(self.drawn(), shown)

    def test_points_are_any_whole_number_from_nothing_past_the_whole_pool(self):
        self.bitten()
        for points in ((0, 0), (0, 7), (900, 900)):
            with self.subTest(points=points):
                reading = self.change(points=points)
                self.assertEqual((reading.loss, reading.loss_is_set), (points, True))

    def test_the_points_the_dice_give_are_not_set_by_hand(self):
        shown = self.bitten()
        self.change(points=(0, 1))
        reading = self.change(points=shown.loss)
        self.assertFalse(reading.loss_is_set)

    def test_a_number_typed_lets_go_of_points_set_for_other_dice(self):
        self.bitten()
        points = (0, 1)
        self.change(points=points)
        # The page sends the points boxes as it showed them.
        reading = self.change({DAMAGE_SLOT: 5}, points)
        self.assertFalse(reading.loss_is_set)

    def test_points_set_for_an_action_at_nobody_are_refused(self):
        self.own_action()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.accept(points=(1, 0))
        self.assertEqual(str(refused.exception), words().refusals.damage_set_not_aimed)

    def test_an_action_with_no_dice_is_accepted_and_undone(self):
        self.own_action()
        event = self.accept()
        self.assertEqual(event.payload[ROLLS], [])
        self.undo_last()
        self.assertFalse(Seat.objects.exists())

    def test_the_actor_s_own_roll_is_accepted_as_shown(self):
        self.kael_equipped("broadsword", "dagger")
        self.own_action()
        with mock.patch.object(TableRunner, "execute_action", TableRunner.draw_dagger):
            shown = self.throw(3)
            event = self.accept()
        self.assertEqual(event.lines, shown.lines)
        self.assertEqual(len(event.payload[ROLLS]), 1)


@with_fixed_wording
class AcceptTest(PressTestCase):
    def test_what_is_written_is_what_was_shown_and_undo_hands_it_back(self):
        for name, faces in (
            ("hit", lambda hit: (hit, DAMAGE_FACE)),
            ("miss", lambda hit: (hit - 1,)),
            ("critical", lambda hit: (20, hit - 1, 3, 3)),
            ("severe critical", lambda hit: (20, hit, 1, 1, 1)),
            ("fumble", lambda hit: (1, 6)),
        ):
            with self.subTest(name=name):
                self.chosen(DEFENDING)
                before = self.pools()
                shown = self.throw(*faces(self.hit()))
                event = self.accept()
                self.assertEqual(event.lines, shown.lines)
                self.assertEqual(self.lost(before), shown.loss)
                self.assertTrue(event.payload[PAYLOAD_SETUP])
                self.assertEqual(self.kael_stance(), (True, False))
                self.assertFalse(ActionDue.objects.exists())
                self.assertNotEqual(self.read().actor, self.wolf_ref)
                self.undo_last()
                self.assertEqual(self.pools(), before)
                self.assertFalse(Pairing.objects.exists())
                self.assertFalse(Seat.objects.exists())

    def lost(self, before: tuple[int | None, int | None]) -> tuple[int, int]:
        fatigue, body = self.pools()
        assert before[0] is not None and before[1] is not None
        assert fatigue is not None and body is not None
        return before[0] - fatigue, before[1] - body

    def test_numbers_typed_stay_when_the_side_moves_and_are_recorded(self):
        """The blow has another letter from the side, and is the same one."""
        self.attack(self.kael_ref, self.wolf_ref, arc=ARC_FRONT)
        letter, hit = self.read().letter, self.hit()
        self.throw(hit, 1)
        self.change({DAMAGE_SLOT: 9})
        self.attack(self.kael_ref, self.wolf_ref, arc=ARC_SIDE)
        self.assertNotEqual(self.read().letter, letter)
        self.assertEqual(self.totals(self.throw()), [hit, 9])
        rolls = self.accept().payload[ROLLS]
        self.assertEqual([roll[ROLL_STATED] for roll in rolls], [False, True])

    def test_a_die_not_thrown_yet_is_not_accepted(self):
        self.chosen()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.accept()
        self.assertEqual(str(refused.exception), words().action_panel.still_to_roll)
        self.assert_nothing_recorded(self.kinds())

    def test_a_number_that_changes_the_result_is_kept_and_not_recorded(self):
        self.bitten()
        kinds = self.kinds()
        for totals, points, faces in (
            ({ATTACK_SLOT: self.face - 1}, None, ()),
            ({ATTACK_SLOT: 20}, None, (self.face - 1, 5)),
            ({}, (0, 1), ()),
        ):
            with (
                self.subTest(totals=totals, points=points),
                self.assertRaises(MovedOn) as refused,
            ):
                self.accept(totals, points, faces)
            self.assertEqual(
                str(refused.exception), words().action_panel.number_changed
            )
            self.assert_nothing_recorded(kinds)
            for slot, total in totals.items():
                shown = {row.slot: row.total for row in self.drawn().rows}
                self.assertEqual(shown[slot], total)
        self.assertEqual(self.drawn().loss, (0, 1))

    def test_a_number_that_does_the_same_is_recorded_as_typed(self):
        self.bitten()
        self.roll_again(DAMAGE_SLOT, 4)
        event = self.accept({ATTACK_SLOT: self.face + 1})
        self.assertEqual(
            [(roll[ROLL_STATED], roll[ROLL_AGAIN]) for roll in event.payload[ROLLS]],
            [(True, 0), (False, 1)],
        )
        self.assertIn(words().log.action_stated, event.message)

    def test_shots_that_change_places_are_shown_before_they_are_taken(self):
        """A miss and a hit, or a hit and a miss, the damage all stopped: the
        table is left the same by both, and the lines are not."""
        self.wolf_stops_everything()
        self.two_shots()
        hit = self.hit()
        self.throw(hit - 1, hit, 1)
        kinds = self.kinds()
        with self.assertRaises(MovedOn) as refused:
            self.accept({ATTACK_SLOT: hit, "2-attack-1": hit - 1}, faces=(1,))
        self.assertEqual(str(refused.exception), words().action_panel.number_changed)
        self.assertEqual(self.drawn().loss, (0, 0))
        self.assert_nothing_recorded(kinds)

    def test_a_number_that_gives_the_points_set_is_shown_as_the_dice_s(self):
        """As many points as were set, and no longer set: the line would not
        say what the page did."""
        fatigue, body = self.bitten().loss
        points = (fatigue + 1, body)
        self.change(points=points)
        with self.assertRaises(MovedOn):
            self.accept({DAMAGE_SLOT: DAMAGE_FACE + 1}, points)
        shown = self.drawn()
        self.assertEqual((shown.loss, shown.loss_is_set), (points, False))

    def wolf_stops_everything(self) -> None:
        stats = {**(self.wolf.stats or {}), STOPS: 99}
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(stats=stats)

    def assert_rolled_back(self, moves: Callable[[Pairing], object]) -> None:
        """Accept, with something moved under the action as its choices are
        committed: what is written is held to what was shown."""
        kinds = self.kinds()
        real = workbench._commit

        def commit_then_move(*given: Any, **keywords: Any) -> Any:
            pairing, setup = real(*given, **keywords)
            moves(pairing)
            return pairing, setup

        with (
            mock.patch.object(workbench, "_commit", commit_then_move),
            self.assertRaises(MovedOn) as refused,
        ):
            self.accept()
        self.assertEqual(str(refused.exception), words().action_panel.result_moved_on)
        self.assert_nothing_recorded(kinds)
        self.assertTrue(ActionDue.objects.exists())

    def modifier_becomes(self, modifier: int) -> Callable[[Pairing], object]:
        return lambda pairing: Pairing.objects.filter(pk=pairing.pk).update(
            modifier=modifier
        )

    def test_a_commit_that_brings_a_die_nobody_threw_is_rolled_back(self):
        """The miss shown is a hit, with damage to roll."""
        self.chosen()
        self.throw(self.hit() - 1)
        self.assert_rolled_back(self.modifier_becomes(40))

    def test_a_commit_that_asks_for_other_rolls_is_rolled_back(self):
        """A hit whose damage is all stopped is a miss: nothing is lost
        either way, and the damage is not rolled."""
        self.wolf_stops_everything()
        self.attack(self.kael_ref, self.wolf_ref)
        self.assertEqual(self.throw(self.hit(), 1).loss, (0, 0))
        self.assert_rolled_back(self.modifier_becomes(-40))

    def test_a_commit_that_takes_other_points_is_rolled_back(self):
        """The same rolls, by a stronger arm."""
        self.attack(self.kael_ref, self.wolf_ref)
        self.throw(self.hit(), 4)
        self.assert_rolled_back(
            lambda _pairing: Character.objects.filter(pk=self.kael.pk).update(
                strength=F("strength") + 6
            )
        )

    def test_points_set_are_written_said_and_undone(self):
        shown = self.bitten()
        before = self.pools()
        points = (1, 2)
        self.change(points=points)
        event = self.accept(points=points)
        self.assertEqual(self.lost(before), points)
        self.assertEqual(
            event.payload[PAYLOAD_SET_LOSS], {LOSS_FATIGUE: 1, LOSS_BODY: 2}
        )
        self.assertEqual(
            event.payload[PAYLOAD_RULES_LOSS],
            {LOSS_FATIGUE: shown.loss[0], LOSS_BODY: shown.loss[1]},
        )
        said = words().log
        self.assertIn(
            said.damage_set_line.format(name="Kael", fatigue=1, body=2), event.lines
        )
        by_dice = said.damage_by_dice.format(fatigue=shown.loss[0], body=shown.loss[1])
        self.assertEqual(event.lines[-1], by_dice)
        self.assertIn(by_dice, str(entry_of(event)))
        self.undo_last()
        self.assertEqual(self.pools(), before)

    def test_points_the_record_can_no_longer_hold_are_refused(self):
        self.bitten()
        self.change(points=(MAX_POOL_DAMAGE, 0))
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=1)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.accept()
        self.assertEqual(
            str(refused.exception),
            words().refusals.damage_set_past_record.format(target="Kael"),
        )


@with_fixed_wording
class PointsMoveTheRollsTest(PressTestCase):
    def wolf_lost(self) -> tuple[int, int]:
        wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
        return wolf.fatigue_damage, wolf.body_damage

    def test_points_that_fell_the_target_take_the_second_shot_away(self):
        self.two_shots()
        hit = self.hit()
        both = self.throw(hit, 1, hit, 2)
        fell = self.change(points=FELLS)
        self.assertEqual(fell.rows, both.rows[:2])
        self.assertEqual(fell.dice_loss, both.loss)
        event = self.accept(points=FELLS)
        self.assertEqual(len(event.payload[ROLLS]), 2)
        self.assertEqual(self.wolf_lost(), FELLS)
        self.undo_last()
        self.assertEqual(self.wolf_lost(), (0, 0))

    def test_points_that_spare_the_target_bring_a_second_shot_shown_first(self):
        stats = self.wolf.stats
        assert stats is not None
        hurt = stats["fatigue_pool"] - 1
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(fatigue_damage=hurt)
        self.two_shots()
        hit = self.hit()
        self.assertEqual(len(self.throw(hit, 6).rows), 2)
        with self.assertRaises(MovedOn):
            self.accept(points=(0, 0), faces=(hit, 2))
        shown = self.drawn()
        self.assertEqual(self.totals(shown), [hit, 6, hit, 2])
        self.assertEqual((shown.loss, shown.loss_is_set), ((0, 0), True))
        event = self.accept(points=(0, 0))
        self.assertEqual(len(event.payload[ROLLS]), 4)
        self.assertEqual(self.wolf_lost(), (hurt, 0))

    def test_a_second_shot_the_points_bring_and_that_misses_has_its_row(self):
        """The dice alone would fell the wolf with the first."""
        stats = self.wolf.stats
        assert stats is not None
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            fatigue_damage=stats["fatigue_pool"] - 1
        )
        self.two_shots()
        hit = self.hit()
        self.throw(hit, 6)
        reading = self.change(points=(0, 0), faces=(hit - 1,))
        self.assertEqual([row.slot for row in reading.unneeded], ["2-damage-1"])

    def test_points_on_a_craft_bring_its_roll_and_none_takes_it_away(self):
        self.chosen()
        with a_craft_standing():
            hit = self.hit()
            self.throw(hit - 1)
            reading = self.change(points=(1, 0), faces=(4,))
            self.assertEqual(reading.rows[-1].kind, STAND_IN_PURPOSE)
            self.assertEqual(len(self.change(points=(0, 0)).rows), 1)

    def test_what_the_dice_give_waits_for_a_roll_the_points_put_off(self):
        """A die of the second shot is wanting while points keep that shot
        away: what the dice alone give rests on it."""
        self.two_shots()
        hit = self.hit()
        self.throw(hit, 1, hit, 2)
        self.change(points=FELLS)
        due = ActionDue.objects.get()
        del due.rolls["2-damage-1"]
        due.save()
        self.assertTrue(self.drawn().waiting)
        with self.assertRaises(ExpeditionRefusal):
            self.accept()
        self.assertFalse(self.throw(3).waiting)
