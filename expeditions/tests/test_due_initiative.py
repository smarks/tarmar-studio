"""The rolls a turn's initiative asks for, shown before they are accepted
(tarmar-studio #561), the party's listed and the rest folded (#596).

Kael, Mira and the wolf each owe one. These tests hold the set to being one
set for every Game Master, thrown once; Accept and Accept all to what their
page showed; the order to the engine's; and Undo to one line at a time.
"""

from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.db import OperationalError
from django.utils.html import escape

from characters.models import Character
from common.signed_numbers import signed
from encounters.generation import TERRAINS
from expeditions import combat, due, initiative, services, undo
from expeditions.log_entries import heading_of
from expeditions.models import (
    KIND_BEASTS_ADDED,
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_TURN,
    Expedition,
    ExpeditionEvent,
    Pairing,
    RollDue,
)
from expeditions.panels import (
    ARRANGED_PANELS,
    HAPPENED_PANELS,
    PANEL_COMBAT,
    TURN_PANELS,
)
from expeditions.payload_keys import PAYLOAD_UNDONE
from expeditions.resolve import ROLL_AGAIN, ROLL_STATED
from expeditions.seating import DEFENDING, figure_ref, seat_name, seat_ref, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.views import DAYS_COUNT, DAYS_TERRAIN
from expeditions.wording import words

from .helpers import as_sent, bench_as_shown, press_undo
from .test_resolve import Named
from .test_workbench_resolve import ResolveTestCase


class InitiativeDueTestCase(ResolveTestCase):
    """Next turn pressed: three rolls owed, nobody's workbench choosing."""

    def setUp(self) -> None:
        super().setUp()
        self.next_turn()

    def fresh(self) -> Expedition:
        return Expedition.objects.get(pk=self.expedition.pk)

    def throw(self, *faces: int) -> dict[str, RollDue]:
        """The rolls due, by fighter, those not thrown yet thrown as named.
        Any throw not named fails."""
        roller = Named(*((face,) for face in faces))
        rows = due.ensure(self.fresh(), self.game_master, roller=roller)
        self.assertEqual(roller.waiting, [], "a face named was not thrown")
        fighters = {
            die.key: die.fighter
            for die in due._initiative_due(self.fresh())  # noqa: SLF001
        }
        return {fighters[row.key]: row for row in rows}

    def shown(self) -> dict[str, due.RollShown]:  # type: ignore[override]
        """Each roll as a page just drawn would accept it, by fighter."""
        return self.initiative_shown()

    def accept(self, roll: due.RollShown, by: Any = None) -> ExpeditionEvent:
        return due.accept_initiative(self.expedition.pk, by or self.game_master, roll)

    def accept_all(self, *rolls: due.RollShown) -> ExpeditionEvent:
        return due.accept_all_initiative(self.expedition.pk, self.game_master, rolls)

    def typed(self, roll: due.RollShown, total: object) -> due.RollShown:
        return due.RollShown(roll.key, total, roll.shown, roll.asked)

    def order(self) -> list[dict[str, Any]]:
        return initiative.of_turn(self.fresh()) or []

    def moving(self) -> list[str]:
        return [entry[initiative.REF] for entry in self.order()]

    def faces(self) -> dict[str, int]:
        return {entry[initiative.REF]: entry[initiative.FACE] for entry in self.order()}

    def everyone(self) -> list[str]:
        return [self.kael_ref, self.mira_ref, self.wolf_ref]

    def fell_the_wolf(self) -> None:
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])


