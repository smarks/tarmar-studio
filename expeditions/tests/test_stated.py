"""Dice thrown at the table and typed in the Action Resolution panel
(tarmar-studio #427, #594).

The site's roller is never asked while such a blow is resolved: in every
test here it is set to fail if it is. What the stated dice come to is held
to what the engine makes of the same dice thrown by a roller.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from unittest import mock

from characters.models import Character
from characters.refusal_words import refusal_words
from common.rolling import Roller
from expeditions import action_due, combat, resolve, undo, workbench
from expeditions.combat import ATTACKER_ID, figure_ref, read_exchange
from expeditions.dice import DieOwed, HeldDice, HeldDie, Owed
from expeditions.models import (
    KIND_ACTION,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.resolve import (
    PAYLOAD_ENGINE,
    PAYLOAD_OPTION,
    ROLL_STATED,
    ROLLS,
)
from expeditions.seating import OFF_BALANCE, WEAPON, seated
from expeditions.services import ExpeditionRefusal, MovedOn
from expeditions.wording import words

from .helpers import (
    accept_on_the_workbench,
    action_shown,
    begin_next_turn,
    pair,
    ready_on_the_workbench,
    set_facts,
    typed_on_the_workbench,
)
from .test_resolve import ResolveTestCase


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

    def state(self, *totals: int, pairing: Pairing | None = None) -> ExpeditionEvent:
        """Take a pairing's paired attack with these totals typed in, in the
        order the action asks for its rolls."""
        return accept_on_the_workbench(
            self.expedition.pk, self.game_master, (pairing or self.mine).pk, *totals
        )

    def typed(
        self, *totals: int, pairing: Pairing | None = None
    ) -> action_due.ActionReading:
        """The action with these totals typed in, and nothing accepted."""
        return typed_on_the_workbench(
            self.expedition.pk, self.game_master, (pairing or self.mine).pk, *totals
        )

    def shown(self, *totals: int, pairing: Pairing | None = None) -> action_due.Shown:
        """What the page shows once they are typed in."""
        thrown = self.typed(*totals, pairing=pairing)
        read = workbench.reading(self.expedition, self.game_master)
        return action_shown(read, thrown)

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

    def assert_drawn_before_refused(self, drawn: action_due.Shown) -> None:
        """An action accepted from a page drawn before the shot is refused as
        coming from a page the record has left, and nothing is written."""
        stood = self.what_stands()
        with self.assertRaises(MovedOn) as refused:
            action_due.accept(self.expedition.pk, self.game_master, drawn, {})
        self.assertEqual(str(refused.exception), words().refusals.workbench_moved_on)
        self.assertEqual(self.what_stands(), stood)

    def assert_nothing_to_choose(self, pairing: Pairing) -> None:
        """No option aimed at the pairing's target is one the workbench
        takes, so nothing is accepted for it, saying to choose an option."""
        read = ready_on_the_workbench(self.expedition.pk, self.game_master, pairing.pk)
        self.assertFalse(
            [option for option in read.options if option.aimed and not option.why_not]
        )
        self.assert_not_taken(words().workbench.choose_option_first, pairing)

    def assert_played_at_the_table(self, pairing: Pairing) -> None:
        """The pairing's attack is one the workbench does not take."""
        with self.assertRaises(ExpeditionRefusal) as refused:
            ready_on_the_workbench(self.expedition.pk, self.game_master, pairing.pk)
        self.assertEqual(str(refused.exception), words().workbench.played_at_the_table)

    def assert_not_taken(self, refusal: str, pairing: Pairing | None = None) -> None:
        """With the pairing's attack chosen there is nothing to throw for, and
        a press on Accept all the same is refused in these words."""
        read = ready_on_the_workbench(
            self.expedition.pk, self.game_master, (pairing or self.mine).pk
        )
        stood = self.what_stands()
        self.assertIsNone(action_due.throw(self.expedition.pk, self.game_master))
        with self.assertRaises(ExpeditionRefusal) as refused:
            action_due.accept(
                self.expedition.pk,
                self.game_master,
                action_due.Shown(read.mark, "", 0, ""),
                {},
            )
        self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.what_stands(), stood)


