"""The combat table: seating a figure, laying a pairing out, and what the
attacker needs (tarmar-studio #427).

No number is written here. Each is asked of the engine, or of the hex
board's own seat functions and menu, and the dashboard's is held to it.
"""

import time
from collections.abc import Collection
from unittest import mock

import tarmar_rules
from tarmar_engine import combat_math, hexes, policy
from tarmar_engine.actions import YIELD_SUFFIX

from battle.adaptation import snapshot_beast
from battle.persistence import TARMAR_PROFILE
from battle.services import snapshot_character
from battle.turn_menu import player_menu
from bestiary.generation import catalog_queryset
from characters.magic import battle_loadout
from characters.models import Character
from common.rolling import dice_total_range, pinned_dice
from common.signed_numbers import signed
from common.test_helpers import create_character
from expeditions import combat, encounters, seating, services, table, workbench
from expeditions.combat import (
    ATTACKER_ID,
    STANCES,
    TARGET_ID,
    combat_table,
    figure_ref,
    lowest_winning_face,
    member_ref,
    read_exchange,
)
from expeditions.encounters import PAYLOAD_FIGURES
from expeditions.figures import STOPS
from expeditions.models import (
    ARC_FRONT,
    ARC_REAR,
    ARC_SIDE,
    ARCS,
    MAX_RANGE_HEXES,
    ExpeditionFigure,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.seating import (
    DEFENDING,
    DODGING,
    OFF_BALANCE,
    PRONE,
    NotSeated,
    seated,
)
from expeditions.wording import words

from .helpers import (
    ExpeditionTestCase,
    begin_next_turn,
    pair,
    with_fixed_wording,
)

A_SWORD = [{"item_id": "broadsword", "quantity": 1}]
#: The engine's two names for a blow with the weapon in hand: from where the
#: figure stands, and after a charge (which is also its name for a blow from
#: the side or the rear).
WEAPON_BLOWS = ("ATTACK", "CHARGE ATTACK")
#: The pinned dice a test's generated people are rolled with.
A_PERSON_SEED = 427


class TableTestCase(ExpeditionTestCase):
    """Kael with a sword in hand, a wolf, and a seat for whoever needs one."""

    def setUp(self):
        super().setUp()
        Character.objects.filter(pk=self.kael.pk).update(equipment=A_SWORD)
        self.kael.refresh_from_db()
        (self.wolf,) = self.stand()

    def the_priced(self, exchange: combat.Exchange) -> combat.OptionReading:
        """The option of an exchange's menu that its line prices."""
        (priced,) = [
            option
            for option in exchange.options
            if option.letter == exchange.priced_letter
        ]
        return priced

    def seat(self, member=None, figure=None, **table_state) -> Seat:
        if figure is not None:
            seat, _made = Seat.objects.get_or_create(
                figure=figure, defaults={"expedition": self.expedition}
            )
        else:
            seat, _made = Seat.objects.get_or_create(
                expedition=self.expedition, member=member
            )
        if table_state:
            seat.table_state = table_state
            seat.save()
        return seat

    def a_person(self, calling: str = "archer") -> ExpeditionFigure:
        """Stand one generated person, the same one every run.

        A person's numbers and weapon are rolled, and the engine's menu
        turns on them (who is quicker decides who may close with whom). So
        the dice are pinned: a test that passes with one person and fails
        with another must not be left to the draw. Each person stood in a
        test gets the next seed, so two are not twins.
        """
        seed = A_PERSON_SEED + ExpeditionFigure.objects.count()
        with pinned_dice(seed):
            event = encounters.add_people(
                self.expedition.pk, self.game_master, calling=calling, count=1
            )
        return ExpeditionFigure.objects.get(pk=event.payload[PAYLOAD_FIGURES][0])

    def next_turn(self):
        """Begin the next turn, as a page just drawn would ask for it."""
        self.expedition.refresh_from_db()
        return begin_next_turn(
            self.expedition.pk, self.game_master, self.expedition.turn
        )

    def pairing(self, attacker: Seat, target: Seat, **facts) -> Pairing:
        return Pairing.objects.create(
            expedition=self.expedition, attacker=attacker, target=target, **facts
        )

    def fresh(self, pairing: Pairing) -> Pairing:
        """A pairing read again, its seats as the records now hold them."""
        return Pairing.objects.get(pk=pairing.pk)

    def kael_at_the_wolf(self, **facts) -> Pairing:
        return self.pairing(
            self.seat(member=self.kael), self.seat(figure=self.wolf), **facts
        )

    def listed(self) -> list[int]:
        """The pairings the panel lists, as the workbench reads them."""
        self.expedition.refresh_from_db()
        return [
            entry.pairing_id
            for entry in workbench.reading(self.expedition, self.game_master).pairings
        ]

    def engine_s_forecast(self, pairing: Pairing, names: Collection[str]):
        """The engine's own forecast for its option of one of ``names`` at
        the target, on the table the dashboard lays for the pairing."""
        attacker = seated(pairing.attacker, ATTACKER_ID)
        target = seated(pairing.target, TARGET_ID)
        laid = table.lay_out(
            attacker,
            target,
            arc=pairing.arc,
            distance=pairing.range_hexes or table.MELEE_DISTANCE,
        )
        for option in player_menu(TARMAR_PROFILE, laid.state, attacker):
            if option.name in names and option.target_id == TARGET_ID:
                assert option.forecast is not None
                return option.forecast
        raise AssertionError(f"the engine offers none of {sorted(names)}")


class SeatingTest(TableTestCase):
    def test_a_member_is_seated_as_the_board_seats_one(self):
        loadout = battle_loadout(self.kael)
        board = snapshot_character(
            self.kael,
            7,
            display_name=self.kael.name,
            archetype="",
            spells=loadout.spells,
            mana=loadout.mana,
        )
        self.assertEqual(seated(self.seat(member=self.kael), 7), board)

    def test_a_monster_is_seated_as_the_board_seats_its_beast(self):
        beast = self.wolf.beast
        assert beast is not None
        board = snapshot_beast(beast, 7, self.wolf.display_name, (0, 0), 0)
        self.assertEqual(seated(self.seat(figure=self.wolf), 7), board)

    def test_a_monster_is_as_hurt_as_its_figure_says(self):
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, fatigue=9, body=4
        )
        self.wolf.refresh_from_db()
        figure = seated(self.seat(figure=self.wolf), 1)
        self.assertEqual((figure.fatigue, figure.body), (9, 4))
        self.assertEqual(
            (figure.max_fatigue, figure.max_body),
            (self.wolf.fatigue_maximum, self.wolf.body_maximum),
        )
        self.assertTrue(figure.active)
        self.assertFalse(figure.prone)

    def test_a_monster_fights_from_its_own_stat_block_not_the_bestiary_s(self):
        stats = dict(self.wolf.stats)
        stats[STOPS] += 3
        self.wolf.stats = stats
        self.wolf.save()
        figure = seated(self.seat(figure=self.wolf), 1)
        self.assertEqual(figure.stops, stats[STOPS])
        beast = self.wolf.beast
        assert beast is not None
        self.assertNotEqual(figure.stops, beast.stops)

    def test_a_person_is_seated_from_their_character_under_their_figure_s_name(self):
        person = self.a_person("guard")
        figure = seated(self.seat(figure=person), 1)
        self.assertEqual(figure.name, person.display_name)
        self.assertFalse(figure.is_beast)
        assert person.character is not None
        self.assertEqual(figure.strength, person.character.effective_strength)

    def test_the_dead_are_seated_dead_and_down(self):
        Character.objects.filter(pk=self.kael.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.kael.refresh_from_db()
        figure = seated(self.seat(member=self.kael), 1)
        self.assertFalse(figure.alive)
        self.assertFalse(figure.active)
        self.assertTrue(figure.prone)

    def test_a_figure_whose_pool_is_emptied_is_unconscious_and_down(self):
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        self.kael.refresh_from_db()
        encounters.set_figure_pools(
            self.expedition.pk, self.game_master, self.wolf.pk, body=0
        )
        self.wolf.refresh_from_db()
        for seat in (self.seat(member=self.kael), self.seat(figure=self.wolf)):
            figure = seated(seat, 1)
            with self.subTest(figure=figure.name):
                self.assertTrue(figure.alive)
                self.assertFalse(figure.conscious)
                self.assertTrue(figure.prone)

    def test_what_the_table_knows_is_applied_last_and_only_what_it_may_keep(self):
        seat = self.seat(
            member=self.kael,
            **{DEFENDING: True, OFF_BALANCE: True, "strength": 99, "alive": False},
        )
        figure = seated(seat, 1)
        self.assertTrue(figure.defending)
        self.assertTrue(figure.off_balance)
        self.assertFalse(figure.dodging)
        self.assertEqual(figure.strength, self.kael.effective_strength)
        self.assertTrue(figure.alive)

    def test_the_unconscious_hold_no_stance(self):
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        self.kael.refresh_from_db()
        figure = seated(self.seat(member=self.kael, **{DEFENDING: True}), 1)
        self.assertFalse(figure.defending)
        self.assertTrue(figure.prone)

    def test_a_character_deleted_or_unfinished_is_not_seated(self):
        person = self.a_person("guard")
        Character.objects.filter(pk=person.character_id).update(is_deleted=True)
        person.refresh_from_db()
        unfinished = create_character(self.player, name="Half Made", fatigue_roll=None)
        gone = create_character(self.player, name="Gone", is_deleted=True)
        for seat in (
            self.seat(figure=person),
            Seat(expedition=self.expedition, member=unfinished),
            Seat(expedition=self.expedition, member=gone),
        ):
            with (
                self.subTest(seat=seating.seat_name(seat)),
                self.assertRaises(NotSeated),
            ):
                seated(seat, 1)


class LayOutTest(TableTestCase):
    def largest(self) -> ExpeditionFigure:
        beast = catalog_queryset().order_by("-size_hexes", "name").first()
        assert beast is not None and beast.size_hexes > 1
        event = encounters.add_beasts(
            self.expedition.pk, self.game_master, name=beast.slug, count=1
        )
        return ExpeditionFigure.objects.get(pk=event.payload[PAYLOAD_FIGURES][0])

    def test_the_engine_reads_back_the_arc_and_the_distance_asked_for(self):
        """For a one-hex pair and the largest beast of the bestiary, each way
        round: measured footprint to footprint, never head to head."""
        kael = self.seat(member=self.kael)
        for other in (self.seat(figure=self.wolf), self.seat(figure=self.largest())):
            for attacker, target in ((kael, other), (other, kael)):
                for arc in ARCS:
                    for distance in (1, 2, 7):
                        a, d = seated(attacker, ATTACKER_ID), seated(target, TARGET_ID)
                        laid = table.lay_out(a, d, arc=arc, distance=distance)
                        with self.subTest(
                            attacker=a.name, target=d.name, arc=arc, distance=distance
                        ):
                            self.assertTrue(laid.arc_placed)
                            self.assertEqual(
                                combat_math.figure_distance(a, d), distance
                            )
                            self.assertEqual(
                                hexes.arc_of(d.position, d.facing, a.position), arc
                            )
                            self.assertEqual(combat_math.attack_numbers(a, d).arc, arc)
                            self.assertEqual(laid.state.combatants, [a, d])
                            self.assertNotEqual(a.team, d.team)
                            if distance == table.MELEE_DISTANCE:
                                self.assertFalse(a.front_hexes.isdisjoint(d.footprint))

    def test_facing_its_target_a_figure_of_any_size_has_it_where_it_strikes(self):
        """In melee the attacker is turned to face the target and no
        more, so that has to be enough: for each footprint the engine has
        (one hex, three, seven), on either side of the pairing and in every
        arc, the target is in a hex the attacker strikes into, and the
        engine has a blow to offer."""
        kael = self.seat(member=self.kael)
        (three,) = self.stand(
            slug="test-three-hex", name="Test Three Hex", size_hexes=3
        )
        (seven,) = self.stand(
            slug="test-seven-hex", name="Test Seven Hex", size_hexes=7
        )
        sizes = set()
        for figure in (self.wolf, three, seven):
            other = self.seat(figure=figure)
            for attacker_seat, target_seat in ((other, kael), (kael, other)):
                for arc in ARCS:
                    a = seated(attacker_seat, ATTACKER_ID)
                    d = seated(target_seat, TARGET_ID)
                    laid = table.lay_out(a, d, arc=arc, distance=table.MELEE_DISTANCE)
                    sizes.add(len(a.footprint))
                    with self.subTest(attacker=a.name, target=d.name, arc=arc):
                        self.assertTrue(laid.arc_placed)
                        self.assertFalse(a.front_hexes.isdisjoint(d.footprint))
                        offered = player_menu(TARMAR_PROFILE, laid.state, a)
                        self.assertTrue(
                            [
                                option
                                for option in offered
                                if option.name in WEAPON_BLOWS
                                and option.target_id == TARGET_ID
                            ]
                        )
        self.assertEqual(sizes, {1, 3, 7})

    def test_an_arc_that_cannot_be_laid_out_is_placed_front_on_and_said_so(self):
        really = table._stands

        def only_front_on(attacker, target, arc, distance):
            return arc == ARC_FRONT and really(attacker, target, arc, distance)

        a = seated(self.seat(member=self.kael), ATTACKER_ID)
        d = seated(self.seat(figure=self.wolf), TARGET_ID)
        with mock.patch.object(table, "_stands", side_effect=only_front_on):
            laid = table.lay_out(a, d, arc=ARC_REAR, distance=1)
        self.assertFalse(laid.arc_placed)
        self.assertEqual(hexes.arc_of(d.position, d.facing, a.position), ARC_FRONT)
        self.assertEqual(combat_math.figure_distance(a, d), 1)

    def test_a_pair_no_hex_can_hold_is_a_fault_and_says_which_pair(self):
        """No footprint the engine has makes it so; were one to, the row
        would not show a number for a table that was never laid."""
        a = seated(self.seat(member=self.kael), ATTACKER_ID)
        d = seated(self.seat(figure=self.wolf), TARGET_ID)
        with (
            mock.patch.object(table, "_stands", return_value=False),
            self.assertRaises(ValueError) as fault,
        ):
            table.lay_out(a, d, arc=ARC_SIDE, distance=1)
        self.assertIn(a.name, str(fault.exception))
        self.assertIn(d.name, str(fault.exception))

    def test_the_row_says_so_when_the_arc_was_not_laid_out(self):
        really = table._stands
        pairing = self.kael_at_the_wolf(arc=ARC_REAR)
        with mock.patch.object(
            table,
            "_stands",
            side_effect=lambda a, d, arc, distance: arc == ARC_FRONT
            and really(a, d, arc, distance),
        ):
            exchange = read_exchange(pairing)
        self.assertEqual(exchange.arc_note, words().combat_panel.arc_not_placed)
        self.assertEqual(read_exchange(pairing).arc_note, "")

    def test_the_farthest_range_is_laid_out_and_its_menu_read_in_good_time(self):
        archer = self.seat(figure=self.a_person("archer"))
        pairing = self.pairing(
            archer, self.seat(member=self.kael), range_hexes=MAX_RANGE_HEXES
        )
        started = time.perf_counter()
        exchange = read_exchange(pairing)
        self.assertLess(time.perf_counter() - started, 5)
        self.assertTrue(exchange.options)


class LowestFaceTest(ExpeditionTestCase):
    def test_it_is_the_lowest_face_the_rules_call_a_hit_across_the_range(self):
        """Checked face by face against the rules' own resolution: every face
        from it up hits and none below does, naturals and all."""
        faces = range(1, tarmar_rules.DIE_FACES + 1)
        for target_number in range(-5, 45):
            for bonus in range(-25, 30):
                wins = [
                    face
                    for face in faces
                    if tarmar_rules.resolve_attack(
                        face, target_number, bonus, confirm_roll=10, fumble_roll=1
                    )["hit"]
                ]
                lowest = lowest_winning_face(target_number, bonus)
                if wins != list(range(lowest, tarmar_rules.DIE_FACES + 1)):
                    self.fail(f"TN {target_number}, bonus {bonus}: {lowest} vs {wins}")


class ExchangeTest(TableTestCase):
    def assert_line_is_the_engine_s(self, pairing: Pairing, names=WEAPON_BLOWS):
        """With no modifier of the Game Master's, the row's numbers are the
        ones the engine's own menu forecasts for that attack."""
        exchange = read_exchange(pairing)
        forecast = self.engine_s_forecast(pairing, names)
        self.assertEqual(
            (exchange.target_number, exchange.bonus),
            (forecast.target_number, forecast.bonus),
        )
        self.assertEqual(
            tarmar_rules.DIE_FACES - forecast.winning_faces + 1, exchange.face
        )
        return exchange

    def test_the_line_is_the_engine_s_own_arithmetic(self):
        pairing = self.kael_at_the_wolf()
        exchange = self.assert_line_is_the_engine_s(pairing)
        attacker = seated(pairing.attacker, ATTACKER_ID)
        target = seated(pairing.target, TARGET_ID)
        table.lay_out(attacker, target, arc=ARC_FRONT, distance=1)
        numbers = combat_math.attack_numbers(attacker, target)
        self.assertEqual(exchange.target_number, numbers.target_number)
        self.assertEqual(exchange.bonus, numbers.bonus)
        self.assertEqual(exchange.why_not, "")
        self.assertIn(attacker.weapon.name, exchange.line)

    def test_each_arc_is_priced_as_the_engine_prices_it(self):
        front = read_exchange(self.kael_at_the_wolf())
        Pairing.objects.all().delete()
        for arc in (ARC_SIDE, ARC_REAR):
            pairing = self.kael_at_the_wolf(arc=arc)
            with self.subTest(arc=arc):
                exchange = self.assert_line_is_the_engine_s(pairing)
                assert exchange.bonus is not None and front.bonus is not None
                self.assertEqual(
                    exchange.bonus - front.bonus, hexes.arc_to_hit_bonus(arc)
                )
            pairing.delete()

    def test_the_game_master_s_modifier_is_added_to_the_roll(self):
        plain = read_exchange(self.kael_at_the_wolf())
        Pairing.objects.all().delete()
        for modifier in (3, -2):
            exchange = read_exchange(self.kael_at_the_wolf(modifier=modifier))
            with self.subTest(modifier=modifier):
                assert exchange.bonus is not None and plain.bonus is not None
                self.assertEqual(exchange.bonus, plain.bonus + modifier)
                self.assertEqual(exchange.target_number, plain.target_number)
                assert plain.target_number is not None
                self.assertEqual(
                    exchange.face,
                    lowest_winning_face(plain.target_number, plain.bonus + modifier),
                )
            Pairing.objects.all().delete()

    def test_a_hurt_attacker_s_roll_owes_what_the_engine_says_it_owes(self):
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue - 1
        )
        self.kael.refresh_from_db()
        pairing = self.kael_at_the_wolf()
        attacker = seated(pairing.attacker, ATTACKER_ID)
        injury, _off_balance = policy.action_roll_penalties(attacker)
        self.assertGreater(injury, 0)
        exchange = self.assert_line_is_the_engine_s(pairing)
        target = seated(pairing.target, TARGET_ID)
        table.lay_out(attacker, target, arc=ARC_FRONT, distance=1)
        self.assertEqual(
            exchange.bonus, combat_math.attack_numbers(attacker, target).bonus - injury
        )

    def test_an_off_balance_attacker_s_roll_owes_that_too(self):
        steady = read_exchange(self.kael_at_the_wolf())
        Pairing.objects.all().delete()
        self.seat(member=self.kael, **{OFF_BALANCE: True})
        exchange = self.assert_line_is_the_engine_s(self.kael_at_the_wolf())
        assert exchange.bonus is not None and steady.bonus is not None
        self.assertEqual(steady.bonus - exchange.bonus, combat_math.OFF_BALANCE_PENALTY)

    def test_a_target_defending_is_harder_to_hit_in_melee(self):
        plain = read_exchange(self.kael_at_the_wolf())
        Pairing.objects.all().delete()
        self.seat(figure=self.wolf, **{DEFENDING: True})
        exchange = self.assert_line_is_the_engine_s(self.kael_at_the_wolf())
        assert exchange.target_number is not None and plain.target_number is not None
        self.assertEqual(
            exchange.target_number - plain.target_number, hexes.DEFEND_DODGE_TN_BONUS
        )

    def test_a_target_dodging_is_harder_to_shoot_and_no_harder_to_strike(self):
        archer = self.seat(figure=self.a_person("archer"))
        kael = self.seat(member=self.kael)
        shot = self.pairing(archer, kael, range_hexes=6)
        blow = self.pairing(self.seat(figure=self.wolf), kael)
        plain_shot, plain_blow = read_exchange(shot), read_exchange(blow)
        self.seat(member=self.kael, **{DODGING: True})
        shot, blow = self.fresh(shot), self.fresh(blow)
        dodged = self.assert_line_is_the_engine_s(shot, combat.SHOTS)
        assert dodged.target_number is not None
        assert plain_shot.target_number is not None
        self.assertEqual(
            dodged.target_number - plain_shot.target_number,
            hexes.DEFEND_DODGE_TN_BONUS,
        )
        self.assertEqual(read_exchange(blow).target_number, plain_blow.target_number)

    def test_a_target_that_is_down_is_struck_as_from_behind(self):
        plain = read_exchange(self.kael_at_the_wolf())
        Pairing.objects.all().delete()
        self.seat(figure=self.wolf, **{PRONE: True})
        exchange = self.assert_line_is_the_engine_s(self.kael_at_the_wolf())
        assert exchange.bonus is not None and plain.bonus is not None
        self.assertEqual(
            exchange.bonus - plain.bonus,
            hexes.arc_to_hit_bonus(ARC_FRONT, defender_prone=True),
        )

    def test_a_shot_is_priced_at_its_range(self):
        archer = self.seat(figure=self.a_person("archer"))
        kael = self.seat(member=self.kael)
        near = self.assert_line_is_the_engine_s(
            self.pairing(archer, kael, range_hexes=2), combat.SHOTS
        )
        Pairing.objects.all().delete()
        far = self.assert_line_is_the_engine_s(
            self.pairing(archer, kael, range_hexes=MAX_RANGE_HEXES), combat.SHOTS
        )
        assert near.bonus is not None and far.bonus is not None
        self.assertEqual(
            near.bonus - far.bonus,
            hexes.missile_range_penalty(2)
            - hexes.missile_range_penalty(MAX_RANGE_HEXES),
        )
        self.assertNotEqual(near.bonus, far.bonus)

    @with_fixed_wording
    def test_the_sentence_says_the_face_or_that_only_a_natural_hits(self):
        said = words().combat_panel
        exchange = read_exchange(self.kael_at_the_wolf())
        assert exchange.bonus is not None
        self.assertIn(
            said.needs.format(face=exchange.face),
            exchange.line,
        )
        Pairing.objects.all().delete()
        hopeless = read_exchange(self.kael_at_the_wolf(modifier=-20))
        self.assertEqual(hopeless.face, tarmar_rules.DIE_FACES)
        assert hopeless.bonus is not None
        self.assertIn(
            said.needs_natural.format(face=hopeless.face),
            hopeless.line,
        )

    @with_fixed_wording
    def test_the_damage_is_the_engine_s_with_the_armour_it_takes_off(self):
        said = words().combat_panel
        pairing = self.kael_at_the_wolf()
        forecast = self.engine_s_forecast(pairing, WEAPON_BLOWS)
        self.assertEqual(forecast.armour_stops, 0)
        self.assertIn(
            said.damage.format(dice=forecast.damage_expression),
            read_exchange(pairing).line,
        )
        stats = dict(self.wolf.stats)
        stats[STOPS] = 2
        self.wolf.stats = stats
        self.wolf.save()
        armoured = self.engine_s_forecast(pairing, WEAPON_BLOWS)
        self.assertGreater(armoured.armour_stops, 0)
        self.assertIn(
            said.damage_less_armour.format(
                dice=armoured.damage_expression, stops=armoured.armour_stops
            ),
            read_exchange(Pairing.objects.get(pk=pairing.pk)).line,
        )

    @with_fixed_wording
    def test_armour_that_stops_the_highest_roll_is_said_to_stop_the_hit(self):
        """At the most the dice can roll, an ordinary hit does nothing; one
        stop fewer lets that one roll through."""
        said = words().combat_panel
        pairing = self.kael_at_the_wolf()
        dice = self.engine_s_forecast(pairing, WEAPON_BLOWS).damage_expression
        _least, most = dice_total_range(dice)
        for stops, sentence in (
            (most - 1, said.damage_less_armour),
            (most, said.damage_stopped),
            (most + 1, said.damage_stopped),
        ):
            self.wolf.stats = {**self.wolf.stats, STOPS: stops}
            self.wolf.save()
            with self.subTest(stops=stops):
                forecast = self.engine_s_forecast(pairing, WEAPON_BLOWS)
                self.assertEqual(forecast.armour_stops, stops)
                exchange = read_exchange(Pairing.objects.get(pk=pairing.pk))
                self.assertIn(
                    sentence.format(dice=dice, stops=stops),
                    self.the_priced(exchange).details,
                )

    def test_the_menu_is_never_asked_of_a_figure_that_cannot_act(self):
        said = words().combat_panel
        pairing = self.kael_at_the_wolf()
        cases = {
            said.is_down: {"fatigue_damage": self.fatigue, "is_alive": True},
            said.is_dead: {"fatigue_damage": 0, "is_alive": False},
        }
        for sentence, record in cases.items():
            Character.objects.filter(pk=self.kael.pk).update(**record)
            with (
                self.subTest(sentence=sentence),
                mock.patch.object(combat, "player_menu") as menu,
            ):
                exchange = read_exchange(Pairing.objects.get(pk=pairing.pk))
                menu.assert_not_called()
                self.assertEqual(exchange.why_not, sentence.format(name="Kael"))
                self.assertEqual(exchange.line, "")
                self.assertIsNone(exchange.face)
                self.assertEqual(exchange.options, ())

    def test_nothing_is_priced_against_a_target_out_of_the_fight(self):
        """The engine's menu offers no blow at the unconscious or the dead,
        so the row says which they are and asks the menu nothing."""
        said = words().combat_panel
        pairing = self.pairing(self.seat(figure=self.wolf), self.seat(member=self.kael))
        self.assertIsNotNone(read_exchange(pairing).face)
        cases = {
            said.target_is_down: {"fatigue_damage": self.fatigue},
            said.is_dead: {"is_alive": False},
        }
        for sentence, record in cases.items():
            Character.objects.filter(pk=self.kael.pk).update(**record)
            with (
                self.subTest(sentence=sentence),
                mock.patch.object(combat, "player_menu") as menu,
            ):
                exchange = read_exchange(self.fresh(pairing))
                menu.assert_not_called()
                self.assertEqual(exchange.why_not, sentence.format(name="Kael"))
                self.assertIsNone(exchange.face)

    def test_the_engine_offers_no_blow_at_the_fallen(self):
        """What the row above rests on: were the engine to offer one, the
        row would be hiding a number it could show."""
        pairing = self.pairing(self.seat(figure=self.wolf), self.seat(member=self.kael))
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        pairing = self.fresh(pairing)
        attacker = seated(pairing.attacker, ATTACKER_ID)
        target = seated(pairing.target, TARGET_ID)
        laid = table.lay_out(attacker, target, arc=ARC_FRONT, distance=1)
        offered = player_menu(TARMAR_PROFILE, laid.state, attacker)
        self.assertFalse(
            [o for o in offered if o.name in combat.BLOWS and o.target_id == TARGET_ID]
        )

    def priced_as(self, pairing: Pairing, name: str):
        """Assert the row prices the engine's option of that name, at the
        engine's numbers, and return the row."""
        exchange = read_exchange(pairing)
        forecast = self.engine_s_forecast(pairing, (name,))
        self.assertEqual(
            (exchange.target_number, exchange.bonus),
            (forecast.target_number, forecast.bonus),
        )
        self.assertEqual(
            tarmar_rules.DIE_FACES - forecast.winning_faces + 1, exchange.face
        )
        self.assertEqual(exchange.priced_attack, name)
        self.assertIn(forecast.damage_expression, exchange.line)
        self.assertEqual(exchange.why_not, "")
        return exchange

    def test_empty_hands_are_priced_as_the_engine_s_strike_in_close(self):
        """The engine offers a figure with nothing in hand no ATTACK, and
        does offer HTH ATTACK: that is the blow, so that is the row."""
        unarmed = self.pairing(self.seat(member=self.mira), self.seat(figure=self.wolf))
        exchange = self.priced_as(unarmed, "HTH ATTACK")
        said = words().combat_panel
        self.assertEqual(
            self.the_priced(exchange).name,
            said.attack_name_how.format(
                weapon=words().party_panel.bare_hands, how=said.attack_hand_to_hand
            ),
        )

    def kael_holds(self, item_id: str) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": item_id, "quantity": 1}]
        )
        self.kael.refresh_from_db()

    def test_a_bow_held_in_melee_is_priced_as_the_strike_in_close_too(self):
        self.kael_holds("longbow")
        pairing = self.kael_at_the_wolf()
        exchange = self.priced_as(pairing, "HTH ATTACK")
        # Made with bare hands, whatever is in the hand: the bow is not named.
        bow = seated(pairing.attacker, ATTACKER_ID).weapon
        self.assertEqual(bow.item_id, "longbow")
        self.assertNotIn(bow.name, exchange.line)

    def test_a_last_shot_listed_beside_the_strike_in_close_reads_as_an_attack(self):
        """Issue #595: the attack not chosen is named and priced as the other
        is, with the Game Master's modifier in what it needs, and reads the
        same once it is chosen."""
        said = words().combat_panel
        self.kael_holds("longbow")
        pairing = self.kael_at_the_wolf(modifier=-2)
        exchange = read_exchange(pairing)
        self.assertEqual(exchange.priced_attack, "HTH ATTACK")
        forecast = self.engine_s_forecast(pairing, ("ONE LAST SHOT",))
        assert forecast.target_number is not None and forecast.bonus is not None
        face = lowest_winning_face(forecast.target_number, forecast.bonus - 2)
        weapon = seated(pairing.attacker, ATTACKER_ID).weapon.name
        listed = next(option for option in exchange.options if option.letter == "l")
        self.assertEqual(
            (listed.name, listed.details),
            (
                said.attack_name_how.format(weapon=weapon, how=said.attack_last_shot),
                said.attack_details.format(
                    needs=said.needs.format(face=face),
                    damage=said.damage.format(dice=forecast.damage_expression),
                ),
            ),
        )
        chosen = read_exchange(pairing, letter="l")
        self.assertEqual(chosen.priced_attack, "ONE LAST SHOT")
        self.assertEqual(self.the_priced(chosen), listed)

    def test_a_last_shot_is_priced_where_it_is_all_the_engine_offers(self):
        """An archer beside a foe the engine will not let them strike in
        close has one attack, the last shot: priced under that name, though
        no range is stated."""
        archer = self.seat(figure=self.a_person("archer"))
        pairing = self.pairing(archer, self.seat(member=self.kael))
        exchange = self.priced_as(pairing, "ONE LAST SHOT")
        self.assertIn(seated(archer, ATTACKER_ID).weapon.name, exchange.line)
        # Resolved here, like any shot, with nothing said of the table.
        self.assertTrue(self.the_priced(exchange).on_dashboard)
        self.assertEqual(exchange.table_note, "")

    def test_a_weapon_in_hand_is_preferred_to_the_strike_in_close(self):
        """A dagger may strike either way; the row prices the plain blow."""
        self.kael_holds("dagger")
        pairing = self.kael_at_the_wolf()
        self.engine_s_forecast(pairing, ("HTH ATTACK",))
        exchange = self.assert_line_is_the_engine_s(pairing, ("ATTACK",))
        self.assertNotIn(words().combat_panel.attack_hand_to_hand, exchange.line)

    def test_a_blow_from_a_range_is_priced_as_the_engine_s_charge(self):
        """A sword set at a range has no shot, and the engine offers the
        charge: priced, and named by the weapon."""
        pairing = self.kael_at_the_wolf(range_hexes=2)
        exchange = self.priced_as(pairing, "CHARGE ATTACK")
        weapon = seated(pairing.attacker, ATTACKER_ID).weapon.name
        self.assertEqual(
            self.the_priced(exchange).name,
            words().combat_panel.attack_name.format(weapon=weapon),
        )
        # With empty hands, the charge into a strike in close.
        unarmed = self.pairing(
            self.seat(member=self.mira), self.seat(figure=self.wolf), range_hexes=2
        )
        self.priced_as(unarmed, "CHARGE ATTACK (HTH)")

    def test_a_thrower_s_shot_is_preferred_to_its_charge_at_a_range(self):
        self.kael_holds("dagger")
        pairing = self.kael_at_the_wolf(range_hexes=2)
        self.engine_s_forecast(pairing, ("CHARGE ATTACK",))
        self.assert_line_is_the_engine_s(pairing, ("MISSILE ATTACK",))

    def test_a_blow_from_the_side_or_the_rear_is_the_engine_s_charge_attack(self):
        for arc in (ARC_SIDE, ARC_REAR):
            Pairing.objects.all().delete()
            with self.subTest(arc=arc):
                exchange = self.priced_as(
                    self.kael_at_the_wolf(arc=arc), "CHARGE ATTACK"
                )
                self.assertIn("Broadsword", exchange.line)
                # The paired blow is the dashboard's to resolve under that
                # name too, and the list of options says so.
                self.assertTrue(self.the_priced(exchange).on_dashboard)

    def test_a_charge_from_a_range_is_marked_as_played_at_the_table(self):
        exchange = read_exchange(self.kael_at_the_wolf(range_hexes=3))
        self.assertFalse(self.the_priced(exchange).on_dashboard)

    def test_the_modifier_is_added_to_whichever_attack_is_priced(self):
        unarmed = self.pairing(self.seat(member=self.mira), self.seat(figure=self.wolf))
        plain = read_exchange(unarmed)
        Pairing.objects.filter(pk=unarmed.pk).update(modifier=-2)
        harder = read_exchange(self.fresh(unarmed))
        assert plain.bonus is not None and harder.bonus is not None
        self.assertEqual(harder.bonus, plain.bonus - 2)
        self.assertEqual(harder.target_number, plain.target_number)

    def test_with_no_attack_offered_at_all_there_is_no_number_and_the_options_are_shown(
        self,
    ):
        """Only when the engine offers no blow at all, by any name."""
        said = words().combat_panel
        down = self.pairing(
            self.seat(member=self.kael, prone=True), self.seat(figure=self.wolf)
        )
        offered = [
            option.name
            for option in combat.menu_for(
                combat.lay_pairing(
                    down,
                    seated(down.attacker, ATTACKER_ID),
                    seated(down.target, TARGET_ID),
                ),
                seated(down.attacker, ATTACKER_ID),
            )
            if option.target_id == TARGET_ID
        ]
        self.assertFalse(set(offered) & {*combat.BLOWS, *combat.SHOTS})
        exchange = read_exchange(down)
        self.assertEqual(
            exchange.why_not,
            said.no_blow.format(attacker="Kael", target=self.wolf.display_name),
        )
        self.assertEqual((exchange.line, exchange.face), ("", None))
        self.assertTrue(exchange.options)
        # And from a range: no shot, and no charge either.
        Pairing.objects.filter(pk=down.pk).update(range_hexes=6)
        out_of_reach = read_exchange(self.fresh(down))
        self.assertEqual(
            out_of_reach.why_not,
            said.no_shot.format(attacker="Kael", target=self.wolf.display_name),
        )
        self.assertIsNone(out_of_reach.target_number)
        self.assertTrue(out_of_reach.options)

    def test_the_engine_s_doubles_for_a_yielded_move_are_left_out(self):
        """In melee and front on, the engine lists none, so the scene
        above cannot tell whether they are left out. At the side, the rear
        and at a range it lists one for every option that moves."""
        for facts in ({"arc": ARC_SIDE}, {"arc": ARC_REAR}, {"range_hexes": 4}):
            Pairing.objects.all().delete()
            pairing = self.kael_at_the_wolf(**facts)
            attacker = seated(pairing.attacker, ATTACKER_ID)
            laid = combat.lay_pairing(
                pairing, attacker, seated(pairing.target, TARGET_ID)
            )
            raw = [
                option.letter
                for option in player_menu(TARMAR_PROFILE, laid.state, attacker)
            ]
            doubles = [letter for letter in raw if letter.endswith(YIELD_SUFFIX)]
            with self.subTest(**facts):
                self.assertTrue(doubles, "the scene has no doubles to leave out")
                self.assertEqual(
                    [option.letter for option in read_exchange(pairing).options],
                    [letter for letter in raw if letter not in doubles],
                )

    def test_the_options_are_the_engine_s_menu_marked_and_without_its_doubles(self):
        pairing = self.kael_at_the_wolf()
        exchange = read_exchange(pairing)
        attacker = seated(pairing.attacker, ATTACKER_ID)
        target = seated(pairing.target, TARGET_ID)
        laid = table.lay_out(attacker, target, arc=ARC_FRONT, distance=1)
        menu = [
            option
            for option in player_menu(TARMAR_PROFILE, laid.state, attacker)
            if not option.letter.endswith("_yield")
        ]
        self.assertEqual(
            [option.letter for option in exchange.options],
            [option.letter for option in menu],
        )
        by_name = {
            option.name: reading
            for option, reading in zip(menu, exchange.options, strict=True)
        }
        self.assertTrue(by_name["ATTACK"].on_dashboard)
        self.assertTrue(by_name["DEFEND"].on_dashboard)
        self.assertFalse(by_name["DISENGAGE"].on_dashboard)
        # The paired attack reads as the row does; what is played at the
        # table keeps the engine's own sentence.
        self.assertIn(by_name["ATTACK"].name, exchange.line)
        self.assertIn(by_name["ATTACK"].details, exchange.line)
        for option, reading in zip(menu, exchange.options, strict=True):
            self.assertEqual(reading.cost, option.cost)
            if not reading.on_dashboard:
                self.assertEqual((reading.name, reading.details), (option.plain, ""))

    def test_a_fighter_who_cannot_be_seated_is_said_to_be_so(self):
        person = self.a_person("guard")
        attacking = self.pairing(self.seat(figure=person), self.seat(member=self.kael))
        attacked = self.pairing(self.seat(member=self.kael), self.seat(figure=person))
        Character.objects.filter(pk=person.character_id).update(is_deleted=True)
        for pairing in (attacking, attacked):
            with self.subTest(attacker=pairing.attacker_id):
                exchange = read_exchange(self.fresh(pairing))
                self.assertEqual(
                    exchange.why_not,
                    words().refusals.not_seated.format(name=person.display_name),
                )
                self.assertIsNone(exchange.face)