class TheSetTest(InitiativeDueTestCase):
    def test_next_turn_rolls_nothing_and_a_roll_falls_due_for_each(self):
        self.assertEqual(self.kinds()[-1], KIND_TURN)
        self.assertIsNone(initiative.of_turn(self.fresh()))
        kinds = self.kinds()
        rows = self.throw(2, 5, 3)
        self.assertEqual(list(rows), self.everyone())
        self.assertEqual([row.faces for row in rows.values()], [[2], [5], [3]])
        self.assertEqual({row.dice for row in rows.values()}, {"1d6"})
        self.assertEqual(self.kinds(), kinds)
        self.assertIsNone(initiative.of_turn(self.fresh()))

    def test_every_game_master_and_every_page_reads_one_set(self):
        rows = self.throw(2, 5, 3)
        another = self.create_dm(username="another-gm")
        theirs = due.ensure(self.fresh(), another, roller=Named())
        self.assertEqual({row.pk for row in theirs}, {row.pk for row in rows.values()})
        self.assertEqual(self.throw(), rows)

    def test_a_turn_is_another_set_and_the_one_before_is_dropped(self):
        before = self.throw(2, 5, 3)
        self.next_turn()
        after = self.throw(1, 1, 1)
        self.assertFalse(
            {row.key for row in before.values()} & {row.key for row in after.values()}
        )
        self.assertEqual(RollDue.objects.count(), 3)

    def test_the_fight_s_first_is_due_before_any_turn_is_counted(self):
        """While there is a fight to order, and none is rolled for turn 0."""
        Expedition.objects.filter(pk=self.expedition.pk).update(turn=0)
        self.assertEqual(list(self.throw(1, 2, 3)), self.everyone())
        self.assertFalse(initiative.fight_is_on(self.fresh()))
        self.fell_the_wolf()
        self.assertEqual(self.throw(), {})
        self.assertFalse(RollDue.objects.exists())

    def test_the_workbench_s_roll_comes_first_beside_them(self):
        self.chosen()
        rows = due.ensure(
            self.fresh(), self.game_master, roller=Named((9,), (2,), (5,), (3,))
        )
        self.assertEqual([row.dice for row in rows], ["1d20", "1d6", "1d6", "1d6"])
        drawn = due.bench_drawn(self.fresh(), self.game_master)
        assert drawn.roll is not None and drawn.initiative is not None
        self.assertEqual(drawn.roll.value, 9)
        self.assertEqual([one.value for one in drawn.initiative.rolls], [2, 5, 3])

    def test_a_roll_is_drawn_with_whose_it_is_and_what_each_number_comes_to(self):
        self.throw(2, 5, 3)
        drawn = due.bench_drawn(self.fresh(), self.game_master).initiative
        assert drawn is not None
        said = words().roll
        self.assertEqual(drawn.accept_all, self.url("roll_initiative"))
        for seat, roll in zip(
            combat.seats_at_the_table(self.fresh()), drawn.rolls, strict=True
        ):
            adds = seated(seat, 1).dex_bonus
            with self.subTest(fighter=seat_ref(seat)):
                self.assertIn(
                    said.label.format(
                        dice="1d6", purpose="initiative", minimum=1, maximum=6
                    ),
                    roll.label,
                )
                # Shown, the name set apart and the dice; heard, all of it.
                name = seat_name(seat)
                self.assertTrue(roll.label.startswith(name))
                self.assertEqual(
                    roll.row_label,
                    said.row_label.format(
                        name=f"<strong>{escape(name)}</strong>", roll="1d6"
                    ),
                )
                self.assertEqual((roll.minimum, roll.maximum, roll.needs), (1, 6, ""))
                self.assertEqual(
                    roll.adds, said.adds.format(modifier=signed(adds)) if adds else ""
                )
                self.assertEqual(
                    [(band.lowest, band.highest, band.words) for band in roll.bands],
                    [
                        (
                            face,
                            face,
                            said.comes_to.format(
                                total=face + adds, purpose="initiative"
                            ),
                        )
                        for face in range(1, 7)
                    ],
                )
                self.assertEqual(roll.urls.roll, self.url("reroll"))
                self.assertEqual(roll.urls.accept, self.url("roll_initiative"))
        self.assertIn("Kael", drawn.rolls[0].label)

    def test_a_page_with_every_roll_thrown_takes_no_lock(self):
        self.throw(2, 5, 3)
        with mock.patch.object(due, "locked", side_effect=AssertionError("locked")):
            self.assertIsNotNone(
                due.bench_drawn(self.fresh(), self.game_master).initiative
            )

    def test_a_player_or_an_expedition_ended_is_shown_none_and_writes_none(self):
        self.assertIsNone(due.bench_drawn(self.fresh(), self.player).initiative)
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertIsNone(due.bench_drawn(self.fresh(), self.game_master).initiative)
        self.assertFalse(RollDue.objects.exists())


class RollAgainTest(InitiativeDueTestCase):
    def test_one_is_thrown_again_and_the_rest_stand(self):
        rows = self.throw(2, 5, 3)
        mira = rows[self.mira_ref]
        due.reroll(
            self.expedition.pk,
            self.game_master,
            mira.key,
            due.proposal_mark(mira),
            roller=Named((1,)),
        )
        after = self.throw()
        self.assertEqual([row.faces for row in after.values()], [[2], [1], [3]])
        self.assertEqual([row.times_rolled for row in after.values()], [1, 2, 1])
        with self.assertRaises(MovedOn):
            due.reroll(
                self.expedition.pk, self.game_master, mira.key, due.proposal_mark(mira)
            )


