"""Resolving an action on the combat table (tarmar-studio #427).

The dice here are named by each test. What they come to is never written
down: it is what the engine makes of the same dice on the same table, run
beside the dashboard's own resolving, and what the engine's own events say.
"""

import json
from dataclasses import replace
from unittest import mock

from tarmar_engine.engine import TurnRunner

from battle.profiles import tarmar_engine_profile
from characters import services as character_services
from characters.models import Character
from common.rolling import Roller, RollRecord, parse_dice_specification, roll_payload
from expeditions import combat, encounters, resolve, services, table
from expeditions.combat import (
    ATTACKER_ID,
    TARGET_ID,
    figure_ref,
    lay_pairing,
    member_ref,
    read_exchange,
)
from expeditions.models import KIND_ACTION, ExpeditionFigure, Pairing, Seat
from expeditions.resolve import (
    BODY_LOST,
    DIED,
    FATIGUE_LOST,
    GROUND_AFTER,
    GROUND_BEFORE,
    OPENED_FIGHT,
    PAYLOAD_ENGINE,
    PAYLOAD_LETTER,
    PAYLOAD_OPTION,
    PAYLOAD_PAIRING,
    PAYLOAD_SEATS,
    ROLL_STATED,
    ROLLS,
    SEAT_REF,
    STARTED_BODY,
    STARTED_FATIGUE,
    TABLE_STATE_AFTER,
    TABLE_STATE_BEFORE,
    act,
)
from expeditions.seating import (
    OFF_BALANCE,
    PRONE,
    SPARE_WEAPONS,
    TABLE_STATE_FIELDS,
    WEAPON,
    WEAPON_SKILL_LEVEL,
    apply_table_state,
    kept_after,
    seated,
    weapon_kept,
)
from expeditions.services import ExpeditionRefusal
from expeditions.wording import words

from .helpers import set_facts
from .test_combat import TableTestCase

#: Dice for the rules' own outcomes of a d20 and what follows it. A face of
#: 2 misses any Target Number here; 19 hits any; the naturals are the rules'.
A_MISS = [(2,)]
A_HIT = [(19,)]
A_FUMBLE_OFF_BALANCE = [(1,), (1,)]
A_FUMBLE_DROPPING = [(1,), (4,)]
A_FUMBLE_STRAINING = [(1,), (6,)]
A_CRITICAL = [(20,), (2,)]
A_SEVERE_CRITICAL = [(20,), (19,)]
#: More damage dice than any one action here asks for, each a 3.
DAMAGE = [(3,)] * 8


class Named(Roller):
    """A roller that gives the faces it was handed, roll by roll, and keeps
    what it was asked for. A damage roll of two dice takes the next face
    twice, so the tests need not know a weapon's dice."""

    def __init__(self, *rolls: tuple[int, ...]) -> None:
        super().__init__()
        self.waiting = list(rolls)
        self.asked: list[str] = []

    def roll(
        self,
        specification: str,
        *,
        purpose: str,
        modifier: int = 0,
        target_number: int | None = None,
        outcome: str | None = None,
    ) -> RollRecord:
        count, _sides, own = parse_dice_specification(specification)
        self.asked.append(purpose)
        faces = self.waiting.pop(0) * count
        total = own + modifier
        return RollRecord(
            purpose,
            specification.strip().lower(),
            faces,
            total,
            sum(faces) + total,
            target_number,
            outcome,
        )


class ResolveTestCase(TableTestCase):
    """The wolf set against Kael, and the dice named."""

    def setUp(self):
        super().setUp()
        self.kael_ref = member_ref(self.kael.pk)
        self.wolf_ref = figure_ref(self.wolf.pk)
        self.wolf_at_kael = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, self.kael_ref
        )

    def act(self, dice, pairing: Pairing | None = None, letter=None, actor=None):
        self.dice = Named(*dice)
        return act(
            self.expedition.pk,
            actor or self.game_master,
            (pairing or self.wolf_at_kael).pk,
            letter,
            roller=self.dice,
        )

    def engine_alone(self, dice, pairing: Pairing | None = None, modifier: int = 0):
        """What the engine makes of the same dice on the same table, run
        with nothing of the dashboard's but the seat and the layout.

        Returns:
            The attacker and the target as the engine left them, and its
            events.
        """
        pairing = self.fresh(pairing or self.wolf_at_kael)
        attacker = seated(pairing.attacker, ATTACKER_ID)
        target = seated(pairing.target, TARGET_ID)
        laid = lay_pairing(pairing, attacker, target)
        option = combat.paired_attack(pairing, combat.menu_for(laid, attacker))
        assert option is not None
        attacker.chosen_letter = option.letter
        attacker.chosen_target = option.target_id
        events: list[dict] = []
        runner = TurnRunner(
            laid.state, Named(*dice), events.append, tarmar_engine_profile()
        )
        if modifier:
            # The one thing the dashboard's runner adds.
            runner = table.TableRunner(
                laid.state,
                Named(*dice),
                events.append,
                tarmar_engine_profile(),
                modifier=modifier,
            )
        runner.execute_action(attacker)
        return attacker, target, events

    def sides(self, event) -> dict[str, dict]:
        return {side[SEAT_REF]: side for side in event.payload[PAYLOAD_SEATS]}

    def kael_now(self) -> Character:
        return Character.objects.get(pk=self.kael.pk)

    def kael_s_pools(self) -> tuple[int, int]:
        """Kael's Fatigue and Body as his record has them now."""
        kael = self.kael_now()
        fatigue, body = kael.current_fatigue, kael.current_body
        assert fatigue is not None and body is not None
        return fatigue, body