class PositionTest(TableTestCase):
    """Where the attacker stands to its target: what the rules add for it,
    read from the engine, and shown."""

    def engine_s(self, arc: str) -> int:
        return hexes.arc_to_hit_bonus(arc)

    def test_every_choice_is_labelled_with_the_engine_s_number_for_that_arc(self):
        said = words().combat_panel
        arc_words = {
            ARC_FRONT: said.arc_front,
            ARC_SIDE: said.arc_side,
            ARC_REAR: said.arc_rear,
        }
        self.assertEqual(
            combat.arc_choices(),
            [
                (
                    arc,
                    said.arc_option.format(
                        arc=arc_words[arc], bonus=signed(self.engine_s(arc))
                    ),
                )
                for arc in ARCS
            ],
        )
        # Three arcs, three numbers: a label with another arc's number is
        # a label that says the wrong thing.
        self.assertEqual(len({self.engine_s(arc) for arc in ARCS}), len(ARCS))
        self.assertEqual({arc for arc, _label in combat.arc_choices()}, set(ARCS))

    def test_the_bonus_is_broken_out_and_only_the_position_moves_with_the_arc(self):
        said = words().combat_panel
        from_words = {
            ARC_FRONT: said.from_front,
            ARC_SIDE: said.from_side,
            ARC_REAR: said.from_rear,
        }
        rests = set()
        for arc in ARCS:
            Pairing.objects.all().delete()
            exchange = read_exchange(self.kael_at_the_wolf(arc=arc, modifier=-1))
            assert exchange.bonus is not None and exchange.position_bonus is not None
            rest = exchange.bonus - exchange.position_bonus + 1
            rests.add(rest)
            with self.subTest(arc=arc):
                self.assertEqual(exchange.position_bonus, self.engine_s(arc))
                self.assertEqual(exchange.priced_arc, arc)
                self.assertEqual(exchange.arc_moot, "")
                self.assertEqual(
                    exchange.breakdown,
                    said.breakdown.format(
                        bonus=signed(exchange.bonus),
                        position=signed(self.engine_s(arc)),
                        where=from_words[arc],
                        modifier=signed(-1),
                        rest=signed(rest),
                    ),
                )
        # Whatever else the rules count is the same from every side.
        self.assertEqual(len(rests), 1)

    def test_the_parts_come_to_the_whole_for_a_strike_in_close_too(self):
        """The +4 of a strike in close is the engine's, and is in "the
        rest": the position is still only what the arc adds."""
        unarmed = self.pairing(
            self.seat(member=self.mira), self.seat(figure=self.wolf), arc=ARC_REAR
        )
        exchange = read_exchange(unarmed)
        self.assertEqual(exchange.priced_attack, "HTH ATTACK")
        self.assertEqual(exchange.position_bonus, self.engine_s(ARC_REAR))
        self.assertIn(words().combat_panel.from_rear, exchange.line)

    def test_a_row_with_no_number_has_no_breakdown(self):
        down = self.pairing(
            self.seat(member=self.kael, prone=True), self.seat(figure=self.wolf)
        )
        exchange = read_exchange(down)
        self.assertEqual(
            (exchange.line, exchange.breakdown, exchange.position_bonus), ("", "", None)
        )
        self.assertEqual(exchange.priced_arc, "")

    def test_a_target_that_is_down_shows_its_rear_to_every_hex(self):
        """The choice of arc then changes nothing, and the row says so in
        its place."""
        said = words().combat_panel
        rear = hexes.arc_to_hit_bonus(ARC_FRONT, defender_prone=True)
        self.assertEqual(rear, self.engine_s(ARC_REAR))
        standing = read_exchange(self.kael_at_the_wolf())
        bonuses = set()
        for arc in ARCS:
            Pairing.objects.all().delete()
            Seat.objects.all().delete()
            exchange = read_exchange(
                self.pairing(
                    self.seat(member=self.kael),
                    self.seat(figure=self.wolf, prone=True),
                    arc=arc,
                )
            )
            bonuses.add(exchange.bonus)
            with self.subTest(arc=arc):
                self.assertEqual(exchange.position_bonus, rear)
                self.assertEqual(
                    exchange.arc_moot,
                    said.arc_moot.format(
                        name=self.wolf.display_name, bonus=signed(rear)
                    ),
                )
                self.assertIn(said.from_down, exchange.breakdown)
                # So the attack's name gives no side of it either (#595).
                weapon = seated(self.seat(member=self.kael), ATTACKER_ID).weapon.name
                self.assertEqual(
                    self.the_priced(exchange).name,
                    said.attack_name.format(weapon=weapon),
                )
        self.assertEqual(len(bonuses), 1)
        assert standing.bonus is not None
        self.assertEqual(bonuses, {standing.bonus + rear})

    def test_an_arc_that_could_not_be_laid_out_is_priced_and_said_as_the_front(self):
        said = words().combat_panel
        really = table._stands

        def only_front_on(attacker, target, arc, distance):
            return arc == ARC_FRONT and really(attacker, target, arc, distance)

        pairing = self.kael_at_the_wolf(arc=ARC_REAR)
        with mock.patch.object(table, "_stands", side_effect=only_front_on):
            exchange = read_exchange(pairing)
        self.assertEqual(exchange.arc_note, said.arc_not_placed)
        self.assertEqual(exchange.priced_arc, ARC_FRONT)
        self.assertEqual(exchange.position_bonus, self.engine_s(ARC_FRONT))
        self.assertIn(said.from_front, exchange.breakdown)
        self.assertNotIn(said.from_rear, exchange.breakdown)
        # And the blow is not named as coming from where it was not priced.
        self.assertNotIn(said.from_rear, exchange.line)

    def test_a_blow_from_the_side_or_the_rear_says_where_it_came_from(self):
        """The engine's name for it, CHARGE ATTACK, does not."""
        said = words().combat_panel
        from_words = {ARC_SIDE: said.from_side, ARC_REAR: said.from_rear}
        front = read_exchange(self.kael_at_the_wolf())
        self.assertEqual(
            self.the_priced(front).name, said.attack_name.format(weapon="Broadsword")
        )
        for arc, where in from_words.items():
            Pairing.objects.all().delete()
            exchange = read_exchange(self.kael_at_the_wolf(arc=arc))
            with self.subTest(arc=arc):
                self.assertEqual(
                    self.the_priced(exchange).name,
                    said.attack_name_how.format(weapon="Broadsword", how=where),
                )


