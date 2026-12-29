"""Dice thrown at the table and stated to the dashboard (tarmar-studio #427).

The site's roller is never asked while a stated blow is resolved: in every
test here it is set to fail if it is. What the stated dice come to is held
to what the engine makes of the same dice thrown by a roller.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from unittest import mock

from characters.models import Character
from characters.refusal_words import refusal_words
from common.rolling import Roller
from expeditions import combat, due, resolve, undo, workbench
from expeditions.combat import ATTACKER_ID, figure_ref, read_exchange
from expeditions.dice import DieOwed, Owed, StatedDice
from expeditions.models import KIND_ACTION, ExpeditionFigure, Pairing, Seat
from expeditions.resolve import (
    PAYLOAD_ENGINE,
    PAYLOAD_OPTION,
    ROLL_STATED,
    ROLLS,
)
from expeditions.seating import DEFENDING, OFF_BALANCE, WEAPON, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import (
    begin_next_turn,
    bench_as_shown,
    hold_total,
    pair,
    ready_on_the_workbench,
    set_facts,
    start_over,
    state_on_the_workbench,
)
from .test_resolve import Named, ResolveTestCase


class StatedTestCase(ResolveTestCase):
    """Kael set against the wolf, his dice thrown at the table."""

    def setUp(self):
        super().setUp()
        self.mine = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        never = mock.patch.object(
            Roller,
            "roll",
            side_effect=AssertionError("the site's roller was asked for a stated die"),
        )
        never.start()
        self.addCleanup(mock.patch.stopall)
        self.never = never

    @contextmanager
    def rolling_here(self) -> Iterator[None]:
        """The site's roller let through, for figures stood mid-test: their
        numbers are its dice, which no stated die is. Before the roller is
        barred (the figures ``setUp`` stands first) there is nothing to
        lift."""
        never = getattr(self, "never", None)
        if never is None:
            yield
            return
        never.stop()
        try:
            yield
        finally:
            never.start()

    def stand(self, *args, **kwargs) -> list[ExpeditionFigure]:
        """Monsters stood with the roller let through: the dice that vary
        their numbers are its own."""
        with self.rolling_here():
            return super().stand(*args, **kwargs)

    def a_person_rolled_here(self, calling: str):
        """A generated person, stood with the roller let through."""
        with self.rolling_here():
            return self.a_person(calling)

    def state(
        self,
        total: int,
        pairing: Pairing | None = None,
        actor=None,
        held=None,
        asked=None,
    ):
        """Type a total into the workbench for a pairing, as a page just
        drawn would send it: saying how many dice it shows as held and which
        roll its box asks for, unless the test names another
        (:func:`state_on_the_workbench`)."""
        return state_on_the_workbench(
            self.expedition.pk,
            actor or self.game_master,
            (pairing or self.mine).pk,
            total,
            held=held,
            asked=asked,
        )

    def mark(self) -> str:
        """The workbench's draft as a page just drawn shows it."""
        return workbench.reading(self.expedition, self.game_master).mark

    def asked(self, pairing: Pairing | None = None) -> str:
        """The roll the row's box asks for now, as the box would send it."""
        row = Pairing.objects.get(pk=(pairing or self.mine).pk)
        return read_exchange(row).asked_mark

    def held(self, pairing: Pairing | None = None) -> list[int]:
        return Pairing.objects.get(pk=(pairing or self.mine).pk).stated

    def a_hit(self, pairing: Pairing | None = None) -> int:
        """A face that hits what the row needs and is no natural 20."""
        row = read_exchange(self.fresh(pairing or self.mine))
        assert row.face is not None and row.face < 20
        return row.face

    def wolf_s_damage(self) -> tuple[int, int]:
        wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
        return wolf.fatigue_damage, wolf.body_damage

    def what_stands(self) -> tuple:
        """Everything a stated blow may write, to hold a refusal to."""
        return (
            self.kinds(),
            self.wolf_s_damage(),
            Character.objects.filter(pk=self.kael.pk).values()[0],
            list(Seat.objects.order_by("pk").values()),
        )

    def assert_drawn_before_refused(self, drawn: workbench.WorkbenchReading) -> None:
        """A die typed on a workbench drawn before the shot is refused as
        coming from a page the record has left, and nothing is written."""
        exchange = drawn.exchange
        assert exchange is not None
        stood = self.what_stands()
        with self.assertRaises(MovedOn) as refused:
            hold_total(
                self.expedition.pk,
                self.game_master,
                drawn.mark,
                15,
                len(exchange.stated),
                exchange.asked_mark,
            )
        self.assertEqual(str(refused.exception), words().refusals.workbench_moved_on)
        self.assertEqual(self.what_stands(), stood)

    def assert_nothing_to_choose(self, pairing: Pairing) -> None:
        """No option aimed at the pairing's target is one the workbench
        takes, so no die is taken for it, saying to choose an option."""
        read = ready_on_the_workbench(self.expedition.pk, self.game_master, pairing.pk)
        self.assertFalse(
            [option for option in read.options if option.aimed and not option.why_not]
        )
        self.assert_refused(words().workbench.choose_option_first, 15, pairing=pairing)

    def assert_refused(self, refusal: str, total: int, **asked) -> None:  # type: ignore[override]
        stood, held = self.what_stands(), self.held(asked.get("pairing"))
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.state(total, **asked)
        self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.what_stands(), stood)
        self.assertEqual(self.held(asked.get("pairing")), held)


