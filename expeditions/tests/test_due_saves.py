"""The survival saves the table owes, shown before they are accepted
(tarmar-studio #561).

Kael and the wolf are brought low enough to owe one each. These tests hold a
save to the wounds, the turn and the day it was thrown for; the verdict shown
before Accept to what Accept then does; and Undo to one press for a set.
"""

import math
from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.html import escape
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState

from battle.models import Battle
from battle.profiles import SURVIVAL_ROLL_PURPOSE, tarmar_engine_profile
from battle.services import advance_turn
from characters import services as character_services
from characters.models import Character
from common.signed_numbers import signed
from common.test_helpers import FacesRoller
from expeditions import combat, days, due, falls, services, undo
from expeditions.combat import seats_at_the_table
from expeditions.dice import HeldDice, HeldDie
from expeditions.encounters import PAYLOAD_FIGURE, PAYLOAD_ROLLS
from expeditions.log_entries import heading_of
from expeditions.models import (
    KIND_COMBAT_ENDED,
    KIND_REVIVE,
    KIND_SURVIVAL_SAVE,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    RollDue,
    Seat,
)
from expeditions.panels import ACTION_PANELS, TURN_PANELS
from expeditions.resolve import ROLL_AGAIN, ROLL_STATED
from expeditions.seating import figure_ref, member_ref, seat_ref
from expeditions.services import (
    PAYLOAD_BEFORE,
    PAYLOAD_CLOSED,
    PAYLOAD_SAVED,
    PAYLOAD_SAVED_AT_AFTER,
    PAYLOAD_SAVED_AT_BEFORE,
    PAYLOAD_SAVED_TOGETHER,
    ExpeditionRefusal,
    MovedOn,
)
from expeditions.undo import PAYLOAD_UNDONE
from expeditions.wording import words
from parties.models import PartyMembership

from .helpers import LiveBoard, as_sent, pair
from .test_encounter_views import found
from .test_falls import FallTestCase
from .test_resolve import A_HIT, DAMAGE

ONES = (1, 1, 1)
SIXES = (6, 6, 6)


class SavesDueTestCase(FallTestCase):
    """Kael and the wolf both dying, and what a page shows of their saves."""

    def setUp(self) -> None:
        super().setUp()
        self.kael_dying()
        self.the_wolf_dying()

    def fresh(self) -> Expedition:
        return Expedition.objects.get(pk=self.expedition.pk)

    def drawn(self, viewer: Any = None) -> dict[str, due.RollView]:
        """The saves on a page just drawn, by fighter."""
        saves = due.bench_drawn(self.fresh(), viewer or self.game_master).saves
        return {} if saves is None else {roll.row: roll for roll in saves.rolls}

    def showing(self, **faces: tuple[int, ...]) -> dict[str, due.RollShown]:
        """Have the saves drawn show these dice (``kael``, ``wolf``), and
        return each as that page would accept it, by fighter."""
        refs = {"kael": self.kael_ref, "wolf": self.wolf_ref}
        drawn = self.drawn()
        for name, dice in faces.items():
            RollDue.objects.filter(key=drawn[refs[name]].key).update(faces=list(dice))
        return self.saves_shown()

    def typed(self, roll: due.RollShown, total: object) -> due.RollShown:
        return due.RollShown(roll.key, total, roll.shown, roll.asked)

    def accept(self, roll: due.RollShown, by: Any = None) -> ExpeditionEvent:
        return due.accept_save(self.expedition.pk, by or self.game_master, roll)

    def accept_all(self, *rolls: due.RollShown) -> tuple[ExpeditionEvent, ...]:
        return due.accept_all_saves(self.expedition.pk, self.game_master, rolls)

    def assert_moved_on(self, roll: due.RollShown) -> None:
        """A save as a page showed it is refused, and nothing happens."""
        kinds = self.kinds()
        with self.assertRaises(MovedOn) as refused:
            self.accept(roll)
        self.assertEqual(str(refused.exception), words().roll.moved_on)
        self.assertEqual(refused.exception.panels, TURN_PANELS)
        self.assertEqual(self.kinds(), kinds)

    def add_a_day(self) -> ExpeditionEvent:
        held = self.fresh()
        return days.step_days(
            held.pk,
            self.game_master,
            1,
            seen_days=held.days_in_wilderness,
            seen_terrain=held.terrain,
        )