class CombatTableTest(TableTestCase):
    def test_everyone_who_can_be_paired_has_a_card_and_reading_writes_nothing(self):
        person = self.a_person("guard")
        with mock.patch.object(
            Seat, "save", side_effect=AssertionError("a read wrote a seat")
        ):
            read = combat_table(self.expedition)
        self.assertEqual(
            [card.ref for card in read.party],
            [member_ref(self.kael.pk), member_ref(self.mira.pk)],
        )
        self.assertEqual(
            {card.ref for card in read.others},
            {figure_ref(self.wolf.pk), figure_ref(person.pk)},
        )
        self.assertEqual(read.turn, 0)
        self.assertEqual(Seat.objects.count(), 0)
        kael = read.party[0]
        assert kael.figure is not None
        self.assertEqual(kael.figure.weapon.name, "Broadsword")
        said = words().combat_panel
        self.assertEqual(
            [
                (control.stance, control.takes, control.label)
                for control in kael.controls
            ],
            [
                (DEFENDING, True, said.defend_button),
                (DODGING, True, said.dodge_button),
                (PRONE, True, said.down_button),
            ],
        )

    def test_a_member_whose_character_is_deleted_has_no_card_and_no_row(self):
        """Soft-deleted, a character stays on the party's roster until its
        row is removed: it is not at the table."""
        pairing = self.pairing(self.seat(member=self.mira), self.seat(figure=self.wolf))
        self.assertIn(
            "Mira", [card.name for card in combat_table(self.expedition).party]
        )
        self.assertEqual(self.listed(), [pairing.pk])
        Character.objects.filter(pk=self.mira.pk).update(is_deleted=True)
        read = combat_table(self.expedition)
        self.assertEqual([card.name for card in read.party], ["Kael"])
        self.assertEqual(self.listed(), [])
        with self.assertRaises(combat.ExpeditionRefusal) as refused:
            combat.fighter_named(self.expedition, member_ref(self.mira.pk))
        self.assertEqual(str(refused.exception), words().refusals.unknown_fighter)