class ABlowTest(ResolveTestCase):
    def test_a_hit_takes_from_the_record_exactly_what_the_engine_took(self):
        dice = [*A_HIT, *DAMAGE]
        before = self.kael_now()
        fatigue, body = self.kael_s_pools()
        _attacker, target, engine_events = self.engine_alone(dice)
        took = (fatigue - target.fatigue, body - target.body)
        self.assertGreater(sum(took), 0)

        event = self.act(dice)

        after = self.kael_now()
        self.assertEqual(
            (
                after.fatigue_damage - before.fatigue_damage,
                after.body_damage - before.body_damage,
            ),
            took,
        )
        kael = self.sides(event)[self.kael_ref]
        self.assertEqual((kael[FATIGUE_LOST], kael[BODY_LOST]), took)
        # The log's lines are the engine's own, word for word.
        self.assertEqual(event.lines, [told["message"] for told in engine_events])
        self.assertEqual(
            [told["event_type"] for told in event.payload[PAYLOAD_ENGINE]],
            [told["event_type"] for told in engine_events],
        )
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertTrue(event.undoable)
        self.assertEqual(event.payload[PAYLOAD_PAIRING], self.wolf_at_kael.pk)
        self.assertEqual(event.payload[PAYLOAD_OPTION], "ATTACK")
        self.assertEqual(event.payload[PAYLOAD_LETTER], "j")
        self.assertIn("ATTACK", event.message)
        self.assertIn("Kael", event.message)

    def test_every_die_thrown_is_kept_and_none_is_thrown_that_was_not_asked(self):
        event = self.act([*A_HIT, *DAMAGE])
        self.assertEqual(self.dice.asked, ["attack", "damage"])
        self.assertEqual(
            [roll["purpose"] for roll in event.payload[ROLLS]], self.dice.asked
        )
        self.assertEqual(event.payload[ROLLS][0]["faces"], [19])
        # With no roller handed in, the dice are the site's and are kept too.
        thrown: list[RollRecord] = []
        real = Roller.roll

        def spied(roller, specification, **asked):
            record = real(roller, specification, **asked)
            thrown.append(record)
            return record

        with mock.patch.object(Roller, "roll", spied):
            rolled = act(self.expedition.pk, self.game_master, self.wolf_at_kael.pk)
        self.assertTrue(thrown)
        self.assertEqual(
            rolled.payload[ROLLS],
            [{**roll, ROLL_STATED: False} for roll in roll_payload(thrown)],
        )

    def test_the_numbers_rolled_against_are_the_row_s(self):
        """What the row said the attacker needed is what the engine rolled
        against: its own action event says so."""
        row = read_exchange(self.wolf_at_kael)
        event = self.act(A_MISS)
        (action,) = [
            told
            for told in event.payload[PAYLOAD_ENGINE]
            if told["event_type"] == "action"
        ]
        self.assertEqual(action["payload"]["target_number"], row.target_number)
        self.assertEqual(action["payload"]["to_hit_bonus"], row.bonus)

    def test_the_face_the_row_names_hits_and_the_one_below_it_misses(self):
        row = read_exchange(self.wolf_at_kael)
        assert row.face is not None and row.face > 2
        before = self.kael_now()
        self.act([(row.face - 1,)])
        self.assertEqual(self.kael_now().fatigue_damage, before.fatigue_damage)
        self.act([(row.face,), *DAMAGE])
        self.assertGreater(self.kael_now().fatigue_damage, before.fatigue_damage)

    def test_the_game_master_s_modifier_is_in_the_roll_the_engine_makes(self):
        row = read_exchange(self.wolf_at_kael)
        assert row.face is not None
        set_facts(
            self.expedition.pk,
            self.game_master,
            self.wolf_at_kael.pk,
            arc=self.wolf_at_kael.arc,
            range_hexes="",
            modifier=-3,
        )
        harder = read_exchange(self.fresh(self.wolf_at_kael))
        self.assertEqual(harder.face, row.face + 3)
        before = self.kael_now()
        # The face that hit without the modifier now misses, and the row's
        # new face hits.
        event = self.act([(row.face,)])
        self.assertEqual(self.kael_now().fatigue_damage, before.fatigue_damage)
        (action,) = [
            told
            for told in event.payload[PAYLOAD_ENGINE]
            if told["event_type"] == "action"
        ]
        self.assertEqual(action["payload"]["to_hit_bonus"], harder.bonus)
        self.act([(harder.face,), *DAMAGE])
        self.assertGreater(self.kael_now().fatigue_damage, before.fatigue_damage)

    def test_a_miss_writes_nothing_to_any_record_and_still_its_line(self):
        before = Character.objects.filter(pk=self.kael.pk).values()[0]
        event = self.act(A_MISS)
        self.assertEqual(Character.objects.filter(pk=self.kael.pk).values()[0], before)
        self.assertEqual(self.dice.asked, ["attack"])
        for side in event.payload[PAYLOAD_SEATS]:
            self.assertEqual((side[FATIGUE_LOST], side[BODY_LOST]), (0, 0))
            self.assertFalse(side[OPENED_FIGHT])
        self.assertTrue(event.lines)
        self.assertIsNone(Seat.objects.get(member=self.kael).started_pools)

    def test_a_critical_and_a_severe_one_are_the_engine_s_to_the_point(self):
        for dice in ([*A_CRITICAL, *DAMAGE], [*A_SEVERE_CRITICAL, *DAMAGE]):
            Character.objects.filter(pk=self.kael.pk).update(
                fatigue_damage=0, body_damage=0
            )
            with self.subTest(dice=dice[:2]):
                _attacker, target, engine_events = self.engine_alone(dice)
                fatigue, body = self.kael_s_pools()
                took = (fatigue - target.fatigue, body - target.body)
                event = self.act(dice)
                after = self.kael_now()
                self.assertEqual((after.fatigue_damage, after.body_damage), took)
                self.assertEqual(
                    event.lines, [told["message"] for told in engine_events]
                )
                self.assertIn("confirm", self.dice.asked)
                self.assertGreater(self.dice.asked.count("damage"), 1)

    def test_a_hurt_is_on_the_record_at_once_and_its_history_waits_for_the_close(self):
        history_before = list(self.kael_now().history or [])
        pools_before = self.kael_s_pools()
        event = self.act([*A_HIT, *DAMAGE])
        kael = self.kael_now()
        self.assertGreater(kael.fatigue_damage, 0)
        self.assertEqual(list(kael.history or []), history_before)
        # The pools the fight found are kept, once, for its one line.
        self.assertTrue(self.sides(event)[self.kael_ref][OPENED_FIGHT])
        seat = Seat.objects.get(member=self.kael)
        self.assertEqual(
            (seat.started_pools[STARTED_FATIGUE], seat.started_pools[STARTED_BODY]),
            pools_before,
        )
        again = self.act([*A_HIT, *DAMAGE])
        self.assertFalse(self.sides(again)[self.kael_ref][OPENED_FIGHT])
        self.assertEqual(
            Seat.objects.get(member=self.kael).started_pools, seat.started_pools
        )

    def test_a_monster_s_wounds_are_its_figure_s_own(self):
        (mate,) = self.stand()
        pairing = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, figure_ref(mate.pk)
        )
        dice = [*A_HIT, *DAMAGE]
        _attacker, target, _events = self.engine_alone(dice, pairing)
        event = self.act(dice, pairing)
        mate.refresh_from_db()
        self.assertEqual(mate.current_fatigue, target.fatigue)
        self.assertEqual(mate.current_body, target.body)
        self.assertGreater(mate.fatigue_damage + mate.body_damage, 0)
        hurt = self.sides(event)[figure_ref(mate.pk)]
        self.assertFalse(hurt[OPENED_FIGHT])
        self.assertIsNone(Seat.objects.get(figure=mate).started_pools)

    def test_a_person_s_wounds_are_their_character_s_own(self):
        person = self.a_person("guard")
        pairing = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, figure_ref(person.pk)
        )
        event = self.act([*A_HIT, *DAMAGE], pairing)
        character = Character.objects.get(pk=person.character_id)
        hurt = self.sides(event)[figure_ref(person.pk)]
        self.assertGreater(hurt[FATIGUE_LOST] + hurt[BODY_LOST], 0)
        self.assertEqual(
            (character.fatigue_damage, character.body_damage),
            (hurt[FATIGUE_LOST], hurt[BODY_LOST]),
        )
        self.assertTrue(hurt[OPENED_FIGHT])

    def test_a_flank_blow_is_the_engine_s_charge_attack_and_is_called_so(self):
        set_facts(
            self.expedition.pk,
            self.game_master,
            self.wolf_at_kael.pk,
            arc="rear",
            range_hexes="",
            modifier=0,
        )
        event = self.act([*A_HIT, *DAMAGE])
        self.assertEqual(event.payload[PAYLOAD_OPTION], "CHARGE ATTACK")
        self.assertGreater(self.kael_now().fatigue_damage, 0)
        # The engine's name stays, and the log says where it came from.
        said = words()
        self.assertEqual(
            event.message,
            said.log.action.format(
                attacker=self.wolf.display_name,
                option="CHARGE ATTACK",
                where=said.combat_panel.attack_where.format(
                    where=said.combat_panel.from_rear
                ),
                against=said.log.action_against.format(target="Kael"),
                stated="",
            ),
        )

    def test_a_blow_from_the_front_and_an_option_aimed_at_nobody_say_no_where(self):
        said = words()
        front = self.act(A_MISS)
        self.assertEqual(
            front.message,
            said.log.action.format(
                attacker=self.wolf.display_name,
                option="ATTACK",
                where="",
                against=said.log.action_against.format(target="Kael"),
                stated="",
            ),
        )
        set_facts(
            self.expedition.pk,
            self.game_master,
            self.wolf_at_kael.pk,
            arc="side",
            range_hexes="",
            modifier=0,
        )
        # From the side, an option of the menu aimed at nobody.
        row = read_exchange(self.fresh(self.wolf_at_kael))
        alone = next(option.letter for option in row.options if option.can_act)
        taken = self.act([], letter=alone)
        self.assertEqual(
            taken.message,
            said.log.action.format(
                attacker=self.wolf.display_name,
                option=taken.payload[PAYLOAD_OPTION],
                where="",
                against="",
                stated="",
            ),
        )