class TheSetTest(SavesDueTestCase):
    def test_each_dying_fighter_owes_one_and_nothing_has_happened_yet(self):
        kinds = self.kinds()
        drawn = self.drawn()
        self.assertEqual(list(drawn), [self.kael_ref, self.wolf_ref])
        self.assertEqual({roll.dice for roll in drawn.values()}, {"3d6"})
        for roll in drawn.values():
            self.assertEqual((roll.minimum, roll.maximum), (3, 18))
            self.assertIn(words().roll.save_purpose, roll.label)
            self.assertEqual(roll.accepted_at, self.url("fighter_save"))
            self.assertEqual(roll.thrown_at, self.url("reroll"))
        self.assertEqual(self.kinds(), kinds)
        self.assertTrue(self.kael_now().is_alive)
        self.assertFalse(self.wolf_now().is_dead)

    def test_a_refresh_and_another_game_master_read_the_same_dice(self):
        shown = self.showing()
        another = self.create_dm(username="another-gm")
        self.assertEqual(
            [roll.mark for roll in self.drawn(another).values()],
            [roll.shown for roll in shown.values()],
        )
        with mock.patch.object(due, "locked", side_effect=AssertionError("locked")):
            self.assertEqual(self.showing(), shown)

    def test_with_nobody_dying_no_query_is_made(self):
        self.bring_the_wolf_to(body=1)
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=0)
        expedition = self.fresh()
        seats = seats_at_the_table(expedition)
        with self.assertNumQueries(0):
            self.assertEqual(falls.saves_owed(expedition, seats), ())

    def test_a_player_and_an_expedition_ended_are_shown_none(self):
        self.assertEqual(self.drawn(self.player), {})
        self.assertFalse(RollDue.objects.exists())
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.drawn(), {})
        self.assertFalse(RollDue.objects.exists())

    def test_the_words_say_the_number_needed_and_that_failing_is_death(self):
        said = words().roll
        kael = self.kael_now()
        owed = character_services.survival_save_owed(kael)
        assert owed is not None
        roll = self.drawn()[self.kael_ref]
        self.assertEqual(roll.needs, said.needs_or_less.format(highest=owed.target))
        self.assertEqual(
            [
                (band.lowest, band.highest, band.words, band.grave)
                for band in roll.bands
            ],
            [
                (3, owed.target, said.save_made.format(name="Kael"), False),
                (
                    owed.target + 1,
                    18,
                    said.save_failed.format(name="Kael"),
                    True,
                ),
            ],
        )

    def test_wounds_past_the_full_pool_lower_the_number_until_none_makes_it(self):
        said = words().roll
        constitution = self.kael_now().constitution
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2 + 2
        )
        roll = self.drawn()[self.kael_ref]
        self.assertEqual(
            roll.needs, said.needs_or_less.format(highest=constitution - 2)
        )
        self.assertEqual(
            roll.adds,
            said.save_penalty.format(constitution=constitution, penalty=signed(-2)),
        )
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2 + constitution
        )
        roll = self.drawn()[self.kael_ref]
        self.assertEqual(roll.needs, said.save_past_making)
        self.assertEqual(
            [(band.lowest, band.highest, band.words) for band in roll.bands],
            [(3, 18, said.save_failed.format(name="Kael"))],
        )

    def test_a_monster_s_verdicts_are_the_engine_s_at_every_number(self):
        """The engine adds the penalty to the dice; the row takes it off CON."""
        said = words().roll
        for deeper in (0, 2):
            self.bring_the_wolf_to(body=-self.wolf.body_maximum - deeper)
            roll = self.drawn()[self.wolf_ref]
            for total in range(3, 19):
                wolf = self.seated_wolf()
                TurnRunner(
                    BattleState(combatants=[wolf]),
                    HeldDice([HeldDie(total)]),
                    lambda _event: None,
                    tarmar_engine_profile(),
                ).survival_saves()
                (band,) = [
                    band for band in roll.bands if band.lowest <= total <= band.highest
                ]
                with self.subTest(deeper=deeper, total=total):
                    verdict = said.save_made if wolf.alive else said.save_failed
                    self.assertEqual(
                        band.words, verdict.format(name=self.wolf.display_name)
                    )