class TheRollerOfStatedDiceTest(StatedTestCase):
    def roll(self, dice: StatedDice, specification: str, **asked):
        return dice.roll(specification, purpose="damage", **asked)

    def test_a_total_is_the_dice_alone_and_the_roll_adds_what_it_adds(self):
        record = self.roll(StatedDice([7]), "2d6+2", modifier=1, target_number=9)
        self.assertEqual(
            (record.faces, record.modifier, record.total, record.target_number),
            ((7,), 3, 10, 9),
        )
        self.assertEqual(record.specification, "2d6+2")

    def test_a_total_the_dice_cannot_show_is_refused_in_the_sheet_s_words(self):
        for specification, minimum, maximum in (("1d20", 1, 20), ("2d6+2", 2, 12)):
            dice = specification.split("+")[0]
            refusal = refusal_words().skill_checks.stated_total_range.format(
                dice=dice, minimum=minimum, maximum=maximum
            )
            for total in (minimum - 1, maximum + 1, -3, 400):
                with (
                    self.subTest(specification=specification, total=total),
                    self.assertRaises(ExpeditionRefusal) as refused,
                ):
                    self.roll(StatedDice([total]), specification)
                self.assertEqual(str(refused.exception), refusal)
            for total in (minimum, maximum):
                self.assertEqual(
                    self.roll(StatedDice([total]), specification).faces, (total,)
                )

    def test_asked_for_a_die_nobody_stated_it_says_which_and_rolls_nothing(self):
        dice = StatedDice([15])
        dice.roll("1d20", purpose="attack", modifier=2)
        self.assertEqual(dice.left_over, 0)
        with self.assertRaises(DieOwed) as asked:
            dice.roll(
                "2D6+2 ", purpose="damage", modifier=1, outcome="critical roll 2 of 2"
            )
        self.assertEqual(
            asked.exception.owed,
            Owed(
                specification="2d6+2",
                purpose="damage",
                dice="2d6",
                minimum=2,
                maximum=12,
                modifier=3,
                note="critical roll 2 of 2",
            ),
        )
        self.assertEqual(len(dice.records), 1)
        self.assertEqual(StatedDice([3, 4]).left_over, 2)