class AcceptOneTest(InitiativeDueTestCase):
    def test_it_is_kept_and_the_rest_are_still_owed(self):
        before = self.fresh().initiative
        rows = self.throw(2, 5, 3)
        line = self.accept(self.shown()[self.mira_ref])
        self.assertEqual(line.kind, KIND_INITIATIVE_ROLLED)
        self.assertEqual(self.faces(), {self.mira_ref: 5})
        self.assertEqual(line.payload[initiative.PAYLOAD_BEFORE], before)
        self.assertEqual(
            line.payload[initiative.PAYLOAD_AFTER], self.fresh().initiative
        )
        self.assertEqual(len(line.lines), 1)
        self.assertIn(words().log.initiative_joined.format(names="Mira"), line.message)
        left = self.throw()
        self.assertEqual(list(left), [self.kael_ref, self.wolf_ref])
        self.assertEqual(left[self.kael_ref].pk, rows[self.kael_ref].pk)
        reading = combat.combat_table(self.fresh()).initiative
        self.assertTrue(reading.rolled and reading.is_owed)
        self.assertEqual(reading.joined, (self.kael.name, self.wolf.display_name))

    def test_the_line_says_rolled_or_typed_and_how_often_roll_was_pressed(self):
        log = words().log
        self.throw(2, 5, 3)
        rows = self.shown()
        rolled = self.accept(rows[self.kael_ref])
        self.assertIn(log.rolled_faces.format(faces=2, again=""), rolled.lines[0])
        mira = self.throw()[self.mira_ref]
        due.reroll(
            self.expedition.pk,
            self.game_master,
            mira.key,
            due.proposal_mark(mira),
            roller=Named((1,)),
        )
        typed = self.accept(self.typed(self.shown()[self.mira_ref], 6))
        self.assertIn(
            log.stated_faces.format(total=6, again=log.rolled_again_once),
            typed.lines[0],
        )
        (kept,) = typed.payload[initiative.PAYLOAD_ROLLS]
        self.assertEqual(
            (kept["faces"], kept[ROLL_STATED], kept[ROLL_AGAIN]), ([6], True, 1)
        )

    def test_accepted_one_by_one_in_any_order_the_ties_fall_as_the_engine_s(self):
        """Everyone on one total and one adjDEX: the list written before the
        fight breaks the tie, not who was accepted first."""
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            dexterity=12
        )
        self.throw(4, 4, 1)
        for ref in (self.wolf_ref, self.mira_ref, self.kael_ref):
            self.accept(self.shown()[ref])
        singly = self.order()
        self.assertLess(
            self.moving().index(self.kael_ref), self.moving().index(self.mira_ref)
        )
        self.next_turn()
        self.throw(4, 4, 1)
        self.accept_all(*self.shown().values())
        self.assertEqual(self.order(), singly)

    def test_the_last_one_in_puts_the_workbench_on_the_first_to_move(self):
        self.throw(1, 6, 1)
        for ref in (self.kael_ref, self.wolf_ref):
            self.accept(self.shown()[ref])
            self.assertEqual(self.read().actor, "")
        self.accept(self.shown()[self.mira_ref])
        self.assertEqual(self.read().actor, self.moving()[0])

    def test_each_page_out_of_step_or_wrong_number_is_refused_and_takes_nothing(self):
        self.throw(2, 5, 3)
        kael = self.shown()[self.kael_ref]
        kinds = self.kinds()
        for name, roll, refusal in (
            ("another throw", due.RollShown(kael.key, 2, "2,2", kael.asked), MovedOn),
            ("no key it knows", due.RollShown("0", 2, kael.shown, kael.asked), MovedOn),
            ("another asked", due.RollShown(kael.key, 2, kael.shown, "1d6"), MovedOn),
            (
                "nothing shown",
                due.RollShown(kael.key, 2, None, kael.asked),
                ExpeditionRefusal,
            ),
            (
                "nothing asked",
                due.RollShown(kael.key, 2, kael.shown, None),
                ExpeditionRefusal,
            ),
            ("too low", self.typed(kael, 0), ExpeditionRefusal),
            ("too high", self.typed(kael, 7), ExpeditionRefusal),
            ("no number", self.typed(kael, "4"), ExpeditionRefusal),
            ("true", self.typed(kael, True), ExpeditionRefusal),
        ):
            with self.subTest(name), self.assertRaises(refusal) as refused:
                self.accept(roll)
            if isinstance(refused.exception, MovedOn):
                self.assertEqual(refused.exception.panels, TURN_PANELS)
            self.assertEqual(self.kinds(), kinds)
            self.assertEqual(len(self.throw()), 3)

    def test_a_wound_since_the_page_was_drawn_refuses_it_and_keeps_the_die(self):
        """What the page said the number comes to is no longer so."""
        rows = self.throw(2, 5, 3)
        kael = self.shown()[self.kael_ref]
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue - 1
        )
        with self.assertRaises(MovedOn):
            self.accept(kael)
        again = self.throw()[self.kael_ref]
        self.assertEqual((again.pk, again.faces), (rows[self.kael_ref].pk, [2]))
        self.accept(self.shown()[self.kael_ref])
        self.assertEqual(self.faces(), {self.kael_ref: 2})

    def test_any_game_master_may_accept_it_and_no_player(self):
        self.throw(2, 5, 3)
        kael = self.shown()[self.kael_ref]
        with self.assertRaises(PermissionDenied):
            self.accept(kael, by=self.player)
        self.accept(kael, by=self.create_dm(username="another-gm"))
        self.assertEqual(self.faces(), {self.kael_ref: 2})

    def test_it_is_never_taken_for_the_workbench_s_die_nor_the_other_way(self):
        self.chosen()
        page, _showing = bench_as_shown(self.fresh(), self.game_master, Named((9,)))
        kael = self.shown()[self.kael_ref]
        for press in (due.accept, due.accept_all):
            with self.subTest(press=press.__name__), self.assertRaises(MovedOn):
                press(
                    self.expedition.pk,
                    self.game_master,
                    due.BenchShown(
                        page.seen, page.held, page.asked, kael.key, kael.shown
                    ),
                    3,
                )
        with self.assertRaises(MovedOn):
            self.accept(due.RollShown(page.key, 3, page.shown, page.asked))
        self.assertFalse(Pairing.objects.exists())
        self.assertIsNone(initiative.of_turn(self.fresh()))


class AcceptAllTest(InitiativeDueTestCase):
    def test_each_is_taken_at_the_number_sent_in_one_line(self):
        self.throw(2, 5, 3)
        rolls = self.shown()
        line = self.accept_all(
            rolls[self.wolf_ref],
            self.typed(rolls[self.kael_ref], 6),
            rolls[self.mira_ref],
        )
        self.assertEqual(
            self.faces(), {self.kael_ref: 6, self.mira_ref: 5, self.wolf_ref: 3}
        )
        self.assertEqual(
            [
                (roll["faces"], roll[ROLL_STATED])
                for roll in line.payload[initiative.PAYLOAD_ROLLS]
            ],
            [([6], True), ([5], False), ([3], False)],
        )
        self.assertEqual(len(line.lines), 3)
        # Everyone rolled at once, so the line names nobody apart.
        names = words().combat_panel.initiative_joiner.join(
            entry[initiative.NAME] for entry in self.order()
        )
        self.assertEqual(
            line.message,
            words().log.initiative_rolled.format(turn=1, joined="", order=names),
        )
        self.assertFalse(RollDue.objects.exists())
        self.assertEqual(self.read().actor, self.moving()[0])

    def test_one_that_cannot_be_taken_refuses_the_whole_set(self):
        self.throw(2, 5, 3)
        rolls = self.shown()
        kael, mira, wolf = rolls.values()
        kinds, before = self.kinds(), self.fresh().initiative
        for name, given in (
            ("one too high", (kael, mira, self.typed(wolf, 7))),
            ("one stale", (kael, mira, due.RollShown(wolf.key, 3, "2,3", wolf.asked))),
            ("one missing", (kael, mira)),
            ("one twice", (kael, mira, mira)),
            ("none", ()),
        ):
            with self.subTest(name), self.assertRaises(ExpeditionRefusal):
                self.accept_all(*given)
            self.assertEqual(self.kinds(), kinds)
            self.assertEqual(self.fresh().initiative, before)
            self.assertEqual(len(self.throw()), 3)

    def test_the_refusal_of_a_number_says_whose_it_is(self):
        self.throw(2, 5, 3)
        kael, mira, wolf = self.shown().values()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.accept_all(kael, self.typed(mira, "x"), wolf)
        self.assertEqual(
            str(refused.exception),
            words().refusals.roll_of_a_set_refused.format(
                name="Mira", reason=words().refusals.stated_not_a_number
            ),
        )

    def test_with_nothing_owed_it_says_so(self):
        self.roll_initiative_as_shown()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.accept_all()
        self.assertEqual(
            str(refused.exception),
            words().refusals.initiative_already_rolled.format(turn=1),
        )

    def test_the_rest_after_one_was_accepted(self):
        self.throw(2, 5, 3)
        self.accept(self.shown()[self.kael_ref])
        line = self.accept_all(*self.shown().values())
        self.assertEqual(len(line.lines), 2)
        self.assertEqual(set(self.moving()), set(self.everyone()))