class AFumbleTest(ResolveTestCase):
    def test_a_beast_s_fumble_leaves_it_off_balance_until_its_next_action(self):
        event = self.act(A_FUMBLE_OFF_BALANCE)
        wolf = self.sides(event)[self.wolf_ref]
        self.assertEqual(wolf[TABLE_STATE_BEFORE], {})
        self.assertEqual(wolf[TABLE_STATE_AFTER], {OFF_BALANCE: True})
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {OFF_BALANCE: True}
        )
        steady = read_exchange(self.fresh(self.wolf_at_kael))
        # Its next action owes the penalty, as the row now says, and spends it.
        spent = self.act(A_MISS)
        (action,) = [
            told
            for told in spent.payload[PAYLOAD_ENGINE]
            if told["event_type"] == "action"
        ]
        self.assertEqual(action["payload"]["to_hit_bonus"], steady.bonus)
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, {})

    def test_a_beast_drops_and_breaks_nothing(self):
        """Natural weapons can neither drop nor break: the engine makes of
        either fumble a stumble, and the seat keeps that and no weapon."""
        for dice in (A_FUMBLE_DROPPING, A_FUMBLE_STRAINING):
            Seat.objects.filter(figure=self.wolf).update(table_state={})
            with self.subTest(dice=dice):
                self.act(dice)
                seat = Seat.objects.get(figure=self.wolf)
                self.assertEqual(seat.table_state, {OFF_BALANCE: True})
                self.assertEqual(seat.ground_weapons, [])