class TheLinesOfAStatedRollTest(StatedTestCase):
    """The engine prints a stated roll as if it had been thrown here; the
    log says it was stated."""

    def told(self, message: str, total: int = 9) -> list[dict]:
        return [
            {"event_type": "action", "payload": {}, "message": "Kael attacks"},
            {
                "event_type": "roll",
                "payload": {
                    "purpose": "damage",
                    "specification": "2d6+2",
                    "total": total,
                },
                "message": message,
            },
        ]

    def dice(self) -> StatedDice:
        dice = StatedDice([7])
        dice.roll("2d6+2", purpose="damage")
        return dice

    def test_the_faces_are_replaced_by_the_words_for_a_stated_total(self):
        stated = words().log.stated_faces.format(total=7, again="")
        self.assertEqual(
            resolve.engine_lines(
                self.told("Kael damage 2d6+2: [7] +2 = 9"), self.dice()
            ),
            ["Kael attacks", f"Kael damage 2d6+2: {stated} +2 = 9"],
        )

    def test_a_line_the_engine_writes_some_other_way_is_marked_all_the_same(self):
        stated = words().log.stated_faces.format(total=7, again="")
        self.assertEqual(
            resolve.engine_lines(self.told("Kael's damage came to 9"), self.dice()),
            [
                "Kael attacks",
                words().log.roll_marked.format(
                    line="Kael's damage came to 9", roll=stated
                ),
            ],
        )

    def test_a_roll_that_is_not_one_of_the_stated_ones_is_left_as_written(self):
        self.assertEqual(
            resolve.engine_lines(
                self.told("Kael damage 2d6+2: [7] +2 = 12", 12), self.dice()
            ),
            ["Kael attacks", "Kael damage 2d6+2: [7] +2 = 12"],
        )