class WhoeverComesAndGoesTest(InitiativeDueTestCase):
    def test_one_who_joins_owes_a_roll_and_a_page_without_them_is_refused(self):
        self.throw(2, 5, 3)
        rolls = self.shown()
        (newcomer,) = self.stand()
        with self.assertRaises(MovedOn) as refused:
            self.accept_all(*rolls.values())
        self.assertEqual(
            str(refused.exception), words().refusals.initiative_fighters_moved_on
        )
        rows = self.throw(6)
        self.assertEqual(rows[figure_ref(newcomer.pk)].faces, [6])
        self.accept_all(*self.shown().values())
        self.assertEqual(self.faces()[figure_ref(newcomer.pk)], 6)

    def test_one_who_joins_once_the_rest_are_in_follows_until_theirs_is(self):
        self.throw(2, 5, 3)
        self.accept_all(*self.shown().values())
        moving = self.moving()
        (newcomer,) = self.stand()
        ref = figure_ref(newcomer.pk)
        self.assertEqual([one.ref for one in self.read().actors], [*moving, ref])
        self.assertEqual(list(self.throw(6)), [ref])
        self.accept(self.shown()[ref])
        self.assertEqual([one.ref for one in self.read().actors], self.moving())

    def test_one_who_leaves_or_falls_owes_none_and_the_rest_go_on(self):
        self.stand()
        self.throw(2, 5, 3, 4)
        rolls = self.shown()
        services.remove_member(self.expedition.pk, self.game_master, self.mira.pk)
        self.fell_the_wolf()
        for ref in (self.mira_ref, self.wolf_ref):
            with self.subTest(fighter=ref), self.assertRaises(MovedOn):
                self.accept(rolls[ref])
        self.assertNotIn(self.mira_ref, self.throw())
        self.assertEqual(RollDue.objects.count(), 2)
        self.accept_all(*self.shown().values())
        self.assertEqual(len(self.order()), 2)

    def test_one_accepted_and_then_struck_down_keeps_their_place_on_the_record(self):
        self.stand()
        self.throw(2, 5, 3, 4)
        self.accept(self.shown()[self.wolf_ref])
        self.fell_the_wolf()
        self.accept_all(*self.shown().values())
        self.assertEqual(self.moving()[-1], self.wolf_ref)
        self.assertFalse(combat.combat_table(self.fresh()).initiative.is_owed)


class OnceAcceptedTest(InitiativeDueTestCase):
    """What becomes of the rolls shown once they are accepted, and the total
    set by hand, the one other way initiative is written."""

    def test_the_rolls_shown_are_spent_and_a_page_showing_one_is_refused(self):
        self.throw(2, 5, 3)
        stale = self.shown()[self.kael_ref]
        self.accept_all(*self.shown().values())
        self.assertFalse(RollDue.objects.exists())
        with self.assertRaises(MovedOn):
            self.accept(stale)

    def test_undone_at_once_the_spent_rolls_are_not_shown_again(self):
        first = self.throw(2, 5, 3)
        self.accept_all(*self.shown().values())
        self.undo_the_turn_s_initiative()
        again = self.throw(4, 4, 4)
        self.assertEqual({row.faces[0] for row in again.values()}, {4})
        self.assertEqual(
            [row.key for row in again.values()], [row.key for row in first.values()]
        )

    def test_a_total_by_hand_waits_for_that_fighter_s_roll_alone(self):
        self.throw(2, 5, 3)
        self.accept(self.shown()[self.kael_ref])
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.set_initiative_as_shown(self.mira_ref, 9)
        self.assertEqual(
            str(refused.exception), words().refusals.initiative_not_in_order
        )
        self.set_initiative_as_shown(self.kael_ref, 40)
        self.assertEqual(list(self.throw()), [self.mira_ref, self.wolf_ref])
        self.accept_all(*self.shown().values())
        self.assertEqual(self.moving()[0], self.kael_ref)


class WhileRollsAreOwedTest(InitiativeDueTestCase):
    def test_nothing_else_waits_for_them(self):
        """A stance, a choice and a blow are taken as before: blows are
        struck in order of adjusted DEX, which no roll changes."""
        self.throw(2, 5, 3)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.kael_ref, DEFENDING, True
        )
        self.chosen()
        page, showing = bench_as_shown(self.fresh(), self.game_master, Named((2,)))
        due.accept(self.expedition.pk, self.game_master, page, showing)
        self.assertEqual(len(self.shown()), 3)