class TheRollerOfStatedDiceTest(StatedTestCase):
    def roll(self, specification: str, total: int, **asked):
        """A total typed for the dice, as the engine is answered with it."""
        return HeldDice([HeldDie(total)]).roll(specification, purpose="damage", **asked)

    def test_a_total_is_the_dice_alone_and_the_roll_adds_what_it_adds(self):
        record = self.roll("2d6+2", 7, modifier=1, target_number=9)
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
                    self.roll(specification, total)
                self.assertEqual(str(refused.exception), refusal)
            for total in (minimum, maximum):
                self.assertEqual(self.roll(specification, total).faces, (total,))

    def test_asked_for_a_die_nobody_stated_it_says_which_and_rolls_nothing(self):
        dice = HeldDice([HeldDie(15)])
        dice.roll("1d20", purpose="attack", modifier=2)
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

    def dice(self) -> HeldDice:
        dice = HeldDice([HeldDie(7)])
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
        self.assertEqual(self.wolf_s_damage(), (0, 0))

    def test_a_hit_asks_for_the_damage_and_writes_nothing_until_it_is_accepted(self):
        face = self.a_hit()
        stood = self.what_stands()

        _attack, damage = self.typed(face).rows

        self.assertEqual(damage.purpose, "damage")
        self.assertEqual((damage.minimum, damage.maximum), (2, 12))
        self.assertEqual(damage.dice, "2d6")
        self.typed(face, 8)
        self.assertEqual(self.what_stands(), stood)

        # Thrown by a roller, the same dice: a 4 on each of the two.
        _attacker, target, engine_events = self.engine_alone([(face,), (4,)], self.mine)
        event = self.state(face, 8)

        wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
        self.assertEqual(
            (wolf.current_fatigue, wolf.current_body), (target.fatigue, target.body)
        )
        self.assertGreater(sum(self.wolf_s_damage()), 0)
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

        event = self.state(dice[0][0], 4, pairing=self.wolf_at_kael)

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
            rows = self.typed(20, confirm, 6, 6, *([6] if confirm != 2 else [])).rows
            self.assertEqual(self.wolf_s_damage(), (0, 0))
            outcome = self.state()
            with self.subTest(label):
                self.assertEqual(rows[1].purpose, "confirm")
                self.assertEqual((rows[1].dice, rows[1].maximum), ("1d20", 20))
                # Two damage rolls for a critical, three for a severe one,
                # and the rules' own word on each.
                self.assertEqual(
                    [row.purpose for row in rows[2:]],
                    ["damage"] * (2 if confirm == 2 else 3),
                )
                self.assertTrue(all(row.note for row in rows[2:]))
                self.assertTrue(
                    all(roll[ROLL_STATED] for roll in outcome.payload[ROLLS])
                )
                wolf = ExpeditionFigure.objects.get(pk=self.wolf.pk)
                self.assertEqual(
                    (wolf.current_fatigue, wolf.current_body),
                    (target.fatigue, target.body),
                )
            # Taken back, so Kael's one action this turn is his again.
            undo.undo(self.expedition.pk, self.game_master, outcome.sequence)

    def test_a_natural_1_asks_for_the_fumble_s_die(self):
        fumble = self.typed(1).rows[1]
        self.assertEqual(
            (fumble.purpose, fumble.dice, fumble.minimum, fumble.maximum),
            ("fumble", "1d6", 1, 6),
        )
        self.assertEqual(Seat.objects.get(member=self.kael).table_state, {})
        self.state(1, 1)
        self.assertEqual(
            Seat.objects.get(member=self.kael).table_state, {OFF_BALANCE: True}
        )

    def test_no_flag_is_spent_until_the_action_is_accepted(self):
        """Off-balance from a fumble is owed by the next action and spent by
        it; a blow whose dice are only shown has spent nothing."""
        Seat.objects.filter(member=self.kael).update(table_state={OFF_BALANCE: True})
        self.typed(19, 7)
        self.assertEqual(
            Seat.objects.get(member=self.kael).table_state, {OFF_BALANCE: True}
        )
        self.state()
        self.assertEqual(Seat.objects.get(member=self.kael).table_state, {})

    def test_a_roll_adds_what_the_attack_s_number_does(self):
        """What is added to the d20 is the whole bonus the workbench shows."""
        attack = self.typed().rows[0]
        self.assertEqual(
            (attack.purpose, attack.dice, attack.minimum, attack.maximum),
            ("attack", "1d20", 1, 20),
        )
        self.assertEqual(attack.modifier, read_exchange(self.mine).bonus)