class ABlowStatedTest(StatedTestCase):
    def test_a_miss_is_resolved_by_its_one_die_and_logged_as_stated(self):
        event = self.state(self.a_hit() - 1)
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertEqual(event.payload[PAYLOAD_OPTION], "ATTACK")
        self.assertEqual([roll[ROLL_STATED] for roll in event.payload[ROLLS]], [True])
        said = words().log
        self.assertTrue(event.message.endswith(said.action_stated))
        # The roll's line says the die was stated, not that it was rolled.
        stated = said.stated_faces.format(total=self.a_hit() - 1, again="")
        self.assertEqual(sum(stated in line for line in event.lines), 1)
        self.assertFalse([line for line in event.lines if "[" in line])
        self.assertEqual(self.held(), [])
        self.assertEqual(self.wolf_s_damage(), (0, 0))

    def test_a_hit_asks_for_the_damage_and_writes_nothing_until_it_is_stated(self):
        face = self.a_hit()
        stood = self.what_stands()

        owed = self.state(face)

        assert isinstance(owed, Owed)
        self.assertEqual(owed.purpose, "damage")
        self.assertEqual((owed.minimum, owed.maximum), (2, 12))
        self.assertEqual(owed.dice, "2d6")
        self.assertEqual(self.what_stands(), stood)
        self.assertEqual(self.held(), [face])

        # Thrown by a roller, the same dice: a 4 on each of the two.
        _attacker, target, engine_events = self.engine_alone([(face,), (4,)], self.mine)
        event = self.state(8)

        assert not isinstance(event, Owed)
        wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
        self.assertEqual(
            (wolf.current_fatigue, wolf.current_body), (target.fatigue, target.body)
        )
        self.assertGreater(sum(self.wolf_s_damage()), 0)
        self.assertEqual(self.held(), [])
        # Every line of the engine's but the two rolls' is word for word.
        rolled = [told["message"] for told in engine_events]
        self.assertEqual(len(event.lines), len(rolled))
        self.assertEqual(
            [ours for ours, theirs in zip(event.lines, rolled) if ours != theirs],
            [
                line
                for line in event.lines
                if words().log.stated_faces.format(total=face, again="") in line
            ]
            + [
                line
                for line in event.lines
                if words().log.stated_faces.format(total=8, again="") in line
            ],
        )
        self.assertEqual(
            [(roll["purpose"], roll["total"]) for roll in event.payload[ROLLS]],
            [
                (told["payload"]["purpose"], told["payload"]["total"])
                for told in engine_events
                if told["event_type"] == "roll"
            ],
        )

    def test_stated_and_rolled_with_the_same_faces_the_engine_says_the_same(self):
        """A monster's dice may be stated too: the Game Master's own in
        place of the server's. One die of damage, so a total is a face."""
        dice = [(self.a_hit(self.wolf_at_kael),), (4,)]
        _attacker, target, engine_events = self.engine_alone(dice)
        before = self.kael_s_pools()

        self.assertIsInstance(self.state(dice[0][0], self.wolf_at_kael), Owed)
        event = self.state(4, self.wolf_at_kael)

        assert not isinstance(event, Owed)
        self.assertEqual(
            event.payload[PAYLOAD_ENGINE],
            [
                {key: told[key] for key in resolve.ENGINE_EVENT_KEPT}
                for told in engine_events
            ],
        )
        self.assertEqual(self.kael_s_pools(), (target.fatigue, target.body))
        self.assertLess(sum(self.kael_s_pools()), sum(before))
        self.assertEqual(
            [roll[ROLL_STATED] for roll in event.payload[ROLLS]], [True, True]
        )

    def test_a_natural_20_asks_for_the_confirm_and_then_each_damage_roll(self):
        for confirm, label in ((2, "a critical"), (19, "a severe critical")):
            ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
                fatigue_damage=0, body_damage=0
            )
            # Thrown by a roller: two 3s for each damage roll, a total of 6.
            _attacker, target, _events = self.engine_alone(
                [(20,), (confirm,), *[(3,)] * 6], self.mine
            )
            asked = []
            outcome = self.state(20)
            for total in (confirm, 6, 6, 6):
                if not isinstance(outcome, Owed):
                    break
                asked.append(outcome)
                self.assertEqual(self.wolf_s_damage(), (0, 0))
                outcome = self.state(total)
            with self.subTest(label):
                assert not isinstance(outcome, Owed)
                self.assertEqual(asked[0].purpose, "confirm")
                self.assertEqual((asked[0].dice, asked[0].maximum), ("1d20", 20))
                # Two damage rolls for a critical, three for a severe one,
                # and the rules' own word on each after the first.
                self.assertEqual(
                    [owed.purpose for owed in asked[1:]],
                    ["damage"] * (2 if confirm == 2 else 3),
                )
                self.assertTrue(all(owed.note for owed in asked[1:]))
                wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
                self.assertEqual(
                    (wolf.current_fatigue, wolf.current_body),
                    (target.fatigue, target.body),
                )
            self.assertEqual(self.held(), [])
            # Taken back, so Kael's one action this turn is his again.
            undo.undo(self.expedition.pk, self.game_master, outcome.sequence)

    def test_a_natural_1_asks_for_the_fumble_s_die(self):
        owed = self.state(1)
        assert isinstance(owed, Owed)
        self.assertEqual(
            (owed.purpose, owed.dice, owed.minimum, owed.maximum),
            ("fumble", "1d6", 1, 6),
        )
        self.assertEqual(Seat.objects.get(member=self.kael).table_state, {})
        event = self.state(1)
        assert not isinstance(event, Owed)
        self.assertEqual(
            Seat.objects.get(member=self.kael).table_state, {OFF_BALANCE: True}
        )

    def test_no_flag_is_spent_until_the_last_die(self):
        """Off-balance from a fumble is owed by the next action and spent by
        it; a blow half entered has spent nothing."""
        Seat.objects.filter(member=self.kael).update(table_state={OFF_BALANCE: True})
        self.assertIsInstance(self.state(19), Owed)
        self.assertEqual(
            Seat.objects.get(member=self.kael).table_state, {OFF_BALANCE: True}
        )
        self.assertNotIsInstance(self.state(7), Owed)
        self.assertEqual(Seat.objects.get(member=self.kael).table_state, {})

    def test_the_row_asks_for_the_next_die_with_what_the_roll_adds(self):
        row = read_exchange(self.mine)
        assert row.owed is not None
        self.assertEqual(
            (row.owed.purpose, row.owed.dice, row.owed.minimum, row.owed.maximum),
            ("attack", "1d20", 1, 20),
        )
        # What is added to the d20 is the row's whole bonus.
        self.assertEqual(row.owed.modifier, row.bonus)
        self.assertEqual((row.stated, row.stated_note), ((), ""))
        face = self.a_hit()
        self.state(face)
        row = read_exchange(self.fresh(self.mine))
        assert row.owed is not None
        self.assertEqual(row.owed.purpose, "damage")
        self.assertEqual(row.stated, (face,))
        # Reading asks for nothing twice: the dice held are still held.
        self.assertEqual(self.held(), [face])