class UndoTest(InitiativeDueTestCase):
    def undo(self) -> ExpeditionEvent:
        return press_undo(self.expedition.pk, self.game_master)

    def test_an_accepted_roll_is_owed_again_and_the_one_before_it_stands(self):
        self.throw(2, 5, 3)
        self.accept(self.shown()[self.kael_ref])
        self.accept(self.shown()[self.mira_ref])
        self.undo()
        self.assertEqual(self.faces(), {self.kael_ref: 2})
        self.assertEqual(self.throw(6)[self.mira_ref].faces, [6])
        self.undo()
        self.assertEqual(self.order(), [])

    def test_accept_all_is_one_step(self):
        self.throw(2, 5, 3)
        self.accept_all(*self.shown().values())
        self.assertEqual(self.read().actor, self.moving()[0])
        self.undo()
        self.assertIsNone(initiative.of_turn(self.fresh()))
        self.assertEqual(len(self.throw(1, 6, 1)), 3)
        # Who moves first is open again, and is another once another set is in.
        said = words().workbench
        read = self.read()
        self.assertEqual(
            (read.actor, read.unchosen_why_not),
            ("", said.waits_for_initiative.format(next_actor=said.next_actor_button)),
        )
        self.accept_all(*self.shown().values())
        self.assertEqual(self.moving()[0], self.mira_ref)
        self.assertEqual(self.read().actor, self.mira_ref)

    def test_the_turn_before_s_initiative_is_back_with_its_turn(self):
        """With none of the new turn's rolls accepted, Undo offers the turn.
        Taken back, the order stands as it was rolled, nothing is owed, and
        the line offered is the last before the turn."""
        self.throw(2, 5, 3)
        self.accept_all(*self.shown().values())
        self.kael_strikes_and_misses()
        offered, order = self.shown_undo(), self.order()
        self.assertEqual(len(order), 3)
        self.next_turn()
        self.assertEqual(self.order(), [])
        assert offered is not None
        self.assertEqual(self.undo().payload[PAYLOAD_UNDONE], offered + 1)
        self.assertEqual((self.fresh().turn, self.order()), (1, order))
        self.assertEqual(self.shown(), {})
        self.assertEqual(self.shown_undo(), offered)
        self.next_turn()
        self.assertEqual(self.order(), [])
        self.assertEqual(len(self.throw(1, 1, 1)), 3)

    def kael_strikes_and_misses(self) -> None:
        self.chosen()
        page, showing = bench_as_shown(self.fresh(), self.game_master, Named((2,)))
        due.accept(self.expedition.pk, self.game_master, page, showing)

    def shown_undo_kind(self, kind: str) -> ExpeditionEvent | None:
        """The line Undo offers now, when it is of a kind."""
        offered, _why = undo.next_undo(self.fresh())
        return offered if offered is not None and offered.kind == kind else None


class FromThePageTest(InitiativeDueTestCase):
    """The endpoints: what each takes, and what it draws again."""

    def setUp(self) -> None:
        super().setUp()
        self.throw(2, 5, 3)
        self.login_as(self.game_master)

    def sent(self, roll: due.RollShown, total: object = None) -> dict[str, object]:
        return {
            due.KEY: roll.key,
            due.TOTAL: str(roll.total if total is None else total),
            due.SHOWN: roll.shown,
            due.ASKED: roll.asked,
        }

    def test_accept_takes_one(self):
        answer = self.post_json(
            self.url("roll_initiative"), self.sent(self.shown()[self.mira_ref], 4)
        )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(tuple(answer.json()["panels"]), TURN_PANELS)
        self.assertEqual(self.faces(), {self.mira_ref: 4})

    def test_accept_all_takes_the_list(self):
        rolls = [self.sent(roll) for roll in self.shown().values()]
        answer = self.post_json(self.url("roll_initiative"), {due.SET_OF_ROLLS: rolls})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(
            self.faces(), {self.kael_ref: 2, self.mira_ref: 5, self.wolf_ref: 3}
        )
        again = self.post_json(self.url("roll_initiative"), {due.SET_OF_ROLLS: rolls})
        self.assertEqual(again.status_code, 409)
        self.assertEqual(tuple(again.json()["panels"]), TURN_PANELS)

    def test_what_is_no_list_of_rolls_is_refused(self):
        for given in (None, "all", {}, [1], [None]):
            with self.subTest(given=given):
                answer = self.post_json(
                    self.url("roll_initiative"), {due.SET_OF_ROLLS: given}
                )
                self.assertEqual(answer.json()["error"], words().refusals.nothing_seen)
        self.assertIsNone(initiative.of_turn(self.fresh()))

    def test_roll_throws_one_again(self):
        kael = self.shown()[self.kael_ref]
        answer = self.post_json(
            self.url("reroll"), {due.KEY: kael.key, due.SHOWN: kael.shown}
        )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(tuple(answer.json()["panels"]), ARRANGED_PANELS)
        row = self.throw()[self.kael_ref]
        self.assertEqual(row.times_rolled, 2)
        self.assertEqual(
            answer.json()["said"],
            words().roll.thrown_again.format(total=due.shown_total(row)),
        )

    def test_a_player_is_refused_each(self):
        kael = self.sent(self.shown()[self.kael_ref])
        self.switch_to(self.player)
        for name, body in (
            ("roll_initiative", kael),
            ("roll_initiative", {due.SET_OF_ROLLS: [kael]}),
            ("reroll", kael),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.post_json(self.url(name), body).status_code, 403)
        self.assertIsNone(initiative.of_turn(self.fresh()))
        self.assertEqual({row.times_rolled for row in RollDue.objects.all()}, {1})

    def test_roll_from_a_page_of_the_turn_before_draws_all_a_turn_touches(self):
        kael = self.sent(self.shown()[self.kael_ref])
        self.next_turn()
        answer = self.post_json(self.url("reroll"), kael)
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json()["error"], words().roll.moved_on)
        self.assertEqual(tuple(answer.json()["panels"]), TURN_PANELS)