class AcceptTest(SavesDueTestCase):
    def test_a_character_s_save_made_says_the_dice_were_rolled(self):
        roll = self.showing(kael=ONES)[self.kael_ref]
        line = self.accept(roll)
        kael = self.kael_now()
        self.assertTrue(kael.is_alive)
        self.assertEqual(line.kind, KIND_SURVIVAL_SAVE)
        self.assertTrue(line.payload[PAYLOAD_SAVED])
        said = words().log.rolled_faces.format(faces="1, 1, 1", again="")
        self.assertIn(f"3d6: {said} = 3 vs CON", line.message)
        self.assertIn("3d6: [1, 1, 1] = 3", kael.dice_log)
        self.assertEqual(kael.history[-1]["by"], self.game_master.username)
        (kept,) = line.payload[PAYLOAD_ROLLS]
        self.assertEqual((kept[ROLL_STATED], kept[ROLL_AGAIN]), (False, 0))
        # The other is still owed, and this one no longer.
        self.assertEqual(list(self.drawn()), [self.wolf_ref])

    def test_a_number_typed_in_says_so_and_is_no_roll_of_the_site_s(self):
        roll = self.showing(kael=ONES)[self.kael_ref]
        log = self.kael_now().dice_log
        line = self.accept(self.typed(roll, 4))
        said = words().log.stated_faces.format(total=4, again="")
        self.assertIn(f"3d6: {said} vs CON", line.message)
        self.assertEqual(self.kael_now().dice_log, log)
        self.assertTrue(line.payload[PAYLOAD_ROLLS][0][ROLL_STATED])

    def test_the_presses_of_roll_are_counted_on_both_kinds_of_line(self):
        shown = self.showing()
        for ref in (self.kael_ref, self.wolf_ref):
            due.reroll(
                self.expedition.pk,
                self.game_master,
                shown[ref].key,
                shown[ref].shown,
                roller=FacesRoller(*ONES),
            )
            self.assert_moved_on(shown[ref])
        again = words().log.rolled_again_once
        said = words().log.rolled_faces.format(faces="1, 1, 1", again=again)
        lines = self.accept_all(*self.showing().values())
        self.assertIn(said, lines[0].message)
        self.assertIn(said, "\n".join(lines[1].lines))
        for line in lines:
            self.assertEqual(line.payload[PAYLOAD_ROLLS][0][ROLL_AGAIN], 1)

    def test_a_failed_save_is_a_death_only_once_accepted(self):
        shown = self.showing(kael=SIXES, wolf=SIXES)
        for roll in self.drawn().values():
            self.assertEqual(
                roll.verdict, words().roll.save_failed.format(name=roll.name)
            )
        self.assertTrue(self.kael_now().is_alive)
        self.assertFalse(self.wolf_now().is_dead)
        for ref in (self.kael_ref, self.wolf_ref):
            line = self.accept(shown[ref])
            self.assertFalse(line.payload[PAYLOAD_SAVED])
            self.assertFalse(line.undoable)
        self.assertFalse(self.kael_now().is_alive)
        self.assertTrue(self.wolf_now().is_dead)
        self.assertEqual(self.drawn(), {})

    def test_all_are_accepted_together_with_a_line_each(self):
        shown = self.showing(kael=ONES, wolf=SIXES)
        # The page may send them in any order: they are written in its list's.
        lines = self.accept_all(*reversed(shown.values()))
        self.assertEqual([line.payload[PAYLOAD_SAVED] for line in lines], [True, False])
        self.assertEqual(
            len({line.payload[PAYLOAD_SAVED_TOGETHER] for line in lines}), 1
        )
        self.assertFalse(RollDue.objects.exists())

    def test_one_refused_takes_none(self):
        shown = self.showing(kael=ONES, wolf=ONES)
        kinds = self.kinds()
        for total in (2, 19, None, "4"):
            with (
                self.subTest(total=total),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.accept_all(
                    shown[self.kael_ref], self.typed(shown[self.wolf_ref], total)
                )
            self.assertIn(self.wolf.display_name, str(refused.exception))
        self.assertEqual(self.kinds(), kinds)
        self.assertEqual(self.kael_now().last_survival_save_pools, "")
        self.assertEqual(self.showing(), shown)

    def test_accept_all_wants_the_very_saves_owed(self):
        shown = self.showing()
        with self.assertRaises(MovedOn) as refused:
            self.accept_all(shown[self.kael_ref])
        self.assertEqual(str(refused.exception), words().refusals.saves_owed_moved_on)
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        with self.assertRaises(ExpeditionRefusal) as none_owed:
            self.accept_all()
        self.assertEqual(str(none_owed.exception), words().refusals.no_saves_owed)

    def test_a_player_accepts_and_throws_nothing(self):
        shown = self.showing()
        roll = shown[self.kael_ref]
        for press in (
            lambda: self.accept(roll, self.player),
            lambda: due.accept_all_saves(
                self.expedition.pk, self.player, list(shown.values())
            ),
            lambda: due.reroll(self.expedition.pk, self.player, roll.key, roll.shown),
        ):
            with self.assertRaises(PermissionDenied):
                press()
        self.assertEqual(self.showing(), shown)

    def test_a_save_is_taken_for_no_other_roll(self):
        roll = self.showing()[self.kael_ref]
        with self.assertRaises(MovedOn):
            due.accept_initiative(self.expedition.pk, self.game_master, roll)


class AnotherSaveTest(SavesDueTestCase):
    """What makes a save another one, so that the dice shown for the first
    are never taken for the second."""

    def test_a_wound_or_healing_asks_for_other_dice(self):
        for damage in (self.fatigue * 2 + 1, self.fatigue * 2 - 1):
            with self.subTest(damage=damage):
                before = self.showing()
                Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=damage)
                self.bring_the_wolf_to(body=-damage)
                for roll in before.values():
                    self.assert_moved_on(roll)
                after = self.showing()
                self.assertEqual(list(after), list(before))
                self.assertFalse(
                    {roll.key for roll in before.values()}
                    & {roll.key for roll in after.values()}
                )
                self.assertEqual(RollDue.objects.filter(dice="3d6").count(), 2)

    def test_healed_enough_none_is_owed_and_the_dice_are_gone(self):
        before = self.showing(kael=SIXES)
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=0)
        self.assert_moved_on(before[self.kael_ref])
        self.assertEqual(list(self.drawn()), [self.wolf_ref])
        self.assertTrue(self.kael_now().is_alive)

    def test_another_con_is_another_save(self):
        before = self.showing()[self.kael_ref]
        kael = self.kael_now()
        assert kael.constitution is not None
        kael.constitution -= 1
        kael.save()
        self.assert_moved_on(before)

    def test_one_save_a_turn_and_the_next_turn_asks_for_another(self):
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        self.assertEqual(self.drawn(), {})
        self.next_turn()
        shown = self.showing()
        self.assertEqual(list(shown), [self.kael_ref, self.wolf_ref])
        self.next_turn()
        for roll in shown.values():
            self.assert_moved_on(roll)

    def test_the_end_of_combat_asks_for_none_and_the_next_fight_s_turn_does(self):
        self.next_turn()
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        self.assertIsNotNone(combat.end_combat(self.expedition.pk, self.game_master))
        self.assertEqual(self.kinds()[-1], KIND_COMBAT_ENDED)
        self.assertEqual(self.drawn(), {})
        self.next_turn()
        self.assertEqual(list(self.drawn()), [self.kael_ref, self.wolf_ref])

    def test_a_save_still_owed_as_combat_ends_keeps_its_dice(self):
        self.next_turn()
        shown = self.showing()
        combat.end_combat(self.expedition.pk, self.game_master)
        self.assertEqual(self.showing(), shown)

    def test_after_combat_a_change_of_the_pools_asks_for_one(self):
        self.next_turn()
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        combat.end_combat(self.expedition.pk, self.game_master)
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2 + 1
        )
        self.assertEqual(list(self.drawn()), [self.kael_ref])

    def test_a_day_asks_for_another_and_a_day_taken_back_does_not(self):
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        with mock.patch.object(days, "roll_encounter_on"):
            day = self.add_a_day()
        self.assertIn(self.kael_ref, self.drawn())
        ExpeditionEvent.objects.filter(pk=day.pk).update(undone_at=day.created_at)
        self.assertEqual(self.drawn(), {})

    def test_a_wound_after_a_save_asks_for_another_in_the_same_turn(self):
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2 + 1
        )
        self.assertEqual(list(self.drawn()), [self.kael_ref])

    def test_a_save_made_on_the_sheet_is_the_turn_s(self):
        before = self.showing(kael=SIXES)[self.kael_ref]
        character_services.roll_survival_save(
            self.kael.pk, actor=self.kael.user, roller=FacesRoller(*ONES)
        )
        self.assert_moved_on(before)
        self.assertEqual(list(self.drawn()), [self.wolf_ref])
        self.assertTrue(self.kael_now().is_alive)

    def test_a_sheet_s_save_as_accept_is_pressed_is_still_the_only_one(self):
        """The sheet writes to the character without the expedition's lock, so
        the locked row is asked again before the save is made."""
        roll = self.showing(kael=SIXES)[self.kael_ref]
        real = falls.make_accepted_save

        def after_the_sheet(*args: Any, **kwargs: Any) -> ExpeditionEvent:
            character_services.roll_survival_save(
                self.kael.pk, actor=self.kael.user, roller=FacesRoller(*ONES)
            )
            return real(*args, **kwargs)

        with mock.patch.object(falls, "make_accepted_save", after_the_sheet):
            self.assert_moved_on(roll)
        self.assertTrue(self.kael_now().is_alive)

    def test_a_death_and_a_revive_ask_for_none_until_the_next_turn(self):
        self.accept_all(*self.showing(kael=SIXES, wolf=SIXES).values())
        for ref in (self.kael_ref, self.wolf_ref):
            falls.revive(self.expedition.pk, self.game_master, ref)
        self.assertEqual(self.kinds()[-1], KIND_REVIVE)
        self.kael_dying()
        self.the_wolf_dying()
        self.assertEqual(self.drawn(), {})
        self.next_turn()
        self.assertEqual(list(self.drawn()), [self.kael_ref, self.wolf_ref])

    def test_marked_dead_and_revived_the_dice_shown_before_are_dropped(self):
        before = self.showing()
        falls.mark_dead(self.expedition.pk, self.game_master, self.wolf_ref, "a fall")
        self.assertNotIn(self.wolf_ref, self.drawn())
        falls.revive(self.expedition.pk, self.game_master, self.wolf_ref)
        self.the_wolf_dying()
        self.assert_moved_on(before[self.wolf_ref])


