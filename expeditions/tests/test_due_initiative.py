"""The rolls a turn's initiative asks for, shown before they are accepted
(tarmar-studio #561).

Kael, Mira and the wolf each owe one. These tests hold the set to being one
set for every Game Master, thrown once; Accept and Accept all to what their
page showed; the order to the engine's; and Undo to one line at a time.
"""

from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied

from characters.models import Character
from common.signed_numbers import signed
from expeditions import combat, due, initiative, services, undo
from expeditions.models import (
    KIND_INITIATIVE_ROLLED,
    KIND_TURN,
    Expedition,
    ExpeditionEvent,
    Pairing,
    RollDue,
)
from expeditions.panels import ARRANGED_PANELS, TURN_PANELS
from expeditions.resolve import ROLL_AGAIN, ROLL_STATED
from expeditions.seating import DEFENDING, figure_ref, seat_ref, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import bench_as_shown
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
        drawn = due.bench_drawn(self.fresh(), self.game_master).initiative
        if drawn is None:
            return {}
        fighters = [
            die.fighter
            for die in due._initiative_due(self.fresh())  # noqa: SLF001
        ]
        return {
            fighter: due.RollShown(
                key=roll.key,
                total=roll.value,
                shown=roll.mark,
                asked=roll.sends[due.ASKED],
            )
            for fighter, roll in zip(fighters, drawn.rolls, strict=True)
        }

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
        self.assertEqual(
            [one.ref for one in reading.joined], [self.kael_ref, self.wolf_ref]
        )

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
        # And as the site's own press orders the same dice.
        self.next_turn()
        self.roll_initiative_as_shown(Named((4,), (4,), (1,)))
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
            words().refusals.initiative_roll_refused.format(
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


class TheOtherPathsTest(InitiativeDueTestCase):
    """What writes initiative besides Accept: the site's roll for everyone
    in one press, and a total set by hand."""

    def test_the_site_s_own_press_drops_what_was_shown(self):
        self.throw(2, 5, 3)
        stale = self.shown()[self.kael_ref]
        self.roll_initiative_as_shown(Named((1,), (1,), (1,)))
        self.assertFalse(RollDue.objects.exists())
        self.assertEqual(set(self.faces().values()), {1})
        with self.assertRaises(MovedOn):
            self.accept(stale)

    def test_undone_at_once_the_dropped_rolls_are_not_shown_again(self):
        first = self.throw(2, 5, 3)
        self.roll_initiative_as_shown(Named((1,), (1,), (1,)))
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
        return undo.undo(self.expedition.pk, self.game_master, self.shown_undo())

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

    def test_next_turn_stands_and_undo_reaches_what_was_done_before_it(self):
        """A turn begun is not one of the kinds Undo takes back. With none of
        its rolls accepted, the line offered is the last before the turn, and
        the turn before's initiative is passed over."""
        self.throw(2, 5, 3)
        self.accept_all(*self.shown().values())
        self.kael_strikes_and_misses()
        offered = self.shown_undo()
        self.next_turn()
        self.assertEqual(self.shown_undo(), offered)
        self.undo()
        self.assertEqual(self.fresh().turn, 2)
        self.assertIsNone(self.shown_undo_kind(KIND_INITIATIVE_ROLLED))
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