class RefusedAndHeldTest(StatedTestCase):
    def test_what_is_no_whole_number_is_refused(self):
        refusal = words().refusals.stated_not_a_number
        ready_on_the_workbench(self.expedition.pk, self.game_master, self.mine.pk)
        page, _showing = bench_as_shown(
            self.expedition, self.game_master, Named((self.a_hit(),))
        )
        stood = self.what_stands()
        for total in (None, "", "17", 17.0, 1.5, True, False, [17], {"total": 17}):
            with (
                self.subTest(total=total),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                due.accept(self.expedition.pk, self.game_master, page, total)
            self.assertEqual(str(refused.exception), refusal)
            self.assertEqual(self.what_stands(), stood)
            self.assertEqual(self.held(), [])

    def test_a_total_the_asked_dice_cannot_show_is_refused_and_not_held(self):
        said = refusal_words().skill_checks.stated_total_range
        for total in (0, 21, -1):
            with self.subTest(d20=total):
                self.assert_refused(
                    said.format(dice="1d20", minimum=1, maximum=20), total
                )
        face = self.a_hit()
        self.state(face)
        for total in (1, 13):
            with self.subTest(damage=total):
                self.assert_refused(
                    said.format(dice="2d6", minimum=2, maximum=12), total
                )
        self.assertEqual(self.held(), [face])

    def test_dice_held_that_no_longer_fit_are_said_so_and_resolve_nothing(self):
        """An exact hit is held; then the wolf defends, and the same die is
        a miss. The blow would end before the dice held ran out."""
        face = self.a_hit()
        self.state(face)
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        said = words().combat_panel
        stale = said.stated_stale.format(reason=said.stated_stale_changed)
        row = read_exchange(self.fresh(self.mine))
        self.assertIsNone(row.owed)
        self.assertEqual(row.stated_note, stale)
        self.assertEqual(row.stated, (face,))
        self.assert_refused(stale, 7)
        # Started over, the row asks for the attack again.
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        fresh = read_exchange(self.fresh(self.mine))
        assert fresh.owed is not None
        self.assertEqual((fresh.owed.purpose, fresh.stated_note), ("attack", ""))

    def test_dice_held_from_before_the_table_was_kept_are_read_by_replaying(self):
        """Dice held with no table kept beside them (stated before it was)
        are checked as they always were: by playing them again."""
        Pairing.objects.filter(pk=self.mine.pk).update(
            stated=[self.a_hit()], stated_against=""
        )
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        stale = combat.stale_words()
        self.assertEqual(read_exchange(self.fresh(self.mine)).stated_note, stale)

    def test_a_blow_ending_before_the_dice_held_run_out_writes_nothing(self):
        """Should the reading ever pass dice the blow then does not take,
        the blow is refused and what it wrote rolled back."""
        self.state(self.a_hit())
        before = read_exchange(self.fresh(self.mine))
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        reading = workbench.read_exchange

        def unaware(pairing: Pairing, **asked: str) -> combat.Exchange:
            return replace(reading(pairing, **asked), stated_note="", owed=before.owed)

        with mock.patch.object(workbench, "read_exchange", side_effect=unaware):
            self.assert_refused(combat.stale_words(), 7, asked=before.asked_mark)

    def test_a_die_held_that_its_dice_can_no_longer_show_is_said_so(self):
        self.state(self.a_hit())
        Pairing.objects.filter(pk=self.mine.pk).update(stated=[self.a_hit(), 40])
        row = read_exchange(self.fresh(self.mine))
        self.assertIsNone(row.owed)
        self.assertEqual(
            row.stated_note,
            words().combat_panel.stated_stale.format(
                reason=refusal_words().skill_checks.stated_total_range.format(
                    dice="2d6", minimum=2, maximum=12
                )
            ),
        )

    def test_what_cannot_be_resolved_from_here_cannot_be_stated_either(self):
        set_facts(
            self.mine.pk,
            arc="front",
            range_hexes="4",
            modifier=0,
        )
        # A charge from a range is priced and asks for no dice, and has
        # nothing to say of dice it never took: the workbench offers it as
        # played at the table.
        charging = read_exchange(self.fresh(self.mine))
        self.assertTrue(charging.line)
        self.assertEqual((charging.owed, charging.stated_note), (None, ""))
        self.assert_refused(words().workbench.played_at_the_table, 15)
        set_facts(
            self.mine.pk,
            arc="front",
            range_hexes="",
            modifier=0,
        )
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            body_damage=self.wolf.body_maximum
        )
        self.assertIsNone(read_exchange(self.fresh(self.mine)).owed)
        # The workbench says why first: nothing is aimed at the fallen.
        self.assert_refused(
            words().combat_panel.target_is_down.format(name=self.wolf.display_name),
            15,
        )

    def test_a_player_states_nothing_and_another_s_pairing_is_not_started_over(self):
        from django.core.exceptions import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.state(15, actor=self.player)
        self.assertEqual(self.held(), [])
        with self.assertRaises(Pairing.DoesNotExist):
            start_over(self.expedition.pk, self.game_master, self.mine.pk + 999)