class TwoSeatsTest(SavesDueTestCase):
    """A person the encounter stood who has joined the party: a figure's seat
    and a member's, and one record."""

    def setUp(self) -> None:
        super().setUp()
        self.guard = self.a_person("guard")
        character = Character.objects.get(pk=self.guard.character_id)
        PartyMembership.objects.create(party=self.party, character=character)
        Character.objects.filter(pk=character.pk).update(
            fatigue_damage=character.pools()[0] * 2
        )
        self.guard_as_member = member_ref(character.pk)

    def test_they_owe_one_save_and_accept_all_makes_it(self):
        seats = [seat_ref(seat) for seat in seats_at_the_table(self.fresh())]
        self.assertIn(self.guard_as_member, seats)
        self.assertIn(figure_ref(self.guard.pk), seats)
        shown = self.showing(kael=ONES, wolf=ONES)
        self.assertEqual(
            sorted(shown), sorted([self.kael_ref, self.guard_as_member, self.wolf_ref])
        )
        lines = self.accept_all(*(self.typed(roll, 3) for roll in shown.values()))
        self.assertEqual(len(lines), 3)
        self.assertEqual(self.drawn(), {})

    def test_their_fight_is_closed_in_whichever_seat_it_was_opened(self):
        at_guard = pair(self.expedition.pk, self.wolf_ref, figure_ref(self.guard.pk))
        Character.objects.filter(pk=self.guard.character_id).update(fatigue_damage=0)
        self.bring_the_wolf_to(body=self.wolf.body_maximum)
        self.act([*A_HIT, *DAMAGE], at_guard)
        opened = Seat.objects.filter(figure=self.guard, started_pools__isnull=False)
        self.assertTrue(opened.exists())
        Character.objects.filter(pk=self.guard.character_id).update(
            fatigue_damage=Character.objects.get(pk=self.guard.character_id).pools()[0]
            * 2
        )
        shown = self.showing()[self.guard_as_member]
        line = self.accept(self.typed(shown, 18))
        self.assertEqual(line.payload[PAYLOAD_CLOSED], [self.guard.character_id])
        self.assertFalse(opened.exists())