class FoldedTest(InitiativeDueTestCase):
    """The party's rolls listed, everybody else's folded, and what the last of
    the party's takes with it (issue #596)."""

    def drawn(self) -> due.RollSet:
        drawn = due.bench_drawn(self.fresh(), self.game_master).initiative
        assert drawn is not None
        return drawn

    def accept_with(
        self, ref: str, rolls: dict[str, due.RollShown], *others: due.RollShown
    ) -> ExpeditionEvent:
        """Accept one, the folded rolls sent beside it."""
        return due.accept_initiative(
            self.expedition.pk, self.game_master, rolls[ref], others
        )

    def test_the_party_is_listed_and_everyone_else_is_folded_and_counted(self):
        self.throw(2, 5, 3)
        said = words().combat_panel
        drawn = self.drawn()
        self.assertEqual(
            [roll.row for roll in drawn.listed], [self.kael_ref, self.mira_ref]
        )
        self.assertEqual([roll.row for roll in drawn.folded], [self.wolf_ref])
        self.assertEqual(
            drawn.fold_line,
            said.initiative_others_one.format(others=said.others_heading, count=1),
        )
        self.stand()
        self.assertEqual(
            self.drawn().fold_line,
            said.initiative_others.format(others=said.others_heading, count=2),
        )

    def test_only_the_last_of_the_party_s_is_marked_as_taking_the_fold(self):
        self.throw(2, 5, 3)
        self.assertEqual(
            [(roll.sends_folded_as, roll.takes_folded) for roll in self.drawn().rolls],
            [(due.OTHER_ROLLS, False), (due.OTHER_ROLLS, False), ("", False)],
        )
        self.accept(self.shown()[self.kael_ref])
        self.assertEqual(
            [(roll.sends_folded_as, roll.takes_folded) for roll in self.drawn().rolls],
            [(due.OTHER_ROLLS, True), ("", False)],
        )

    def test_the_last_of_the_party_takes_the_fold_in_one_line(self):
        self.throw(2, 5, 3)
        rolls = self.shown()
        wolf = self.typed(rolls[self.wolf_ref], 6)
        self.accept_with(self.kael_ref, rolls, wolf)
        self.assertEqual(self.faces(), {self.kael_ref: 2})
        line = self.accept_with(self.mira_ref, rolls, wolf)
        self.assertEqual(
            self.faces(), {self.kael_ref: 2, self.mira_ref: 5, self.wolf_ref: 6}
        )
        self.assertEqual(self.kinds()[-2:], [KIND_INITIATIVE_ROLLED] * 2)
        self.assertEqual(
            [roll["faces"] for roll in line.payload[initiative.PAYLOAD_ROLLS]],
            [[5], [6]],
        )
        self.assertEqual(len(line.lines), 2)
        self.assertFalse(RollDue.objects.exists())
        self.assertEqual(self.read().actor, self.moving()[0])

    def test_one_that_is_not_the_last_does_not_look_at_the_fold(self):
        self.throw(2, 5, 3)
        rolls = self.shown()
        self.accept_with(self.kael_ref, rolls, self.typed(rolls[self.wolf_ref], 99))
        self.assertEqual(self.faces(), {self.kael_ref: 2})

    def test_a_folded_one_accepted_by_itself_takes_nobody_with_it(self):
        self.throw(2, 5, 3)
        self.accept(self.shown()[self.wolf_ref])
        self.assertEqual(self.faces(), {self.wolf_ref: 3})
        self.accept_with(self.kael_ref, self.shown())
        self.accept_with(self.mira_ref, self.shown())
        self.assertEqual(len(self.order()), 3)

    def test_a_fold_that_cannot_be_taken_refuses_the_last_of_the_party_s(self):
        """Nothing is then taken, and a number refused is named as whose it
        is: the refusal stands outside the fold."""
        self.throw(2, 5, 3)
        self.accept(self.shown()[self.kael_ref])
        rolls = self.shown()
        wolf = rolls[self.wolf_ref]
        kinds = self.kinds()
        moved_on = words().refusals.initiative_fighters_moved_on
        for name, others, refusal, reason in (
            ("too high", (self.typed(wolf, 7),), ExpeditionRefusal, "Wolf"),
            (
                "thrown again since",
                (due.RollShown(wolf.key, 3, "2,3", wolf.asked),),
                MovedOn,
                words().roll.moved_on,
            ),
            ("not shown", (), MovedOn, moved_on),
            ("shown twice", (wolf, wolf), MovedOn, moved_on),
        ):
            with self.subTest(name):
                with self.assertRaises(refusal) as refused:
                    self.accept_with(self.mira_ref, rolls, *others)
                self.assertIn(
                    self.wolf.display_name if reason == "Wolf" else reason,
                    str(refused.exception),
                )
                self.assertEqual(self.kinds(), kinds)
                self.assertEqual(self.faces(), {self.kael_ref: 2})
                self.assertEqual(len(self.throw()), 2)

    def test_a_page_with_no_fold_takes_its_own_and_leaves_the_rest_waiting(self):
        """One drawn before there was a fold sends none: nothing it typed for
        a monster is lost, and Accept all is still there."""
        self.throw(2, 5, 3)
        self.login_as(self.game_master)
        for ref in (self.kael_ref, self.mira_ref):
            answer = self.post_json(
                self.url("roll_initiative"), as_sent(self.shown()[ref])
            )
            self.assertEqual(answer.status_code, 200)
        self.assertEqual(set(self.faces()), {self.kael_ref, self.mira_ref})
        self.assertEqual(list(self.throw()), [self.wolf_ref])
        self.assertIn("data-roll-set-accept", answer.json()["panels"][PANEL_COMBAT])

    def test_a_tie_with_one_from_the_fold_falls_as_accept_all_has_it(self):
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            dexterity=12
        )
        self.throw(4, 4, 4)
        rolls = self.shown()
        self.accept_with(self.mira_ref, rolls, rolls[self.wolf_ref])
        self.accept_with(self.kael_ref, rolls, rolls[self.wolf_ref])
        singly = self.order()
        self.next_turn()
        self.throw(4, 4, 4)
        self.accept_all(*self.shown().values())
        self.assertEqual(self.order(), singly)

    def test_from_the_page_the_fold_goes_with_the_last_of_the_party_s(self):
        self.throw(2, 5, 3)
        self.accept(self.shown()[self.kael_ref])
        rolls = self.shown()
        self.login_as(self.game_master)
        sent = as_sent(rolls[self.mira_ref])
        refused = self.post_json(
            self.url("roll_initiative"), {**sent, due.OTHER_ROLLS: "all"}
        )
        self.assertEqual(refused.json()["error"], words().refusals.nothing_seen)
        answer = self.post_json(
            self.url("roll_initiative"),
            {**sent, due.OTHER_ROLLS: [as_sent(rolls[self.wolf_ref])]},
        )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(tuple(answer.json()["panels"]), TURN_PANELS)
        self.assertEqual(len(self.order()), 3)

    def test_the_fold_is_drawn_shut_under_the_party_s_and_saves_have_none(self):
        self.login_as(self.game_master)
        page = self.client.get(self.expedition.get_absolute_url()).content.decode()
        fold = page.index("data-roll-set-folded")
        tag = page[page.rindex("<details", 0, fold) : page.index(">", fold)]
        self.assertIn('data-expedition-details="initiative-others"', tag)
        self.assertNotIn(" open", tag)
        first, second, wolf = (
            page.index(f'id="expedition-initiative-rolls-{ref}"')
            for ref in self.everyone()
        )
        self.assertTrue(first < second < fold < wolf)
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue * 2
        )
        saves = due.bench_drawn(self.fresh(), self.game_master).saves
        assert saves is not None
        self.assertEqual((saves.folded, saves.listed), ((), saves.rolls))
        self.assertEqual(saves.rolls[0].sends_folded_as, "")