class ArrangingTheTableTest(TableTestCase):
    def kael_and_the_wolf(self) -> tuple[str, str]:
        return member_ref(self.kael.pk), figure_ref(self.wolf.pk)

    def pair(self, attacker: str, target: str) -> Pairing:
        return pair(self.expedition.pk, attacker, target)

    def test_a_pairing_is_listed_by_its_two(self):
        pairing = self.pair(*self.kael_and_the_wolf())
        self.expedition.refresh_from_db()
        (entry,) = workbench.reading(self.expedition, self.game_master).pairings
        self.assertEqual(entry.pairing_id, pairing.pk)
        self.assertEqual(
            entry.title,
            words().combat_panel.pair_title.format(
                attacker="Kael", target=self.wolf.display_name
            ),
        )
        self.assertEqual(
            (entry.held, entry.select_why_not, entry.part_why_not), ("", "", "")
        )

    def test_anyone_may_be_set_against_anyone_and_the_other_way_round(self):
        kael, wolf = self.kael_and_the_wolf()
        mira = member_ref(self.mira.pk)
        (mate,) = self.stand()
        for attacker, target in (
            (kael, wolf),
            (wolf, kael),
            (kael, mira),
            (wolf, figure_ref(mate.pk)),
        ):
            self.pair(attacker, target)
        self.assertEqual(Pairing.objects.count(), 4)
        # One seat each, however many pairings they are in.
        self.assertEqual(Seat.objects.count(), 4)

    def test_nobody_who_is_not_at_this_table_is_named(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        (cleared,) = self.stand()
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, cleared.encounter_id
        )
        stranger = create_character(self.player, name="Stranger")
        deleted = create_character(self.player, name="Deleted", is_deleted=True)
        strangers = (
            figure_ref(theirs.pk),
            figure_ref(cleared.pk),
            figure_ref(999_999),
            member_ref(stranger.pk),
            member_ref(deleted.pk),
            f"member-{10**30}",
            "member-",
            "member-x",
            "wolf-1",
            "",
            None,
            7,
            ["member-1"],
        )
        for ref in strangers:
            with (
                self.subTest(ref=ref),
                self.assertRaises(combat.ExpeditionRefusal) as refused,
            ):
                combat.fighter_named(self.expedition, ref)
            self.assertEqual(str(refused.exception), words().refusals.unknown_fighter)

    def test_a_pairing_is_parted(self):
        pairing = self.pair(*self.kael_and_the_wolf())
        combat.unpair(self.expedition.pk, self.game_master, pairing.pk)
        self.assertEqual(Pairing.objects.count(), 0)
        with self.assertRaises(Pairing.DoesNotExist):
            combat.unpair(self.expedition.pk, self.game_master, pairing.pk)

    def test_a_pairing_holding_dice_is_not_parted_until_they_are_let_go(self):
        """Parting would drop the dice without handing back what was set up
        to hold them: refused in words, and nothing is written."""
        pairing = self.pair(*self.kael_and_the_wolf())
        Pairing.objects.filter(pk=pairing.pk).update(stated=[12])
        kinds = list(self.expedition.events.values_list("kind", flat=True))
        with self.assertRaises(combat.ExpeditionRefusal) as refused:
            combat.unpair(self.expedition.pk, self.game_master, pairing.pk)
        self.assertEqual(str(refused.exception), words().refusals.parted_while_held)
        self.assertEqual(Pairing.objects.get(pk=pairing.pk).stated, [12])
        self.assertEqual(
            list(self.expedition.events.values_list("kind", flat=True)), kinds
        )

    def test_the_reverse_s_range_never_moves_under_dice_it_holds(self):
        """Called directly: the workbench reads the same refusal in the same
        lock before it commits, so through it this is a guard only."""
        kael, wolf = self.kael_and_the_wolf()
        pairing = self.pair(kael, wolf)
        reverse = self.pair(wolf, kael)
        Pairing.objects.filter(pk=reverse.pk).update(stated=[12])
        reverse.refresh_from_db()
        pairing.range_hexes = 3
        with self.assertRaises(combat.ExpeditionRefusal) as refused:
            combat.even_the_reverse(pairing, reverse)
        self.assertEqual(
            str(refused.exception),
            words().refusals.reverse_facts_locked.format(
                attacker=self.wolf.display_name, target="Kael"
            ),
        )
        self.assertIsNone(Pairing.objects.get(pk=reverse.pk).range_hexes)

    def test_another_expedition_s_pairing_is_not_this_one_s_to_change(self):
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        pairing = pair(other.pk, member_ref(self.kael.pk), figure_ref(theirs.pk))
        with self.assertRaises(Pairing.DoesNotExist):
            combat.unpair(self.expedition.pk, self.game_master, pairing.pk)
        self.assertTrue(Pairing.objects.filter(pk=pairing.pk).exists())

    def test_whoever_has_left_the_table_is_passed_over_and_then_cleared(self):
        kael, wolf = self.kael_and_the_wolf()
        mira = member_ref(self.mira.pk)
        kael_s = self.pair(kael, wolf)
        self.pair(mira, wolf)
        # Mira leaves on the party's own page; the dashboard hears nothing.
        self.party.memberships.filter(character=self.mira).delete()
        read = combat_table(self.expedition)
        self.assertEqual(self.listed(), [kael_s.pk])
        self.assertEqual([card.name for card in read.party], ["Kael"])
        self.assertEqual(Pairing.objects.count(), 2)
        # The next change to the table clears her seat and her pairing.
        self.next_turn()
        self.assertEqual(Pairing.objects.count(), 1)
        self.assertFalse(Seat.objects.filter(member=self.mira).exists())

    def test_every_change_to_the_table_clears_whoever_has_left_it(self):
        """Each of the table's own changes, with Mira gone on another page:
        her seat and her pairing go with whichever comes first."""
        kael, wolf = self.kael_and_the_wolf()
        mira = member_ref(self.mira.pk)
        changes = {
            "choose": lambda: workbench.choose(
                self.expedition.pk,
                self.game_master,
                workbench.reading(self.expedition, self.game_master).mark,
                {"actor": kael},
            ),
            "select": lambda: workbench.choose(
                self.expedition.pk,
                self.game_master,
                workbench.reading(self.expedition, self.game_master).mark,
                {"pairing": self.at_the_wolf.pk},
            ),
            "unpair": lambda: combat.unpair(
                self.expedition.pk, self.game_master, self.at_the_wolf.pk
            ),
            "set_stance": lambda: combat.set_stance(
                self.expedition.pk, self.game_master, kael, DEFENDING, True
            ),
            "next_turn": self.next_turn,
            "end_combat": lambda: combat.end_combat(
                self.expedition.pk, self.game_master
            ),
        }
        for name, change in changes.items():
            Seat.objects.all().delete()
            self.party.memberships.get_or_create(character=self.mira)
            self.at_the_wolf = self.pair(kael, wolf)
            hers = self.pair(mira, wolf)
            Workbench.objects.all().delete()
            self.party.memberships.filter(character=self.mira).delete()
            self.expedition.refresh_from_db()
            with self.subTest(change=name):
                change()
                self.assertFalse(Seat.objects.filter(member=self.mira).exists())
                self.assertFalse(Pairing.objects.filter(pk=hers.pk).exists())

    def test_a_cleared_encounter_s_figures_leave_the_table_with_it(self):
        self.pair(*self.kael_and_the_wolf())
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, self.wolf.encounter_id
        )
        read = combat_table(self.expedition)
        self.assertEqual(self.listed(), [])
        self.assertEqual(read.others, ())
        self.next_turn()
        self.assertEqual(Pairing.objects.count(), 0)
        self.assertFalse(Seat.objects.filter(figure=self.wolf).exists())

    def test_a_figure_removed_takes_its_seat_and_its_pairings_with_it(self):
        self.pair(*self.kael_and_the_wolf())
        encounters.remove_figure(self.expedition.pk, self.game_master, self.wolf.pk)
        self.assertEqual(Pairing.objects.count(), 0)
        self.assertEqual(Seat.objects.filter(figure__isnull=False).count(), 0)

    def test_an_ended_expedition_s_table_is_read_and_not_changed(self):
        pairing = self.pair(*self.kael_and_the_wolf())
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertEqual(self.listed(), [pairing.pk])
        kael, _wolf = self.kael_and_the_wolf()
        for change in (
            lambda: combat.unpair(self.expedition.pk, self.game_master, pairing.pk),
            lambda: combat.set_stance(
                self.expedition.pk, self.game_master, kael, DEFENDING, True
            ),
            self.next_turn,
        ):
            with self.assertRaises(combat.ExpeditionRefusal) as refused:
                change()
            self.assertEqual(str(refused.exception), words().refusals.ended)