class OnALiveBoardTest(LiveBoard, SavesDueTestCase):
    def test_the_board_rolls_its_own(self):
        before = self.showing(kael=SIXES)[self.kael_ref]
        battle = self.on_a_live_board(self.mira, self.kael_now())
        self.assertEqual(list(self.drawn()), [self.wolf_ref])
        self.assert_moved_on(before)
        Battle.objects.filter(pk=battle.pk).update(status=Battle.STATUS_FINISHED)
        self.assertIn(self.kael_ref, self.drawn())

    def test_a_battle_ended_since_the_page_read_it_costs_no_roll(self):
        """The page read the battles while one held Kael. It has ended, and
        another tab has thrown his save and pressed Roll, before the page
        holds the expedition's row."""
        battle = self.on_a_live_board(self.mira, self.kael_now())
        fights = services.live_fights(self.fresh())
        self.assertEqual(list(self.drawn()), [self.wolf_ref])
        Battle.objects.filter(pk=battle.pk).update(status=Battle.STATUS_FINISHED)
        kael = self.showing(kael=SIXES)[self.kael_ref]
        due.reroll(self.expedition.pk, self.game_master, kael.key, kael.shown)
        thrown = self.saves_shown()[self.kael_ref]
        drawn = due.bench_drawn(self.fresh(), self.game_master, fights=fights).saves
        assert drawn is not None
        self.assertEqual(
            {roll.row: roll.mark for roll in drawn.rolls}[self.kael_ref], thrown.shown
        )

    def test_a_save_the_board_rolled_at_the_same_pools_is_the_turn_s(self):
        """A save made here, a turn begun, and Kael then taken to a battle that
        rolls his save and moves nothing else of him: he owes none here."""
        Character.objects.filter(pk=self.kael.pk).update(
            constitution=18, fatigue_damage=0
        )
        kael = self.kael_now()
        fatigue, body = kael.pools()
        Character.objects.filter(pk=kael.pk).update(
            body_damage=body + math.ceil(body / 2)
        )
        self.accept(self.typed(self.showing()[self.kael_ref], 3))
        self.next_turn()
        self.assertIn(self.kael_ref, self.drawn())
        pools = self.kael_now().last_survival_save_pools

        battle, events = advance_turn(self.on_a_live_board(self.kael_now()).pk)

        self.assertTrue(
            any(
                event.payload.get("purpose") == SURVIVAL_ROLL_PURPOSE
                for event in events
            )
        )
        self.assertEqual(battle.status, Battle.STATUS_FINISHED)
        self.assertTrue(self.kael_now().is_alive)
        self.assertEqual(self.kael_now().last_survival_save_pools, pools)
        self.assertEqual(list(self.drawn()), [self.wolf_ref])

    def test_undo_of_a_set_waits_for_a_board_that_holds_any_of_them(self):
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        self.on_a_live_board(self.mira, self.kael_now())
        offered = undo.offer(self.fresh())
        self.assertEqual(offered.why_not, self.refusal_of("Kael"))
        with self.assertRaises(ExpeditionRefusal):
            self.undo()
        saves = ExpeditionEvent.objects.filter(kind=KIND_SURVIVAL_SAVE)
        self.assertFalse(saves.filter(undone_at__isnull=False).exists())