class TheRollThePageAskedForTest(StatedTestCase):
    """A total answers the roll the page asked for, and no other."""

    def test_a_page_drawn_before_a_die_was_stated_states_nothing(self):
        """A second tab still asks for the attack's d20. The d20 has been
        stated since: a 3 typed there must not be taken as the damage."""
        face = self.a_hit()
        self.state(face)
        self.assertEqual(self.held(), [face])
        self.assert_refused(words().refusals.stated_out_of_step, 3, held=0)
        # The page as it now is asks for the damage, and is answered.
        self.assertNotIsInstance(self.state(3, held=1), Owed)
        self.assertEqual(self.held(), [])

    def test_a_page_drawn_before_the_dice_were_started_over_states_nothing(self):
        face = self.a_hit()
        self.state(face)
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        # It asked for the damage; the row asks for the attack again.
        self.assert_refused(words().refusals.stated_out_of_step, 7, held=1)
        self.assertEqual(self.held(), [])

    def test_as_many_held_and_another_roll_asked_for_states_nothing(self):
        """The count alone does not name the roll. A page that asked for
        the damage after one d20; the dice started over and a natural 20
        stated in another tab; the row holds one die again and asks for the
        confirm. A 7 typed for the damage must not be taken as that d20."""
        self.state(self.a_hit())
        stale = self.asked()
        self.assertEqual(len(self.held()), 1)
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        self.state(20)
        self.assertEqual(self.held(), [20])
        self.assertNotEqual(self.asked(), stale)
        refusals = words().refusals
        self.assert_refused(refusals.stated_out_of_step, 7, held=1, asked=stale)
        for not_a_roll in ("", 7, True, ["1d20", "confirm"]):
            with self.subTest(asked=not_a_roll):
                self.assert_refused(
                    refusals.stated_out_of_step, 7, held=1, asked=not_a_roll
                )
        # Not said at all: refused in words that say so.
        with self.assertRaises(ExpeditionRefusal) as refused:
            hold_total(self.expedition.pk, self.game_master, self.mark(), 7, 1, None)
        self.assertEqual(str(refused.exception), refusals.nothing_seen)
        self.assertEqual(self.held(), [20])
        # The page as it now is is answered.
        self.state(7)
        self.assertEqual(self.held(), [20, 7])

    def test_the_mark_of_a_roll_is_its_dice_and_what_they_are_for(self):
        row = read_exchange(self.fresh(self.mine))
        assert row.owed is not None
        self.assertEqual(
            row.asked_mark, f"{row.owed.dice}{combat.MARK_JOINER}{row.owed.purpose}"
        )
        self.assertEqual(row.asked_mark, combat.asked_mark(row.owed))

    def test_start_over_lets_go_of_the_dice_the_page_showed_and_no_others(self):
        face = self.a_hit()
        self.state(face)
        shown = combat.stated_mark(self.held())
        self.assertEqual(shown, str(face))
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        self.state(20)
        self.state(7)
        self.assertEqual(combat.stated_mark(self.held()), f"20{combat.MARK_JOINER}7")
        refusals = words().refusals
        for seen, refusal in (
            (shown, refusals.start_over_moved_on),
            ("", refusals.start_over_moved_on),
            ("20", refusals.start_over_moved_on),
            ([20, 7], refusals.start_over_moved_on),
            (True, refusals.start_over_moved_on),
            (None, refusals.nothing_seen),
        ):
            with (
                self.subTest(seen=seen),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                combat.start_over(
                    self.expedition.pk, self.game_master, self.mine.pk, seen
                )
            self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.held(), [20, 7])
        self.assertTrue(
            combat.start_over(
                self.expedition.pk,
                self.game_master,
                self.mine.pk,
                combat.stated_mark(self.held()),
            )
        )
        self.assertEqual(self.held(), [])
        # With none held there is nothing to let go of, whatever was shown.
        for seen in (shown, "", None):
            self.assertFalse(
                combat.start_over(
                    self.expedition.pk, self.game_master, self.mine.pk, seen
                )
            )

    def test_how_many_are_held_is_a_number_and_is_never_guessed(self):
        refusal = words().refusals.stated_out_of_step
        for held in ("", "0", False, True, 0.5, 0.0, [0], {}, -1, 1):
            with self.subTest(held=held):
                self.assert_refused(refusal, 15, held=held)
        # Not said at all: refused in words that say so.
        with self.assertRaises(ExpeditionRefusal) as refused:
            hold_total(self.expedition.pk, self.game_master, self.mark(), 15, None, "")
        self.assertEqual(str(refused.exception), words().refusals.nothing_seen)
        self.assertEqual(self.held(), [])