class OnlyTheOthersOweTest(InitiativeDueTestCase):
    """Nobody of the party owes a roll, and somebody else does: theirs are
    taken by the press that left it so (issue #596)."""

    def setUp(self) -> None:
        super().setUp()
        self.throw(2, 5, 3)
        self.login_as(self.game_master)

    def everyone_is_in(self) -> None:
        self.accept_all(*self.shown().values())

    def take(self, *faces: int) -> ExpeditionEvent | None:
        roller = Named(*((face,) for face in faces))
        taken = due.take_the_others_initiative(
            self.expedition.pk, self.game_master, roller=roller
        )
        self.assertEqual(roller.waiting, [], "a face named was not thrown")
        return taken

    def add_wolves(self, count: int = 1) -> Any:
        return self.post_json(
            self.url("beasts_add"), {"beast": self.wolf.beast.name, "count": count}
        )

    def undo(self) -> Any:
        return self.post_json(self.url("undo"), {"sequence": self.shown_undo()})

    def last_line(self) -> ExpeditionEvent:
        line = self.expedition.events.order_by("sequence").last()
        assert line is not None
        return line

    def test_monsters_that_join_in_the_middle_of_a_turn_are_in_the_order_at_once(self):
        self.everyone_is_in()
        before = self.faces()
        answer = self.add_wolves(2)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(self.kinds()[-2:], [KIND_BEASTS_ADDED, KIND_INITIATIVE_ROLLED])
        self.assertEqual(len(self.order()), 5)
        self.assertEqual({ref: self.faces()[ref] for ref in before}, before)
        self.assertFalse(RollDue.objects.exists())
        # No die was shown first, so the line under each gives its number.
        line = self.last_line()
        self.assertEqual(line.created_by, self.game_master)
        rolls = line.payload[initiative.PAYLOAD_ROLLS]
        self.assertEqual((len(line.lines), len(rolls)), (2, 2))
        for told, roll in zip(line.lines, rolls, strict=True):
            self.assertIn(
                words().log.rolled_faces.format(faces=roll["faces"][0], again=""), told
            )
        self.assertTrue(answer.json()["said"].endswith(heading_of(line)))
        self.assertIn(self.wolf.beast.name, answer.json()["said"])
        self.assertNotIn("data-roll-set", answer.json()["panels"][PANEL_COMBAT])

    def test_while_one_of_the_party_owes_one_theirs_wait(self):
        self.accept(self.shown()[self.kael_ref])
        self.add_wolves()
        self.assertEqual(self.faces(), {self.kael_ref: 2})
        self.assertIsNone(self.take())

    def test_the_last_of_the_party_who_owes_one_falls(self):
        """What the page showed for the wolf is what is taken."""
        self.accept(self.shown()[self.kael_ref])
        answer = self.post_json(
            self.url("member_pools", self.mira.pk), {"fatigue": "0"}
        )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(self.faces(), {self.kael_ref: 2, self.wolf_ref: 3})
        self.assertIn(heading_of(self.last_line()), answer.json()["said"])

    def test_the_last_of_the_party_who_owes_one_goes(self):
        self.accept(self.shown()[self.kael_ref])
        self.post_json(self.url("party_remove", self.mira.pk), {})
        self.assertEqual(self.faces(), {self.kael_ref: 2, self.wolf_ref: 3})

    def test_a_person_healed_on_their_sheet_is_in_the_order_and_the_log_drawn(self):
        self.everyone_is_in()
        self.post_json(self.url("people_add"), {"person": "Thief", "count": 1})
        person = self.expedition.figures.get(character__isnull=False)
        ref = figure_ref(person.pk)
        assert person.character is not None
        # The line that took theirs is let stand; the next turn finds them down.
        hurt = Character.objects.filter(pk=person.character.pk)
        hurt.update(fatigue_damage=person.character.pools()[0])
        self.next_turn()
        self.everyone_is_in()
        self.assertNotIn(ref, self.faces())
        hurt.update(fatigue_damage=0)
        answer = self.post_json(self.url("figure_sheet_changed", person.pk), {})
        self.assertEqual(answer.status_code, 200)
        self.assertIn(ref, self.faces())
        self.assertEqual(tuple(answer.json()["panels"]), HAPPENED_PANELS)
        self.assertEqual(answer.json()["said"], heading_of(self.last_line()))

    def test_with_nobody_of_the_party_able_to_act_nobody_owes_one(self):
        self.everyone_is_in()
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            fatigue_damage=self.fatigue
        )
        before = self.order()
        self.add_wolves()
        self.assertEqual(self.order(), before)
        self.assertIsNone(self.take())

    def test_a_page_read_takes_none_and_shows_them_folded(self):
        """They stood by no press of the dashboard's: reading the page writes
        no line, and Accept all is there for them."""
        self.everyone_is_in()
        self.stand()
        kinds, before = self.kinds(), self.order()
        for _look in range(2):
            page = self.client.get(self.expedition.get_absolute_url())
            self.assertContains(page, "data-roll-set-folded")
            self.assertContains(page, "data-roll-set-accept")
            self.assertNotContains(page, "data-roll-set-listed")
        self.assertEqual((self.kinds(), self.order()), (kinds, before))
        # Nor does a Roll of one of them, which would take what it threw.
        (shown,) = self.shown().values()
        self.post_json(self.url("reroll"), {due.KEY: shown.key, due.SHOWN: shown.shown})
        self.assertEqual(self.kinds(), kinds)

    def test_undone_they_wait_to_be_accepted_for_the_rest_of_the_turn(self):
        self.everyone_is_in()
        before = self.order()
        self.add_wolves()
        answer = self.undo()
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(self.order(), before)
        panel = answer.json()["panels"][PANEL_COMBAT]
        self.assertIn("data-roll-set-folded", panel)
        self.assertIn("data-roll-set-accept", panel)
        # Another change does not take them either, nor the next to join.
        self.add_wolves()
        self.assertEqual(self.order(), before)
        self.accept_all(*self.shown().values())
        self.assertEqual(len(self.order()), 5)
        # The next turn begins afresh.
        self.next_turn()
        self.everyone_is_in()
        self.add_wolves()
        self.assertEqual(len(self.order()), 6)

    def test_a_total_set_by_hand_and_undone_holds_them_back_too(self):
        self.everyone_is_in()
        self.set_initiative_as_shown(self.kael_ref, 40)
        self.assertEqual(self.kinds()[-1], KIND_INITIATIVE_SET)
        self.undo()
        before = self.order()
        self.add_wolves()
        self.assertEqual(self.order(), before)

    def test_a_failure_to_take_them_still_answers_with_the_change_made(self):
        """The wolves are standing: an answer that said not would have the
        press made again, and more of them stood."""
        for name, failure in (
            ("a refusal", ExpeditionRefusal("no")),
            ("a page left behind", MovedOn("moved on", TURN_PANELS)),
            ("a database error", OperationalError("locked")),
            ("the expedition gone", Expedition.DoesNotExist()),
        ):
            with self.subTest(name):
                self.next_turn()
                self.everyone_is_in()
                before, kinds = self.order(), self.kinds()
                with (
                    mock.patch.object(due, "_write_initiative", side_effect=failure),
                    self.assertLogs("expeditions.views", "ERROR") as logged,
                ):
                    answer = self.add_wolves()
                self.assertEqual(answer.status_code, 200)
                self.assertEqual(self.kinds(), [*kinds, KIND_BEASTS_ADDED])
                self.assertEqual(answer.json()["said"], heading_of(self.last_line()))
                self.assertEqual(self.order(), before)
                panel = answer.json()["panels"][PANEL_COMBAT]
                self.assertIn("data-roll-set-folded", panel)
                self.assertIn("data-roll-set-accept", panel)
                (record,) = logged.records
                assert record.exc_info is not None
                self.assertIs(record.exc_info[1], failure)

    def test_any_other_failure_is_not_passed_over(self):
        self.everyone_is_in()
        with (
            mock.patch.object(due, "_write_initiative", side_effect=KeyError("bug")),
            self.assertLogs("expeditions", "ERROR"),
        ):
            answer = self.add_wolves()
        self.assertEqual(answer.status_code, 500)

    def test_a_day_count_set_by_hand_or_a_terrain_takes_none(self):
        """Neither draws the combat panel, nor can leave the others owing: a
        wolf left waiting there is not taken out of sight."""
        self.everyone_is_in()
        self.stand()
        before = self.order()
        terrain = next(one for one in TERRAINS if one != self.shown_terrain())
        for body in (
            {DAYS_TERRAIN: terrain},
            {DAYS_COUNT: self.shown_days() + 1},
        ):
            with self.subTest(body):
                answer = self.post_days(body)
                self.assertEqual(answer.status_code, 200)
                self.assertNotIn(PANEL_COMBAT, answer.json()["panels"])
                self.assertEqual(answer.json()["said"], heading_of(self.last_line()))
                self.assertEqual(self.order(), before)

    def test_two_presses_take_them_once_and_an_ended_expedition_none(self):
        self.everyone_is_in()
        self.stand()
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertIsNone(self.take())
        services.reopen_expedition(self.expedition.pk, self.game_master)
        self.assertIsNotNone(self.take(4))
        self.assertIsNone(self.take())
        self.assertEqual(len(self.order()), 4)

    def test_a_total_can_be_set_by_hand_for_one_taken_so(self):
        self.everyone_is_in()
        self.add_wolves()
        (newcomer,) = set(self.moving()) - set(self.everyone())
        self.set_initiative_as_shown(newcomer, 40)
        self.assertEqual(self.moving()[0], newcomer)