class APersonAndTheirWeaponTest(ResolveTestCase):
    def setUp(self):
        super().setUp()
        self.guard = self.a_person("guard")
        self.guard_ref = figure_ref(self.guard.pk)
        self.at_kael = combat.pair(
            self.expedition.pk, self.game_master, self.guard_ref, self.kael_ref
        )
        self.weapon = seated(self.fresh(self.at_kael).attacker, ATTACKER_ID).weapon
        assert self.weapon.item_id, "the guard was dealt a weapon"

    def guard_seat(self) -> Seat:
        return Seat.objects.get(figure=self.guard)

    def guard_seated(self):
        return seated(self.fresh(self.at_kael).attacker, ATTACKER_ID)

    def test_a_weapon_dropped_lies_at_their_feet_and_they_fight_bare_handed(self):
        event = self.act(A_FUMBLE_DROPPING, self.at_kael)
        seat = self.guard_seat()
        self.assertEqual(len(seat.ground_weapons), 1)
        self.assertEqual(seat.ground_weapons[0]["item_id"], self.weapon.item_id)
        self.assertEqual(seat.table_state[WEAPON]["item_id"], "")
        self.assertEqual(seat.table_state[WEAPON_SKILL_LEVEL], 0)
        figure = self.guard_seated()
        self.assertEqual(figure.weapon.item_id, "")
        self.assertEqual(figure.weapon_skill_level, 0)
        side = self.sides(event)[self.guard_ref]
        self.assertEqual(side[GROUND_BEFORE], [])
        self.assertEqual(side[GROUND_AFTER], seat.ground_weapons)
        # Their record is untouched: the weapon is theirs still.
        character = Character.objects.get(pk=self.guard.character_id)
        self.assertEqual(character.equipment[0]["item_id"], self.weapon.item_id)

    def test_what_lies_at_their_feet_is_picked_up_through_the_engine_s_own_option(self):
        self.act(A_FUMBLE_DROPPING, self.at_kael)
        row = read_exchange(self.fresh(self.at_kael))
        (pick_up,) = [
            option for option in row.options if option.can_act and option.letter == "q"
        ]
        self.assertTrue(pick_up.on_dashboard)

        event = self.act([], self.at_kael, letter=pick_up.letter)

        self.assertEqual(event.payload[PAYLOAD_OPTION], "PICK UP WEAPON")
        self.assertNotIn("Kael", event.message)
        seat = self.guard_seat()
        self.assertEqual(seat.ground_weapons, [])
        # In hand again, at the skill their record gives it: nothing is left
        # for the table to remember.
        self.assertEqual(seat.table_state, {})
        figure = self.guard_seated()
        self.assertEqual(figure.weapon, self.weapon)
        self.assertEqual(self.dice.asked, [])

    def test_disarmed_their_blow_is_the_engine_s_strike_in_close(self):
        """With empty hands the engine offers no ATTACK and, where it lets
        the figure close, does offer HTH ATTACK: the row prices that, and
        Resolve runs that, at the row's numbers."""
        at_wolf = combat.pair(
            self.expedition.pk, self.game_master, self.guard_ref, self.wolf_ref
        )
        # From the rear the engine lets anyone close, whoever is quicker.
        set_facts(
            self.expedition.pk,
            self.game_master,
            at_wolf.pk,
            arc="rear",
            range_hexes="",
            modifier=0,
        )
        self.act(A_FUMBLE_DROPPING, at_wolf)
        row = read_exchange(self.fresh(at_wolf))
        self.assertIn("HTH ATTACK", row.line)
        self.assertTrue(row.can_resolve)
        dice = [*A_HIT, *DAMAGE]
        _attacker, target, engine_events = self.engine_alone(dice, at_wolf)

        event = self.act(dice, at_wolf)

        self.assertEqual(event.payload[PAYLOAD_OPTION], "HTH ATTACK")
        self.assertEqual(event.payload[PAYLOAD_LETTER], "t")
        self.assertEqual(event.lines, [told["message"] for told in engine_events])
        self.wolf.refresh_from_db()
        self.assertEqual(
            (self.wolf.current_fatigue, self.wolf.current_body),
            (target.fatigue, target.body),
        )
        # A hit: the damage was rolled (the wolf's hide may stop it all).
        self.assertEqual(self.dice.asked, ["attack", "damage"])
        (action,) = [
            told
            for told in event.payload[PAYLOAD_ENGINE]
            if told["event_type"] == "action"
        ]
        self.assertEqual(action["payload"]["target_number"], row.target_number)
        self.assertEqual(action["payload"]["to_hit_bonus"], row.bonus)

    def test_a_weapon_strained_is_kept_so_and_breaks_on_the_next_fumble(self):
        self.act(A_FUMBLE_STRAINING, self.at_kael)
        self.assertTrue(self.guard_seat().table_state[WEAPON]["stressed"])
        self.assertTrue(self.guard_seated().weapon.stressed)
        self.act(A_FUMBLE_STRAINING, self.at_kael)
        seat = self.guard_seat()
        self.assertEqual(seat.table_state[WEAPON]["item_id"], "")
        # Broken, not dropped: nothing lies at their feet.
        self.assertEqual(seat.ground_weapons, [])