class DiceHeldOnARowWithNoNumberTest(StatedTestCase):
    """Whatever else a row cannot say, dice held for it are shown, with the
    way to let them go."""

    def test_every_row_that_prices_nothing_still_shows_the_dice_held(self):
        said = words().combat_panel
        face = self.a_hit()
        guard = self.a_person_rolled_here("guard")
        theirs = pair(self.expedition.pk, self.kael_ref, figure_ref(guard.pk))
        their_face = self.a_hit(theirs)

        def kael(**record):
            Character.objects.filter(pk=self.kael.pk).update(**record)

        def the_wolf(**record):
            ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(**record)

        def the_guard(**record):
            Character.objects.filter(pk=guard.character_id).update(**record)

        whole = {"fatigue_damage": 0, "body_damage": 0, "is_alive": True}
        # Each of the six ways a row comes to price nothing, with what
        # makes it so and what puts it right again.
        cases = (
            (
                "the attacker cannot be seated",
                self.mine,
                face,
                lambda: kael(is_deleted=True),
                lambda: kael(is_deleted=False),
            ),
            (
                "the target cannot be seated",
                theirs,
                their_face,
                lambda: the_guard(is_deleted=True),
                lambda: the_guard(is_deleted=False),
            ),
            (
                "the attacker is dead",
                self.mine,
                face,
                lambda: kael(is_alive=False),
                lambda: kael(**whole),
            ),
            (
                "the attacker is down",
                self.mine,
                face,
                lambda: kael(fatigue_damage=self.fatigue),
                lambda: kael(**whole),
            ),
            (
                "the target is dead",
                theirs,
                their_face,
                lambda: the_guard(is_alive=False),
                lambda: the_guard(is_alive=True),
            ),
            (
                "the target is down",
                self.mine,
                face,
                lambda: the_wolf(body_damage=self.wolf.body_maximum),
                lambda: the_wolf(body_damage=0),
            ),
        )
        for label, pairing, held, undone_by, put_right in cases:
            Pairing.objects.filter(pk=pairing.pk).update(stated=[held])
            undone_by()
            with self.subTest(label):
                row = read_exchange(self.fresh(pairing))
                self.assertEqual((row.line, row.owed), ("", None))
                self.assertTrue(row.why_not)
                self.assertEqual(row.stated, (held,))
            put_right()
            Pairing.objects.filter(pk=pairing.pk).update(stated=[])
        self.assertTrue(said.start_over_button)