class WhatIsNotTakenTest(StatedTestCase):
    def test_what_cannot_be_resolved_from_here_cannot_be_stated_either(self):
        set_facts(
            self.mine.pk,
            arc="front",
            range_hexes="4",
            modifier=0,
        )
        # A charge from a range is priced and asks for no dice: the workbench
        # offers it as played at the table.
        charging = read_exchange(self.fresh(self.mine))
        self.assertTrue(charging.line)
        self.assert_played_at_the_table(self.mine)
        set_facts(
            self.mine.pk,
            arc="front",
            range_hexes="",
            modifier=0,
        )
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            body_damage=self.wolf.body_maximum
        )
        # Nothing is aimed at the fallen.
        with self.assertRaises(ExpeditionRefusal) as refused:
            ready_on_the_workbench(self.expedition.pk, self.game_master, self.mine.pk)
        self.assertEqual(
            str(refused.exception),
            words().combat_panel.target_is_down.format(name=self.wolf.display_name),
        )


class AMemberSOwnOptionsTest(StatedTestCase):
    def own_action(self, ref: str, letter: str) -> ExpeditionEvent:
        """Choose a fighter's own action on the workbench, Nobody the
        target, and accept it as a page just drawn would."""
        read = workbench.reading(self.expedition, self.game_master)
        for given in (
            {workbench.ACTOR: ref},
            {workbench.TARGET: workbench.NOBODY},
            {workbench.LETTER: letter},
        ):
            read = workbench.choose(
                self.expedition.pk, self.game_master, read.mark, given
            )
        thrown = action_due.throw(self.expedition.pk, self.game_master)
        assert thrown is not None
        return action_due.accept(
            self.expedition.pk, self.game_master, action_shown(read, thrown), {}
        )

    def test_a_weapon_their_fumble_dropped_is_picked_up_with_nobody_the_target(self):
        """A member's own option that rolls nothing is taken on the
        workbench with Nobody the target, with no roller at hand at all:
        the weapon at their feet is found on their own table."""
        self.state(1, 4)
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
        event = self.state(self.a_hit(), 8)
        self.assertGreater(sum(self.wolf_s_damage()), 0)
        line = undo.undo(self.expedition.pk, self.game_master, event.sequence)
        self.assertEqual(line.payload[undo.PAYLOAD_UNDONE], event.sequence)
        self.assertEqual(self.wolf_s_damage(), (0, 0))

    def test_a_member_struck_by_stated_dice_is_hurt_on_their_own_record(self):
        mira = pair(
            self.expedition.pk,
            self.kael_ref,
            combat.member_ref(self.mira.pk),
        )
        self.state(self.a_hit(mira), 8, pairing=mira)
        hurt = Character.objects.get(pk=self.mira.pk)
        self.assertGreater(hurt.fatigue_damage + hurt.body_damage, 0)
        self.assertIsNotNone(Seat.objects.get(member=self.mira).started_pools)
        self.assertEqual(figure_ref(self.wolf.pk), self.wolf_ref)