class RefusedTest(ResolveTestCase):
    def assert_refused(self, refusal: str, **asked):
        kinds_before = self.kinds()
        before = Character.objects.filter(pk=self.kael.pk).values()[0]
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.act([], **asked)
        self.assertEqual(str(refused.exception), refusal)
        # Refused, it rolled nothing and wrote nothing.
        self.assertEqual(self.dice.asked, [])
        self.assertEqual(self.kinds(), kinds_before)
        self.assertEqual(Character.objects.filter(pk=self.kael.pk).values()[0], before)

    def names(self) -> dict[str, str]:
        return {"attacker": self.wolf.display_name, "target": "Kael"}

    def test_an_option_that_is_not_on_the_menu_now_is_not_run(self):
        """The engine runs whatever letter a figure carries, offered or not:
        a wolf told to shoot would be resolved as a shot. So the menu is
        built first and asked."""
        refusal = words().refusals.not_on_the_menu.format(**self.names())
        for letter in ("f", "l", "q", "e", "zz", ""):
            with self.subTest(letter=letter):
                self.assert_refused(refusal, letter=letter)

    def test_an_option_played_at_the_table_is_not_run_here(self):
        row = read_exchange(self.wolf_at_kael)
        at_the_table = [
            option.letter for option in row.options if not option.on_dashboard
        ]
        self.assertTrue(at_the_table)
        refusal = words().refusals.not_on_the_menu.format(**self.names())
        for letter in at_the_table:
            with self.subTest(letter=letter):
                self.assert_refused(refusal, letter=letter)

    def test_a_letter_that_is_no_text_is_refused(self):
        for letter in (7, ["j"], {"j": 1}, True):
            with self.subTest(letter=letter):
                self.assert_refused(words().refusals.unknown_option, letter=letter)

    def test_the_paired_attack_may_be_asked_for_by_its_own_letter(self):
        event = self.act(A_MISS, letter="j")
        self.assertEqual(event.payload[PAYLOAD_OPTION], "ATTACK")

    def test_with_no_attack_offered_there_is_none_to_resolve(self):
        Seat.objects.filter(figure=self.wolf).update(table_state={PRONE: True})
        self.assertEqual(read_exchange(self.fresh(self.wolf_at_kael)).line, "")
        self.assert_refused(
            words().refusals.no_attack_to_resolve.format(**self.names())
        )

    def test_a_charge_from_a_range_is_moved_at_the_table_first(self):
        """The row prices the engine's charge; its move is not the
        dashboard's to make, and the engine, asked for the blow from there,
        would only say the charge fell short."""
        set_facts(
            self.expedition.pk,
            self.game_master,
            self.wolf_at_kael.pk,
            arc="front",
            range_hexes="6",
            modifier=0,
        )
        row = read_exchange(self.fresh(self.wolf_at_kael))
        self.assertTrue(row.line)
        self.assertFalse(row.can_resolve)
        self.assertEqual(row.table_note, words().combat_panel.charge_note)
        self.assert_refused(words().refusals.charge_at_the_table)
        self.assert_refused(
            words().refusals.not_on_the_menu.format(**self.names()), letter="b"
        )

    def test_nobody_out_of_the_fight_acts_or_is_struck(self):
        refusals = words().refusals
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        self.assert_refused(refusals.no_attack_to_resolve.format(**self.names()))
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=0)
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, body=0
        )
        self.assert_refused(
            refusals.acts_while_down.format(name=self.wolf.display_name)
        )

    def test_a_character_on_a_live_board_is_not_struck_from_here_too(self):
        """Two surfaces would be writing the same wounds."""
        with mock.patch.object(
            character_services, "seated_in_a_live_fight", return_value=True
        ) as asked:
            self.assert_refused(words().refusals.in_a_live_fight.format(name="Kael"))
        asked.assert_called()

    def test_a_fighter_who_cannot_be_seated_is_not_struck(self):
        person = self.a_person("guard")
        pairing = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, figure_ref(person.pk)
        )
        Character.objects.filter(pk=person.character_id).update(is_deleted=True)
        self.assert_refused(
            words().refusals.not_seated.format(name=person.display_name),
            pairing=pairing,
        )

    def test_a_player_resolves_nothing(self):
        from django.core.exceptions import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.act([*A_HIT, *DAMAGE], actor=self.player)
        self.assertEqual(self.dice.asked, [])

    def test_an_ended_expedition_and_another_s_pairing(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        elsewhere = combat.pair(
            other.pk, self.game_master, figure_ref(theirs.pk), self.kael_ref
        )
        with self.assertRaises(Pairing.DoesNotExist):
            self.act([*A_HIT, *DAMAGE], elsewhere)
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assert_refused(words().refusals.ended)


class AMemberSBlowRolledHereTest(ResolveTestCase):
    """A party member's attack may be rolled by the site, on the path a
    monster's takes, or thrown at the table and typed in: the row has both."""

    def setUp(self):
        super().setUp()
        self.mine = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        )

    def test_the_row_offers_resolve_and_the_box_for_stated_dice(self):
        row = read_exchange(self.mine)
        self.assertTrue(row.can_resolve)
        self.assertTrue(row.at_the_table)
        self.assertIsNotNone(row.owed)
        monsters = read_exchange(self.wolf_at_kael)
        self.assertTrue(monsters.can_resolve)
        self.assertFalse(monsters.at_the_table)

    def test_rolled_here_it_is_the_engine_s_blow_with_the_site_s_dice(self):
        dice = [*A_HIT, *DAMAGE]
        _attacker, target, engine_events = self.engine_alone(dice, self.mine)

        event = self.act(dice, self.mine)

        self.assertEqual(self.dice.asked, ["attack", "damage"])
        self.assertEqual(event.lines, [told["message"] for told in engine_events])
        self.assertEqual(event.payload[PAYLOAD_OPTION], "ATTACK")
        self.assertEqual(
            [roll[ROLL_STATED] for roll in event.payload[ROLLS]], [False, False]
        )
        self.wolf.refresh_from_db()
        self.assertEqual(
            (self.wolf.current_fatigue, self.wolf.current_body),
            (target.fatigue, target.body),
        )
        self.assertGreater(self.wolf.fatigue_damage + self.wolf.body_damage, 0)
        self.assertFalse(event.message.endswith(words().log.action_stated))

    def test_with_no_roller_handed_in_the_dice_are_the_site_s_roller_s(self):
        thrown: list[RollRecord] = []
        real = Roller.roll

        def spied(roller, specification, **asked):
            record = real(roller, specification, **asked)
            thrown.append(record)
            return record

        with mock.patch.object(Roller, "roll", spied):
            rolled = act(self.expedition.pk, self.game_master, self.mine.pk)
        self.assertTrue(thrown)
        self.assertEqual(
            rolled.payload[ROLLS],
            [{**roll, ROLL_STATED: False} for roll in roll_payload(thrown)],
        )

    def test_their_fumble_is_theirs_and_their_blow_is_undone_as_any_is(self):
        self.act(A_FUMBLE_OFF_BALANCE, self.mine)
        self.assertEqual(
            Seat.objects.get(member=self.kael).table_state, {OFF_BALANCE: True}
        )
        blow = self.act([*A_HIT, *DAMAGE], self.mine)
        self.assertEqual(Seat.objects.get(member=self.kael).table_state, {})
        from expeditions import undo

        line = undo.undo(self.expedition.pk, self.game_master, blow.sequence)
        self.assertEqual(line.payload[undo.PAYLOAD_UNDONE], blow.sequence)
        self.wolf.refresh_from_db()
        self.assertEqual((self.wolf.fatigue_damage, self.wolf.body_damage), (0, 0))

    def test_what_holds_for_a_monster_holds_for_a_member(self):
        refusals = words().refusals
        names = {"attacker": "Kael", "target": self.wolf.display_name}
        # An option that is not on the menu, and one played at the table.
        for letter in ("f", "zz", ""):
            with self.subTest(letter=letter):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.act([], self.mine, letter=letter)
                self.assertEqual(
                    str(refused.exception), refusals.not_on_the_menu.format(**names)
                )
                self.assertEqual(self.dice.asked, [])
        # A charge from a range; a member out of the fight.
        set_facts(
            self.expedition.pk,
            self.game_master,
            self.mine.pk,
            arc="front",
            range_hexes="4",
            modifier=0,
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.act([], self.mine)
        self.assertEqual(str(refused.exception), refusals.charge_at_the_table)
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.act([], self.mine)
        self.assertEqual(
            str(refused.exception), refusals.acts_while_down.format(name="Kael")
        )


class WhoseDiceRollForAMemberTest(ResolveTestCase):
    """When every attack is resolved at once: a monster's and a person's
    always, and a party member's when the Game Master has said so."""

    def rolled_here(self, fighter: object, value: object = True, actor=None):
        return combat.set_rolled_here(
            self.expedition.pk, actor or self.game_master, fighter, value
        )

    def held(self) -> list[int]:
        self.expedition.refresh_from_db()
        return self.expedition.rolled_here

    def test_it_is_set_and_unset_for_a_member_and_writes_no_line(self):
        kinds_before = self.kinds()
        self.assertEqual(self.held(), [])
        self.assertEqual(self.rolled_here(self.kael_ref), ("Kael", True))
        self.assertEqual(self.held(), [self.kael.pk])
        mira = combat.member_ref(self.mira.pk)
        self.rolled_here(mira)
        self.assertEqual(self.held(), sorted([self.kael.pk, self.mira.pk]))
        # Asked for what already is: nothing changes.
        self.assertEqual(self.rolled_here(self.kael_ref), ("Kael", False))
        self.assertEqual(self.rolled_here(self.kael_ref, False), ("Kael", True))
        self.assertEqual(self.held(), [self.mira.pk])
        self.assertEqual(self.rolled_here(self.kael_ref, False), ("Kael", False))
        self.assertEqual(self.kinds(), kinds_before)
        # No seat is made for it: it is the expedition's, and outlasts a fight.
        self.assertFalse(Seat.objects.filter(member=self.mira).exists())
        combat.end_combat(self.expedition.pk, self.game_master)
        self.assertEqual(self.held(), [self.mira.pk])

    def test_the_card_says_whose_dice_and_offers_the_other(self):
        said = words().combat_panel

        def card(name: str):
            self.expedition.refresh_from_db()
            return next(
                card
                for card in combat.combat_table(self.expedition).party
                if card.name == name
            )

        kael = card("Kael").dice
        assert kael is not None
        self.assertEqual(
            (kael.sets, kael.label, kael.chip), (True, said.rolled_here_button, "")
        )
        self.rolled_here(self.kael_ref)
        kael = card("Kael").dice
        assert kael is not None
        self.assertEqual(
            (kael.sets, kael.label, kael.chip),
            (False, said.rolled_at_table_button, said.rolled_here_chip),
        )
        mira = card("Mira").dice
        assert mira is not None
        self.assertTrue(mira.sets)
        # A monster's dice are the site's: its card has nothing to set.
        for other in combat.combat_table(self.expedition).others:
            self.assertIsNone(other.dice)

    def test_only_a_member_s_and_only_true_or_false(self):
        refusals = words().refusals
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.rolled_here(self.wolf_ref)
        self.assertEqual(str(refused.exception), refusals.rolled_here_members_only)
        for value in (None, "", "1", 1, 0, "yes", [True]):
            with (
                self.subTest(value=value),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.rolled_here(self.kael_ref, value)
            self.assertEqual(str(refused.exception), refusals.rolled_here_unknown)
        for nobody in ("member-0", "nobody", None, 7):
            with (
                self.subTest(fighter=nobody),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.rolled_here(nobody)
            self.assertEqual(str(refused.exception), refusals.unknown_fighter)
        self.assertEqual(self.held(), [])

    def test_a_player_sets_nothing_and_an_ended_expedition_takes_none(self):
        from django.core.exceptions import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.rolled_here(self.kael_ref, actor=self.player)
        services.end_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.rolled_here(self.kael_ref)
        self.assertEqual(str(refused.exception), words().refusals.ended)
        self.assertEqual(self.held(), [])

    def test_resolve_every_attack_takes_in_the_members_set_to_it_and_no_other(self):
        # Every blow a named miss. Left to the site's dice this failed on one
        # seed of the 120 the review tried: a blow that landed in one press
        # took a later press's attack off the menu, and that pairing was
        # passed over.
        every_blow_misses = mock.patch.object(resolve, "Roller", lambda: Named(*A_MISS))
        every_blow_misses.start()
        self.addCleanup(every_blow_misses.stop)
        kaels = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        )
        miras = combat.pair(
            self.expedition.pk,
            self.game_master,
            combat.member_ref(self.mira.pk),
            self.wolf_ref,
        )
        # Nobody set to it: the wolf's attack alone.
        events = resolve.resolve_all(self.expedition.pk, self.game_master).events
        self.assertEqual(
            [event.payload[PAYLOAD_PAIRING] for event in events],
            [self.wolf_at_kael.pk],
        )
        # Kael set to it: his too, in the order the pairings stand. Mira's
        # is left for her player.
        self.rolled_here(self.kael_ref)
        events = resolve.resolve_all(self.expedition.pk, self.game_master).events
        self.assertEqual(
            [event.payload[PAYLOAD_PAIRING] for event in events],
            [self.wolf_at_kael.pk, kaels.pk],
        )
        self.assertNotIn(
            miras.pk,
            [
                event.payload[PAYLOAD_PAIRING]
                for event in self.expedition.events.filter(kind=KIND_ACTION)
            ],
        )
        # Set back, his is left for his player again.
        self.rolled_here(self.kael_ref, False)
        events = resolve.resolve_all(self.expedition.pk, self.game_master).events
        self.assertEqual(
            [event.payload[PAYLOAD_PAIRING] for event in events],
            [self.wolf_at_kael.pk],
        )


class ResolveAllTest(ResolveTestCase):
    def test_every_monster_s_and_person_s_attack_is_resolved_in_order(self):
        (mate,) = self.stand()
        guard = self.a_person("guard")
        second = combat.pair(
            self.expedition.pk, self.game_master, figure_ref(mate.pk), self.kael_ref
        )
        third = combat.pair(
            self.expedition.pk, self.game_master, figure_ref(guard.pk), self.kael_ref
        )
        # A member's own pairing, and one with no attack now, are passed over.
        combat.pair(self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref)
        no_shot = combat.pair(
            self.expedition.pk, self.game_master, figure_ref(mate.pk), self.wolf_ref
        )
        set_facts(
            self.expedition.pk,
            self.game_master,
            no_shot.pk,
            arc="front",
            range_hexes="5",
            modifier=0,
        )
        kinds_before = self.kinds()

        resolved = resolve.resolve_all(self.expedition.pk, self.game_master)
        events = resolved.events

        self.assertEqual(
            [event.payload[PAYLOAD_PAIRING] for event in events],
            [self.wolf_at_kael.pk, second.pk, third.pk],
        )
        # The one with no attack now is named, with why; the member's own
        # is no monster's attack, and is not mentioned at all.
        self.assertEqual(
            resolved.passed_over,
            [
                words().combat_panel.passed_over.format(
                    attacker=mate.display_name,
                    target=self.wolf.display_name,
                    reason=words().refusals.charge_at_the_table,
                )
            ],
        )
        self.assertEqual(self.kinds(), [*kinds_before, *[KIND_ACTION] * 3])
        self.assertEqual(
            [event.sequence for event in events],
            sorted(event.sequence for event in events),
        )

    def test_a_pairing_refused_is_passed_over_and_the_ones_after_it_resolved(self):
        """The first in order has no attack to resolve; the two after it are
        resolved all the same."""
        (mate,) = self.stand()
        guard = self.a_person("guard")
        Seat.objects.filter(figure=self.wolf).update(table_state={PRONE: True})
        self.assertEqual(read_exchange(self.fresh(self.wolf_at_kael)).line, "")
        second = combat.pair(
            self.expedition.pk, self.game_master, figure_ref(mate.pk), self.kael_ref
        )
        # In the middle, one that cannot be seated.
        gone = combat.pair(
            self.expedition.pk, self.game_master, figure_ref(guard.pk), self.kael_ref
        )
        Character.objects.filter(pk=guard.character_id).update(is_deleted=True)
        (third_wolf,) = self.stand()
        fourth = combat.pair(
            self.expedition.pk,
            self.game_master,
            figure_ref(third_wolf.pk),
            self.kael_ref,
        )
        self.assertLess(self.wolf_at_kael.pk, second.pk)
        self.assertLess(gone.pk, fourth.pk)

        resolved = resolve.resolve_all(self.expedition.pk, self.game_master)

        self.assertEqual(
            [event.payload[PAYLOAD_PAIRING] for event in resolved.events],
            [second.pk, fourth.pk],
        )
        # Each passed over is named, in order, with why.
        said = words().combat_panel
        self.assertEqual(
            resolved.passed_over,
            [
                said.passed_over.format(
                    attacker=self.wolf.display_name,
                    target=self.kael.name,
                    reason=words().refusals.no_attack_to_resolve.format(
                        attacker=self.wolf.display_name, target=self.kael.name
                    ),
                ),
                said.passed_over.format(
                    attacker=guard.display_name,
                    target=self.kael.name,
                    reason=words().refusals.not_seated.format(name=guard.display_name),
                ),
            ],
        )

    def test_a_pairing_parted_while_the_others_are_resolved_is_not_named(self):
        """One parted between the list and its turn has nobody to resolve or
        to name; with nothing else set, the press says no monster is."""
        real = resolve.act

        def parted(expedition_id, actor, pairing_id):
            Pairing.objects.filter(pk=pairing_id).delete()
            return real(expedition_id, actor, pairing_id)

        with mock.patch.object(resolve, "act", parted):
            with self.assertRaises(ExpeditionRefusal) as refused:
                resolve.resolve_all(self.expedition.pk, self.game_master)
        self.assertEqual(str(refused.exception), words().combat_panel.no_monster_set)

    def test_a_figure_felled_by_an_earlier_blow_strikes_no_later_one(self):
        """Each is resolved from the records as the one before left them."""
        guard = self.a_person("guard")
        at_the_wolf = combat.pair(
            self.expedition.pk, self.game_master, figure_ref(guard.pk), self.wolf_ref
        )
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            body_damage=self.wolf.body_maximum - 1
        )
        Pairing.objects.filter(pk=self.wolf_at_kael.pk).delete()
        back = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, figure_ref(guard.pk)
        )
        self.assertLess(at_the_wolf.pk, back.pk)
        with mock.patch.object(
            resolve, "Roller", lambda: Named(*A_SEVERE_CRITICAL, *DAMAGE)
        ):
            resolved = resolve.resolve_all(self.expedition.pk, self.game_master)
        events = resolved.events
        # The wolf, felled, is passed over, and the answer says so.
        self.assertEqual(
            resolved.passed_over,
            [
                words().combat_panel.passed_over.format(
                    attacker=self.wolf.display_name,
                    target=guard.display_name,
                    reason=words().refusals.acts_while_down.format(
                        name=self.wolf.display_name
                    ),
                )
            ],
        )
        self.assertEqual(
            [event.payload[PAYLOAD_PAIRING] for event in events], [at_the_wolf.pk]
        )
        self.wolf.refresh_from_db()
        self.assertLessEqual(min(self.wolf.current_body, self.wolf.current_fatigue), 0)