class UndoTest(SavesDueTestCase):
    def test_a_set_is_taken_back_in_one_press_and_owed_afresh(self):
        shown = self.showing(kael=ONES, wolf=ONES)
        kael, wolf = self.accept_all(*shown.values())
        offered = undo.offer(self.fresh())
        self.assertEqual(offered.event, wolf)
        self.assertEqual(len(offered.with_it), 1)
        line = self.undo()
        for save in (kael, wolf):
            save.refresh_from_db()
            self.assertIsNotNone(save.undone_at)
        self.assertEqual(
            line.lines,
            [words().log.saves_undone_with.format(line=offered.with_it[0])],
        )
        record = self.kael_now()
        self.assertEqual(
            (record.last_survival_save_pools, record.last_survival_save_at), ("", None)
        )
        again = self.showing()
        self.assertEqual(list(again), [self.kael_ref, self.wolf_ref])
        self.assertFalse(
            {roll.key for roll in shown.values()}
            & {roll.key for roll in again.values()}
        )

    def test_a_death_in_a_set_stands_and_the_rest_go(self):
        """Only a Game Master's revive reverses a death (#854)."""
        (mate,) = self.stand()
        ExpeditionFigure.objects.filter(pk=mate.pk).update(
            body_damage=mate.body_maximum * 2
        )
        shown = self.showing(kael=ONES, wolf=SIXES)
        mate_ref = next(
            ref for ref in shown if ref not in (self.kael_ref, self.wolf_ref)
        )
        shown[mate_ref] = self.typed(shown[mate_ref], 3)
        kael, wolf, third = self.accept_all(*shown.values())
        self.undo()
        for save, undone in ((kael, True), (wolf, False), (third, True)):
            save.refresh_from_db()
            self.assertEqual(save.undone_at is not None, undone)
        self.assertTrue(self.wolf_now().is_dead)

    def three_made(self) -> list[ExpeditionEvent]:
        """Kael's save, the wolf's and its mate's, made together: the lines,
        oldest first."""
        (mate,) = self.stand()
        ExpeditionFigure.objects.filter(pk=mate.pk).update(
            body_damage=mate.body_maximum * 2
        )
        return list(
            self.accept_all(*(self.typed(roll, 3) for roll in self.showing().values()))
        )

    def change_since(self, save: ExpeditionEvent) -> None:
        """Something else ends what a save's line left."""
        figure_id = save.payload.get(PAYLOAD_FIGURE)
        if figure_id is None:
            Character.objects.filter(pk=self.kael.pk).update(
                last_survival_save_pools="", last_survival_save_at=None
            )
        else:
            ExpeditionFigure.objects.filter(pk=figure_id).update(is_dead=True)

    def test_any_changed_since_is_set_aside_and_named_and_the_rest_go(self):
        for place, which in enumerate(("oldest", "middle", "newest")):
            with self.subTest(changed=which), transaction.atomic():
                saves = self.three_made()
                self.change_since(saves[place])
                line = self.undo()
                gone = [save for save in reversed(saves) if save != saves[place]]
                self.assertEqual(line.payload[PAYLOAD_UNDONE], gone[0].sequence)
                for save in saves:
                    save.refresh_from_db()
                    self.assertEqual(save.undone_at is None, save == saves[place])
                    self.assertEqual(save.undoable, save != saves[place])
                (left,) = [
                    said for said in line.lines if heading_of(saves[place]) in said
                ]
                self.assertEqual(len(line.lines), 2)
                self.assertTrue(left.startswith(self.left_as_it_is(saves[place])))
                transaction.set_rollback(True)

    def left_as_it_is(self, save: ExpeditionEvent) -> str:
        return words().log.save_not_undone_with.format(line=heading_of(save), reason="")

    def test_all_changed_since_refuses_and_sets_every_one_aside(self):
        saves = self.three_made()
        for save in saves:
            self.change_since(save)
        with self.assertRaises(undo.SetAside):
            self.undo()
        for save in saves:
            save.refresh_from_db()
            self.assertIsNone(save.undone_at)
            self.assertFalse(save.undoable)
        offered = undo.offer(self.fresh()).event
        self.assertNotIn(offered, saves)

    def test_a_later_save_at_the_same_pools_is_not_mistaken_for_it(self):
        line = self.accept(self.showing(kael=ONES)[self.kael_ref])
        character_services.roll_survival_save(
            self.kael.pk,
            actor=self.game_master,
            roller=FacesRoller(*ONES),
            is_game_master=True,
        )
        at = self.kael_now().last_survival_save_at
        with self.assertRaises(undo.SetAside):
            self.undo()
        self.assertEqual(self.kael_now().last_survival_save_at, at)
        # A line from before lines kept the time is held to the pools alone.
        payload = dict(line.payload)
        del payload[PAYLOAD_SAVED_AT_AFTER]
        ExpeditionEvent.objects.filter(pk=line.pk).update(
            payload=payload, undoable=True
        )
        self.undo()
        self.assertEqual(self.kael_now().last_survival_save_pools, "")

    def test_an_earlier_save_of_no_known_time_is_put_back_with_one(self):
        """A line from before lines kept the time says the pools alone."""
        self.accept(self.showing(kael=ONES)[self.kael_ref])
        self.next_turn()
        line = self.accept(self.showing(kael=ONES)[self.kael_ref])
        payload = dict(line.payload)
        del payload[PAYLOAD_SAVED_AT_BEFORE]
        ExpeditionEvent.objects.filter(pk=line.pk).update(payload=payload)
        self.undo()
        kael = self.kael_now()
        self.assertEqual(kael.last_survival_save_pools, payload[PAYLOAD_BEFORE])
        self.assertIsNotNone(kael.last_survival_save_at)