class AMemberSOwnOptionsTest(StatedTestCase):
    def own_action(self, ref: str, letter: str):
        """Choose a fighter's own action on the workbench, Nobody the
        target, and press Resolve as a page just drawn would."""
        read = workbench.reading(self.expedition, self.game_master)
        for given in (
            {workbench.ACTOR: ref},
            {workbench.TARGET: workbench.NOBODY},
            {workbench.LETTER: letter},
        ):
            read = workbench.choose(
                self.expedition.pk, self.game_master, read.mark, given
            )
        self.assertEqual(read.resolve_why_not, "")
        return workbench.resolve_chosen(
            self.expedition.pk, self.game_master, read.mark, 0, ""
        )

    def test_a_weapon_their_fumble_dropped_is_picked_up_with_nobody_the_target(self):
        """A member's own option that rolls nothing is taken on the
        workbench with Nobody the target, with no roller at hand at all:
        the weapon at their feet is found on their own table."""
        self.assertIsInstance(self.state(1), Owed)
        self.assertNotIsInstance(self.state(4), Owed)
        seat = Seat.objects.get(member=self.kael)
        self.assertEqual(seat.table_state[WEAPON]["item_id"], "")
        self.assertEqual(len(seat.ground_weapons), 1)
        # His action for the turn was the blow: the pick-up is the next
        # turn's, whose initiative the site rolls.
        self.never.stop()
        begin_next_turn(self.expedition.pk, self.game_master, 0)
        self.never.start()
        event = self.own_action(self.kael_ref, "q")

        self.assertEqual(event.payload[ROLLS], [])
        self.assertFalse(event.message.endswith(words().log.action_stated))
        seat.refresh_from_db()
        # In hand again, and nothing on the ground. (What the seat still
        # holds is the engine's own note of the skill the weapon was
        # dropped at, which for Kael is none.)
        self.assertNotIn(WEAPON, seat.table_state)
        self.assertEqual(seat.ground_weapons, [])
        self.assertEqual(
            seated(seat, ATTACKER_ID).weapon,
            seated(seat, ATTACKER_ID, with_table_state=False).weapon,
        )

    def test_a_stated_blow_is_undone_as_any_blow_is(self):
        self.state(self.a_hit())
        event = self.state(8)
        assert not isinstance(event, Owed)
        self.assertGreater(sum(self.wolf_s_damage()), 0)
        line = undo.undo(self.expedition.pk, self.game_master, event.sequence)
        self.assertEqual(line.payload[undo.PAYLOAD_UNDONE], event.sequence)
        self.assertEqual(self.wolf_s_damage(), (0, 0))
        # Nothing of the dice is brought back: the row asks for the attack.
        self.assertEqual(self.held(), [])

    def test_a_member_struck_by_stated_dice_is_hurt_on_their_own_record(self):
        mira = pair(
            self.expedition.pk,
            self.kael_ref,
            combat.member_ref(self.mira.pk),
        )
        face = self.a_hit(mira)
        self.state(face, mira)
        self.state(8, mira)
        hurt = Character.objects.get(pk=self.mira.pk)
        self.assertGreater(hurt.fatigue_damage + hurt.body_damage, 0)
        self.assertIsNotNone(Seat.objects.get(member=self.mira).started_pools)
        self.assertEqual(figure_ref(self.wolf.pk), self.wolf_ref)