class ShotsWaitTest(ResolveTestCase):
    """A shot or a throw is rolled at the table until the slice that keeps
    what one leaves behind."""

    def setUp(self):
        super().setUp()
        self.archer = self.a_person("archer")
        self.shooting = combat.pair(
            self.expedition.pk,
            self.game_master,
            figure_ref(self.archer.pk),
            self.kael_ref,
        )

    def at_range(self, hexes: int) -> Pairing:
        set_facts(
            self.expedition.pk,
            self.game_master,
            self.shooting.pk,
            arc="front",
            range_hexes=str(hexes),
            modifier=0,
        )
        return self.fresh(self.shooting)

    def test_a_shot_is_priced_and_not_resolved_here(self):
        row = read_exchange(self.at_range(8))
        self.assertTrue(row.line)
        self.assertFalse(row.can_resolve)
        self.assertEqual(row.table_note, words().combat_panel.shot_note)
        before = self.kael_now()
        for letter in (None, "f"):
            with self.subTest(letter=letter):
                with self.assertRaises(ExpeditionRefusal) as refused:
                    self.act([*A_HIT, *DAMAGE], self.shooting, letter=letter)
                self.assertEqual(self.dice.asked, [])
                self.assertIn(
                    str(refused.exception),
                    {
                        words().refusals.shot_at_the_table,
                        words().refusals.not_on_the_menu.format(
                            attacker=self.archer.display_name, target="Kael"
                        ),
                    },
                )
        self.assertEqual(
            (self.kael_now().fatigue_damage, self.kael_now().body_damage),
            (before.fatigue_damage, before.body_damage),
        )

    def test_asked_for_as_the_paired_attack_the_refusal_says_where_shots_are_rolled(
        self,
    ):
        self.at_range(8)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.act([], self.shooting)
        self.assertEqual(str(refused.exception), words().refusals.shot_at_the_table)

    def test_a_last_shot_hand_to_hand_has_no_button_and_is_not_run(self):
        row = read_exchange(self.fresh(self.shooting))
        last_shots = [option for option in row.options if option.letter == "l"]
        self.assertTrue(last_shots, "the engine offers an engaged archer a last shot")
        self.assertFalse(any(option.can_act for option in last_shots))
        with self.assertRaises(ExpeditionRefusal):
            self.act([*A_HIT, *DAMAGE], self.shooting, letter="l")
        self.assertEqual(self.dice.asked, [])

    def test_a_member_s_row_says_their_player_rolls_and_an_unpriced_row_says_nothing(
        self,
    ):
        mine = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        )
        theirs = read_exchange(mine)
        self.assertEqual(
            (theirs.table_note, theirs.member_note),
            ("", words().combat_panel.member_note.format(name="Kael")),
        )
        monsters = read_exchange(self.wolf_at_kael)
        self.assertEqual((monsters.table_note, monsters.member_note), ("", ""))
        # Down, the wolf has no attack: nothing is priced, so nothing is
        # said of who rolls it. Nor of a member's blow that is not priced.
        Seat.objects.filter(figure=self.wolf).update(table_state={PRONE: True})
        unpriced = read_exchange(self.fresh(self.wolf_at_kael))
        self.assertEqual((unpriced.line, unpriced.table_note), ("", ""))
        Seat.objects.filter(member=self.kael).update(table_state={PRONE: True})
        down = read_exchange(self.fresh(mine))
        self.assertEqual((down.line, down.member_note), ("", ""))