class EndpointTest(SavesDueTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.switch_to(self.game_master)

    def test_accept_one_and_accept_all_answer_with_the_lines_they_wrote(self):
        shown = self.showing(kael=ONES, wolf=ONES)
        answer = self.post_json(self.url("fighter_save"), as_sent(shown[self.kael_ref]))
        self.assertEqual(answer.status_code, 200)
        self.assertIn("Kael", answer.json()["said"])
        self.assertEqual(set(answer.json()["panels"]), set(ACTION_PANELS))
        self.next_turn()
        shown = self.showing(kael=ONES, wolf=ONES)
        answer = self.post_json(
            self.url("fighter_save"),
            {due.SET_OF_ROLLS: [as_sent(roll) for roll in shown.values()]},
        )
        self.assertEqual(answer.status_code, 200)
        for name in ("Kael", self.wolf.display_name):
            self.assertIn(name, answer.json()["said"])

    def undo_form(self) -> str:
        """Undo as a page just drawn offers it."""
        page = self.client.get(self.url("dashboard")).content.decode()
        return found(r'<form[^>]*class="expedition-undo".*?</form>', page)

    def test_undo_names_everybody_it_takes_back_before_it_is_pressed(self):
        shown = self.showing(kael=ONES, wolf=ONES)
        self.accept(shown[self.kael_ref])
        said = words().log
        alone = self.undo_form()
        self.assertIn('aria-describedby="expedition-undo-would"', alone)
        self.assertNotIn(said.undo_with_it, alone)
        self.next_turn()
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        offered = undo.offer(self.fresh())
        together = self.undo_form()
        self.assertIn(
            'aria-describedby="expedition-undo-would expedition-undo-with-it"', together
        )
        beside = found(r'<div[^>]*id="expedition-undo-with-it".*?</div>', together)
        self.assertIn(said.undo_with_it, beside)
        (line,) = offered.with_it
        self.assertIn(f"<li>{escape(line)}</li>", beside)
        self.assertIn("Kael", line)

    def test_undo_names_only_the_saves_that_will_go(self):
        """One whose record has changed since is set aside by the press, so it
        is not promised, whether it is the newest or one beside it."""
        for changed, kept in (
            (self.wolf_ref, "Kael"),
            (self.kael_ref, self.wolf.display_name),
        ):
            with self.subTest(changed=changed):
                self.next_turn()
                self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
                self.record_a_save_elsewhere(changed)
                offered = undo.offer(self.fresh())
                self.assertIn(kept, offered.line)
                self.assertEqual(offered.with_it, ())
                form = self.undo_form()
                self.assertIn(
                    escape(words().log.undo_would.format(line=offered.line)), form
                )
                self.assertNotIn(words().log.undo_with_it, form)
                assert offered.event is not None
                answer = self.post_json(
                    self.url("undo"), {"sequence": offered.event.sequence}
                )
                self.assertEqual(answer.status_code, 200)
                self.assertIn(offered.line, answer.json()["said"])

    def test_with_none_of_them_left_to_go_the_newest_is_named_and_refused(self):
        self.accept_all(*self.showing(kael=ONES, wolf=ONES).values())
        for ref in (self.wolf_ref, self.kael_ref):
            self.record_a_save_elsewhere(ref)
        offered = undo.offer(self.fresh())
        assert offered.event is not None
        self.assertEqual(offered.line, heading_of(offered.event))
        refused = self.post_json(self.url("undo"), {"sequence": offered.event.sequence})
        self.assertEqual(refused.status_code, 400)

    def record_a_save_elsewhere(self, ref: str) -> None:
        """Leave a fighter's record with a later save than the log's own."""
        later = {"last_survival_save_at": timezone.now()}
        if ref == self.kael_ref:
            Character.objects.filter(pk=self.kael.pk).update(**later)
        else:
            ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(**later)

    def test_a_stale_press_is_a_conflict_and_a_player_is_refused(self):
        roll = self.showing()[self.kael_ref]
        self.next_turn()
        stale = self.post_json(self.url("fighter_save"), as_sent(roll))
        self.assertEqual(stale.status_code, 409)
        fresh = self.showing()[self.kael_ref]
        self.switch_to(self.player)
        refused = self.post_json(self.url("fighter_save"), as_sent(fresh))
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(self.kael_now().last_survival_save_pools, "")