class StanceAndTurnTest(TableTestCase):
    def asked(self, fighter: str, stance: object, taken: object = True):
        return combat.set_stance(
            self.expedition.pk, self.game_master, fighter, stance, taken
        )

    def stance(self, fighter: str, stance: object, taken: object = True):
        """A stance changed: the log line it wrote."""
        event = self.asked(fighter, stance, taken)
        assert event is not None, "nothing changed"
        return event

    def test_asked_for_what_already_is_nothing_changes_and_nothing_is_logged(self):
        """Letting go of a stance not held once wrote "stands up" for a
        figure never down."""
        kael = member_ref(self.kael.pk)
        kinds_before = self.kinds()
        for stance in STANCES:
            with self.subTest(let_go_of=stance):
                self.assertIsNone(self.asked(kael, stance, False))
        # Not even a seat is left behind by a change that changed nothing.
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assertEqual(self.kinds(), kinds_before)
        self.stance(kael, DEFENDING)
        taken_once = self.kinds()
        self.assertIsNone(self.asked(kael, DEFENDING, True))
        self.assertEqual(self.kinds(), taken_once)
        self.assertEqual(self.state_of(member=self.kael), {DEFENDING: True})

    def test_taken_is_true_or_false_and_nothing_else(self):
        """Read loosely, a missing or mistyped "taken" would let a stance
        go."""
        kael = member_ref(self.kael.pk)
        self.stance(kael, PRONE)
        kinds_before = self.kinds()
        for taken in (None, "", "1", "0", "yes", 0, 1, [], {}):
            with (
                self.subTest(taken=taken),
                self.assertRaises(combat.ExpeditionRefusal) as refused,
            ):
                self.asked(kael, PRONE, taken)
            self.assertEqual(
                str(refused.exception), words().refusals.stance_taken_unknown
            )
        self.assertEqual(self.state_of(member=self.kael), {PRONE: True})
        self.assertEqual(self.kinds(), kinds_before)

    def state_of(self, **whose) -> dict:
        return Seat.objects.get(**whose).table_state

    def test_a_stance_is_kept_on_the_seat_and_written_in_the_log(self):
        kael = member_ref(self.kael.pk)
        event = self.stance(kael, DEFENDING)
        self.assertEqual(self.state_of(member=self.kael), {DEFENDING: True})
        self.assertEqual(event.kind, combat.KIND_STANCE)
        # It took their action, which Undo gives back.
        self.assertTrue(event.undoable)
        said = words()
        self.assertEqual(
            event.message,
            said.log.stance.format(name="Kael", stance=said.combat_panel.log_defending),
        )
        card = combat_table(self.expedition).party[0]
        self.assertEqual(card.chips, (said.combat_panel.defending,))
        # The button that took the stance now lets it go.
        defend = card.controls[0]
        self.assertEqual(
            (defend.stance, defend.takes, defend.label),
            (DEFENDING, False, said.combat_panel.stop_defending_button),
        )
        let_go = self.stance(kael, DEFENDING, False)
        self.assertEqual(self.state_of(member=self.kael), {})
        self.assertIn(said.combat_panel.log_not_defending, let_go.message)
        # The same button takes the stance again.
        self.assertFalse(let_go.undoable)

    def test_defending_and_dodging_are_one_action_and_down_is_beside_them(self):
        wolf = figure_ref(self.wolf.pk)
        self.stance(wolf, DEFENDING)
        self.stance(wolf, DODGING)
        self.assertEqual(self.state_of(figure=self.wolf), {DODGING: True})
        self.stance(wolf, PRONE)
        self.assertEqual(self.state_of(figure=self.wolf), {DODGING: True, PRONE: True})
        self.stance(wolf, DEFENDING)
        self.assertEqual(
            self.state_of(figure=self.wolf), {DEFENDING: True, PRONE: True}
        )
        self.stance(wolf, PRONE, False)
        self.assertEqual(self.state_of(figure=self.wolf), {DEFENDING: True})

    def test_a_stance_that_is_none_and_a_figure_out_of_the_fight_are_refused(self):
        kael = member_ref(self.kael.pk)
        refusals = words().refusals
        kinds_before = self.kinds()
        for stance in ("flying", OFF_BALANCE, "", None, ["prone"]):
            with (
                self.subTest(stance=stance),
                self.assertRaises(combat.ExpeditionRefusal) as refused,
            ):
                self.stance(kael, stance)
            self.assertEqual(str(refused.exception), refusals.unknown_stance)
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        with self.assertRaises(combat.ExpeditionRefusal) as refused:
            self.stance(kael, DEFENDING)
        self.assertEqual(
            str(refused.exception), refusals.stance_while_down.format(name="Kael")
        )
        with self.assertRaises(combat.ExpeditionRefusal) as refused:
            self.stance("member-0", DEFENDING)
        self.assertEqual(str(refused.exception), refusals.unknown_fighter)
        self.assertEqual(self.kinds(), kinds_before)

    def test_one_who_cannot_be_seated_takes_no_stance(self):
        unfinished = create_character(self.player, name="Half Made", fatigue_roll=None)
        self.party.memberships.create(character=unfinished)
        kinds_before = self.kinds()
        with self.assertRaises(combat.ExpeditionRefusal) as refused:
            self.stance(member_ref(unfinished.pk), DEFENDING)
        self.assertEqual(
            str(refused.exception),
            words().refusals.not_seated.format(name="Half Made"),
        )
        self.assertEqual(self.kinds(), kinds_before)
        # Refused, the change leaves nothing behind: not even their seat.
        self.assertFalse(Seat.objects.filter(member=unfinished).exists())

    def test_next_is_the_turn_after_the_one_the_page_showed(self):
        """A page drawn before the turn moved on would begin yet another,
        and let go of a stance taken in the turn it never showed."""
        refusals = words().refusals
        self.next_turn()
        self.stance(member_ref(self.kael.pk), DEFENDING)
        kinds_before = self.kinds()
        moved_on = refusals.turn_moved_on.format(turn=1)
        for stale, refusal in (
            (0, moved_on),
            (2, moved_on),
            (-1, moved_on),
            ("1", moved_on),
            (True, moved_on),
            (1.5, moved_on),
            ([1], moved_on),
            # No turn named at all: said as that, not as a turn moved on.
            (None, refusals.nothing_seen),
        ):
            with (
                self.subTest(seen=stale),
                self.assertRaises(combat.ExpeditionRefusal) as refused,
            ):
                begin_next_turn(self.expedition.pk, self.game_master, stale)
            self.assertEqual(str(refused.exception), refusal)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 1)
        self.assertEqual(self.state_of(member=self.kael), {DEFENDING: True})
        self.assertEqual(self.kinds(), kinds_before)
        begin_next_turn(self.expedition.pk, self.game_master, 1)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 2)

    def test_the_next_turn_begins_every_figure_s_turn_the_engine_s_way(self):
        """Defend and Dodge are let go and a figure down stays down, which
        is ``CombatantState.reset_for_turn``: the dashboard lists neither."""
        self.seat(member=self.kael, **{DEFENDING: True, OFF_BALANCE: True})
        self.seat(figure=self.wolf, **{DODGING: True, PRONE: True})
        self.seat(member=self.mira)
        event = self.next_turn()

        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 1)
        self.assertEqual(self.state_of(member=self.kael), {OFF_BALANCE: True})
        self.assertEqual(self.state_of(figure=self.wolf), {PRONE: True})
        self.assertEqual(self.state_of(member=self.mira), {})
        self.assertEqual(event.kind, combat.KIND_TURN)
        self.assertFalse(event.undoable)
        self.assertEqual(event.message, words().log.turn.format(turn=1))
        self.next_turn()
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 2)
        self.assertEqual(combat_table(self.expedition).turn, 2)