class EveryOptionTest(ResolveTestCase):
    """Each option the dashboard gives a button to, run here and by the
    engine alone, leaves the seat holding the figure as the engine left it."""

    def setUp(self):
        super().setUp()
        self.guard = self.a_person("guard")
        self.at_kael = combat.pair(
            self.expedition.pk,
            self.game_master,
            figure_ref(self.guard.pk),
            self.kael_ref,
        )

    def engine_runs(self, letter: str):
        pairing = self.fresh(self.at_kael)
        attacker = seated(pairing.attacker, ATTACKER_ID)
        target = seated(pairing.target, TARGET_ID)
        laid = lay_pairing(pairing, attacker, target)
        (option,) = [
            offered
            for offered in combat.menu_for(laid, attacker)
            if offered.letter == letter
        ]
        attacker.chosen_letter = option.letter
        attacker.chosen_target = option.target_id
        TurnRunner(
            laid.state, Named(), lambda event: None, tarmar_engine_profile()
        ).execute_action(attacker)
        return attacker, laid.state

    def offered(self) -> list[str]:
        row = read_exchange(self.fresh(self.at_kael))
        return [option.letter for option in row.options if option.can_act]

    def assert_seat_holds_what_the_engine_left(self, letter: str) -> None:
        engine_s, state = self.engine_runs(letter)
        self.act([], self.at_kael, letter=letter)
        ours = seated(self.fresh(self.at_kael).attacker, ATTACKER_ID)
        for field in (
            "weapon",
            "weapon_skill_level",
            "spare_weapons",
            "weapon_skills",
            "defending",
            "dodging",
            "prone",
            "off_balance",
        ):
            with self.subTest(letter=letter, field=field):
                self.assertEqual(getattr(ours, field), getattr(engine_s, field))
        with self.subTest(letter=letter, field="ground"):
            self.assertEqual(
                Seat.objects.get(figure=self.guard).ground_weapons,
                [weapon_kept(lying.weapon) for lying in state.ground_weapons],
            )

    def test_armed_then_sheathed_then_ready_again_and_disarmed(self):
        seen: set[str] = set()
        # Armed: the stances and putting the weapon away. Then whatever the
        # engine offers a figure with a weapon put away, and one disarmed.
        for scene in ("armed", "sheathed", "dropped"):
            if scene == "sheathed":
                Seat.objects.filter(figure=self.guard).update(table_state={})
                self.act([], self.at_kael, letter="w")
            if scene == "dropped":
                Seat.objects.filter(figure=self.guard).update(
                    table_state={}, ground_weapons=[]
                )
                self.act(A_FUMBLE_DROPPING, self.at_kael)
            start = Seat.objects.get(figure=self.guard)
            for letter in self.offered():
                Seat.objects.filter(pk=start.pk).update(
                    table_state=start.table_state, ground_weapons=start.ground_weapons
                )
                self.assert_seat_holds_what_the_engine_left(letter)
                seen.add(letter)
        # Defending, sheathing, taking a weapon put away into the hand
        # again, and picking one up: each was offered somewhere above and
        # run.
        self.assertLessEqual({"k", "w", "m", "q"}, seen)

    def test_a_weapon_put_away_is_among_those_carried_until_taken_up_again(self):
        in_hand = seated(self.fresh(self.at_kael).attacker, ATTACKER_ID).weapon
        self.act([], self.at_kael, letter="w")
        seat = Seat.objects.get(figure=self.guard)
        self.assertEqual(
            [spare["item_id"] for spare in seat.table_state[SPARE_WEAPONS]],
            [in_hand.item_id],
        )
        self.assertEqual(seat.table_state[WEAPON]["item_id"], "")
        self.act([], self.at_kael, letter="m")
        self.assertEqual(Seat.objects.get(figure=self.guard).table_state, {})


class SeatKeepsTest(ResolveTestCase):
    """What a seat keeps is the difference from the figure seated fresh, and
    applying it to a fresh figure gives the figure back."""

    def test_everything_kept_is_given_back(self):
        seat = Seat.objects.get(figure=self.wolf)
        fresh = seated(seat, ATTACKER_ID, with_table_state=False)
        changed = seated(seat, ATTACKER_ID, with_table_state=False)
        self.assertEqual(kept_after(changed, fresh), {})
        changed.off_balance = True
        changed.last_shot_spent = True
        changed.weapon = replace(changed.weapon, stressed=True)
        changed.weapon_skill_level = fresh.weapon_skill_level + 1
        changed.spare_weapons = [replace(fresh.weapon, name="A second")]
        changed.weapon_skills = {**fresh.weapon_skills, "something": 3}
        kept = kept_after(changed, fresh)
        self.assertEqual(
            set(kept), set(TABLE_STATE_FIELDS) - {"defending", "dodging", "prone"}
        )
        # What is kept is plain data a row can hold.
        self.assertEqual(json.loads(json.dumps(kept)), kept)
        again = seated(seat, ATTACKER_ID, with_table_state=False)
        apply_table_state(again, kept)
        for field in TABLE_STATE_FIELDS:
            with self.subTest(field=field):
                self.assertEqual(getattr(again, field), getattr(changed, field))

    def test_a_flag_the_record_itself_sets_is_not_kept(self):
        """Down for want of Fatigue is the record's to say: kept on the
        seat, it would hold a figure healed later to the ground."""
        seat = Seat.objects.get(figure=self.wolf)
        fresh = seated(seat, ATTACKER_ID, with_table_state=False)
        fresh.prone = True
        fallen = seated(seat, ATTACKER_ID, with_table_state=False)
        fallen.prone = True
        self.assertEqual(kept_after(fallen, fresh), {})


class TheEngineSaysDeadTest(ResolveTestCase):
    def test_a_figure_the_engine_leaves_dead_is_dead_on_the_record(self):
        """No blow kills by itself under these rules (death comes of a
        survival save), so the engine is stood in for here: were it to say
        so, the record would."""

        def kills(runner, attacker):
            target = runner.state.by_id(TARGET_ID)
            target.fatigue -= 1
            target.alive = False

        with mock.patch.object(table.TableRunner, "execute_action", kills):
            event = self.act([])
        kael = self.kael_now()
        self.assertFalse(kael.is_alive)
        self.assertIn(self.expedition.name, kael.death_cause)
        self.assertTrue(self.sides(event)[self.kael_ref][DIED])
        self.assertFalse(self.sides(event)[self.wolf_ref][DIED])
