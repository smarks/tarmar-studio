"""Every die of an action, thrown when it is chosen and kept until it is
taken (:mod:`expeditions.action_due`): which rolls there are, when they are
thrown, and when they go."""

from copy import deepcopy
from dataclasses import replace
from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.db import connection
from django.db.models import F
from django.test.utils import CaptureQueriesContext

from battle.roll_lines import DAMAGE_PURPOSE
from battle.roll_outcomes import ATTACK_PURPOSE
from characters.models import Character
from expeditions import action_due, combat, encounters, services, workbench
from expeditions.combat import CONFIRM_PURPOSE, FUMBLE, MISSILE_ATTACK
from expeditions.dice import DieOwed, HeldDie, SlotDice, SlotDie
from expeditions.figures import ATTACK_DAMAGE, ATTACKS
from expeditions.models import (
    ARC_FRONT,
    ARC_REAR,
    ARC_SIDE,
    ARCS,
    ActionDue,
    Expedition,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.resolve import ROLLS
from expeditions.seating import DEFENDING, WEAPON, seated, weapon_kept
from expeditions.table import TableRunner
from expeditions.wording import words

from .helpers import begin_next_turn, pair, with_fixed_wording
from .test_damage_set import STAND_IN_PURPOSE, a_craft_standing
from .test_resolve import Named
from .test_shots import A_MISS
from .test_workbench_resolve import DAMAGE_FACE, ResolveTestCase

#: A longbow's range at which the wolf is shot in these tests.
SHOT_RANGE = 6


#: The most a draw may ask of the database once the workbench is read: the
#: dice kept, and who stands beside the actor.
QUERIES_OF_A_DRAW = 3
#: What an action stood in for takes from its own actor.
COST_TO_THE_ACTOR = 2


class ActionDueTestCase(ResolveTestCase):
    """The wolf's bite on Kael, or Kael's blow or shot at the wolf."""

    def fresh(self) -> Expedition:
        return Expedition.objects.get(pk=self.expedition.pk)

    def attack(
        self, actor: str, target: str, *, shot: bool = False, **facts: str
    ) -> None:
        """Choose the actor's attack on the target, or their shot where they
        could strike a blow too, no response taken."""
        self.choose(actor=actor)
        read = self.choose(actor=actor, target=target)
        if facts:
            read = self.choose(actor=actor, target=target, **facts)
        letter = (
            next(option for option in read.options if MISSILE_ATTACK in option.identity)
            if shot
            else self.the_attack(read)
        ).letter
        chosen = {"actor": actor, "target": target, "letter": letter, **facts}
        self.choose(**chosen)
        self.choose(**chosen, response=workbench.RESPONSE_NONE)

    def throw(self, *faces: int) -> action_due.ActionReading:
        """What the press that completes the choice throws, the dice named.
        A die thrown and not named fails, and so does one named and not
        thrown."""
        dice = Named(*((face,) for face in faces))
        reading = action_due.throw(self.expedition.pk, self.game_master, roller=dice)
        self.assertEqual(dice.waiting, [])
        assert reading is not None
        return reading

    def drawn(self) -> action_due.ActionReading:
        """The action as a page just drawn shows it."""
        reading = action_due.reading(self.fresh(), self.read())
        assert reading is not None
        return reading

    def show(self, slot: str, total: int, *faces: int) -> action_due.ActionReading:
        """Have a die kept show another number, and throw what that brings."""
        due = ActionDue.objects.get(key=self.drawn().key)
        kept = SlotDie.read(due.rolls[slot])
        due.rolls[slot] = replace(kept, die=HeldDie(total)).kept()
        due.save()
        return self.throw(*faces)

    def purposes(self, reading: action_due.ActionReading) -> list[str]:
        return [row.purpose for row in reading.rows]

    def totals(self, reading: action_due.ActionReading) -> list[int | None]:
        return [row.total for row in reading.rows]

    def second_shot(self, purpose: str) -> str:
        return words().combat_panel.second_shot_purpose.format(purpose=purpose)

    def two_shots(self) -> None:
        """Kael's quick longbow at the wolf, chosen."""
        self.kael_equipped("longbow")
        self.kael.refresh_from_db()
        seat = Seat(expedition=self.expedition, member=self.kael)
        bow = seated(seat, combat.ATTACKER_ID).weapon
        assert bow.double_shot_dex, "the canon's longbow has a second shot"
        self.kael_equipped("longbow", dexterity=bow.double_shot_dex + 2)
        self.attack(self.kael_ref, self.wolf_ref, range=str(SHOT_RANGE))

    def kael_equipped(self, *items: str, **fields: int) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            equipment=[{"item_id": item, "quantity": 1} for item in items], **fields
        )

    def kael_s_weapon_strained(self) -> None:
        seat = pair(self.expedition.pk, self.kael_ref, self.wolf_ref).attacker
        weapon = seated(seat, combat.ATTACKER_ID).weapon
        seat.table_state = {WEAPON: weapon_kept(replace(weapon, stressed=True))}
        seat.save()

    def own_action(self) -> None:
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=workbench.NOBODY)
        letter = next(option.letter for option in read.options if not option.why_not)
        self.choose(actor=self.kael_ref, target=workbench.NOBODY, letter=letter)


class WhichRollsTest(ActionDueTestCase):
    def test_with_nothing_to_throw_with_a_die_wanting_is_owed(self):
        dice = SlotDice({"1-attack-1": SlotDie("1d20", HeldDie(7))})
        self.assertEqual(dice.roll("1d20", purpose=ATTACK_PURPOSE).total, 7)
        self.assertEqual(dice.stated_rolls, [True])
        with self.assertRaises(DieOwed) as wanting:
            dice.roll("2d6+1", purpose=DAMAGE_PURPOSE)
        self.assertEqual(wanting.exception.owed.dice, "2d6")

    def test_a_hit_asks_for_its_damage_and_says_what_it_takes(self):
        self.chosen()
        hit = self.hit()
        reading = self.throw(hit, DAMAGE_FACE)
        attack, damage = reading.rows
        self.assertEqual((attack.purpose, attack.total), (ATTACK_PURPOSE, hit))
        self.assertEqual((attack.dice, attack.minimum, attack.maximum), ("1d20", 1, 20))
        self.assertEqual(attack.outcome, "hit")
        self.assertEqual((damage.purpose, damage.total), (DAMAGE_PURPOSE, DAMAGE_FACE))
        self.assertEqual(reading.loss, (DAMAGE_FACE + damage.modifier, 0))
        self.assertEqual(reading.unneeded, ())
        self.assertFalse(reading.waiting)
        self.assertTrue(reading.aimed)

    def test_a_miss_shows_the_damage_roll_it_does_not_need(self):
        self.chosen()
        reading = self.throw(self.hit() - 1)
        self.assertEqual([row.outcome for row in reading.rows], ["miss"])
        self.assertEqual(reading.loss, (0, 0))
        (damage,) = reading.unneeded
        self.assertEqual((damage.purpose, damage.total), (DAMAGE_PURPOSE, None))

    def test_a_hit_made_a_miss_keeps_the_damage_number_out_of_use(self):
        self.chosen()
        hit = self.hit()
        attack, damage = self.throw(hit, DAMAGE_FACE).rows
        missed = self.show(attack.slot, hit - 1)
        self.assertEqual(missed.unneeded, (damage,))
        # And the number is there again once the attack hits.
        self.assertEqual(self.show(attack.slot, hit).rows[1], damage)

    def test_a_critical_asks_for_a_confirming_roll_and_a_second_damage_roll(self):
        self.chosen()
        reading = self.throw(20, self.hit() - 1, DAMAGE_FACE, DAMAGE_FACE)
        self.assertEqual(
            self.purposes(reading),
            [ATTACK_PURPOSE, CONFIRM_PURPOSE, DAMAGE_PURPOSE, DAMAGE_PURPOSE],
        )
        self.assertEqual(reading.loss[1], 0)

    def test_a_severe_critical_asks_for_a_third_and_hurts_body(self):
        self.chosen()
        reading = self.throw(20, self.hit(), DAMAGE_FACE, DAMAGE_FACE, DAMAGE_FACE)
        self.assertEqual(self.purposes(reading)[2:], [DAMAGE_PURPOSE] * 3)
        self.assertEqual(len({row.slot for row in reading.rows}), 5)
        self.assertGreater(reading.loss[1], 0)

    def test_a_hit_made_a_critical_moves_no_die(self):
        self.chosen()
        hit = self.hit()
        attack, damage = self.throw(hit, DAMAGE_FACE).rows
        reading = self.show(attack.slot, 20, hit - 1, 5)
        self.assertEqual(reading.rows[2].slot, damage.slot)
        self.assertEqual(self.totals(reading), [20, hit - 1, DAMAGE_FACE, 5])

    def test_a_fumble_asks_what_comes_of_it_for_claws_and_for_a_sword(self):
        for actor, target in (
            (self.wolf_ref, self.kael_ref),
            (self.kael_ref, self.wolf_ref),
        ):
            with self.subTest(actor=actor):
                self.attack(actor, target)
                reading = self.throw(1, 6)
                self.assertEqual(self.purposes(reading), [ATTACK_PURPOSE, FUMBLE])
                self.assertEqual(reading.rows[0].outcome, FUMBLE)
                self.assertEqual(reading.loss, (0, 0))
                self.assertTrue(reading.lines)

    def test_two_shots_have_their_own_rolls_the_second_named(self):
        self.two_shots()
        hit = self.hit()
        reading = self.throw(hit, 1, hit, 2)
        self.assertEqual(
            self.purposes(reading),
            [
                ATTACK_PURPOSE,
                DAMAGE_PURPOSE,
                self.second_shot(ATTACK_PURPOSE),
                self.second_shot(DAMAGE_PURPOSE),
            ],
        )
        self.assertEqual(self.totals(reading), [hit, 1, hit, 2])
        # The first shot made a miss leaves the second's dice where they are.
        reading = self.show(reading.rows[0].slot, *A_MISS[0])
        self.assertEqual(self.totals(reading), [A_MISS[0][0], hit, 2])

    def test_each_shot_that_misses_has_its_own_damage_row_out_of_use(self):
        self.two_shots()
        hit, miss = self.hit(), A_MISS[0][0]
        reading = self.throw(miss, miss)
        self.assertEqual(
            [(row.slot, row.purpose, row.total) for row in reading.unneeded],
            [
                ("1-damage-1", DAMAGE_PURPOSE, None),
                ("2-damage-1", self.second_shot(DAMAGE_PURPOSE), None),
            ],
        )
        reading = self.show("2-attack-1", hit, 2)
        self.assertEqual(self.totals(reading), [miss, hit, 2])
        self.assertEqual([row.slot for row in reading.unneeded], ["1-damage-1"])
        self.show("1-attack-1", hit, 1)
        reading = self.show("2-attack-1", miss)
        self.assertEqual(self.totals(reading), [hit, 1, miss])
        self.assertEqual(
            [(row.slot, row.total) for row in reading.unneeded], [("2-damage-1", 2)]
        )

    def test_a_target_the_first_shot_fells_is_not_shot_again(self):
        self.two_shots()
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            fatigue_damage=self.wolf.fatigue_maximum - 1
        )
        reading = self.throw(self.hit(), 6)
        self.assertEqual(self.purposes(reading), [ATTACK_PURPOSE, DAMAGE_PURPOSE])
        self.assertEqual(reading.unneeded, ())
        self.assertGreater(reading.loss[0], 0)

    def test_the_damage_out_of_use_is_a_plain_hit_s_where_only_a_20_hits(self):
        self.attack(self.wolf_ref, self.kael_ref, modifier="-20")
        read = self.read()
        assert read.exchange is not None
        self.assertEqual(read.exchange.face, 20)
        (damage,) = self.throw(19).unneeded
        self.assertEqual((damage.slot, damage.note), ("1-damage-1", ""))

    def test_what_an_action_costs_its_actor_is_told_apart_from_the_target_s(self):
        """No attack here costs its attacker anything today: one stood in for
        does."""
        self.chosen()
        hit = self.hit()
        execute = TableRunner.execute_action

        def costly(runner: TableRunner, actor: Any) -> None:
            execute(runner, actor)
            actor.fatigue -= COST_TO_THE_ACTOR

        with mock.patch.object(TableRunner, "execute_action", costly):
            reading = self.throw(hit, DAMAGE_FACE)
        self.assertEqual(reading.attacker_loss, (COST_TO_THE_ACTOR, 0))
        self.assertEqual(reading.loss, (DAMAGE_FACE + reading.rows[1].modifier, 0))

    def test_bare_hands_strike_hand_to_hand(self):
        self.kael_equipped()
        self.attack(self.kael_ref, self.wolf_ref)
        attack, damage = self.throw(self.hit(), 6).rows
        self.assertEqual((attack.outcome, damage.dice), ("hit", "1d6"))

    def test_a_weapon_strained_breaks_on_the_next_fumble(self):
        self.attack(self.kael_ref, self.wolf_ref)
        before = self.throw(1, 6)
        self.kael_s_weapon_strained()
        after = self.drawn()
        # The same weapon, so the same dice; what they do is another thing.
        self.assertEqual((after.key, after.rows), (before.key, before.rows))
        self.assertNotEqual(after.lines, before.lines)
        self.assertIn("breaks", " ".join(after.lines))

    def test_a_strained_bow_s_second_miss_has_its_damage_row_too(self):
        """The row is found with the first shot as it was: played as a
        fumble, that one would break the bow."""
        self.two_shots()
        self.kael_s_weapon_strained()
        reading = self.throw(self.hit(), 1, A_MISS[0][0])
        self.assertEqual([row.slot for row in reading.unneeded], ["2-damage-1"])

    def test_the_game_master_s_modifier_is_in_the_number_added(self):
        self.chosen()
        plain = self.throw(self.hit(), DAMAGE_FACE).rows[0]
        self.attack(self.wolf_ref, self.kael_ref, modifier="-3")
        (attack, *_rest) = self.drawn().rows
        self.assertEqual(attack.modifier, plain.modifier - 3)
        self.assertEqual(attack.outcome, "miss")

    def test_a_blow_that_breaks_a_craft_s_calm_asks_for_that_roll_too(self):
        """A roll this page has no words of its own for is a row like any."""
        self.chosen()
        with a_craft_standing():
            reading = self.throw(self.hit(), DAMAGE_FACE, 4)
        last = reading.rows[-1]
        self.assertEqual(
            (last.purpose, last.dice, last.total), (STAND_IN_PURPOSE, "1d10", 4)
        )

    def test_an_action_of_the_actor_s_own_that_rolls_is_thrown_for(self):
        """Drawing a dagger, which no menu here offers: its roll is made by
        the engine's own draw, in place of the option chosen."""
        self.kael_equipped("broadsword", "dagger")
        self.own_action()
        with mock.patch.object(TableRunner, "execute_action", TableRunner.draw_dagger):
            reading = self.throw(3)
        (row,) = reading.rows
        self.assertEqual((row.purpose, row.dice, row.total), ("draw dagger", "3d6", 9))
        self.assertFalse(reading.aimed)

    def test_an_action_with_no_dice_has_no_rows_and_keeps_nothing(self):
        self.own_action()
        reading = self.throw()
        self.assertEqual((reading.rows, reading.waiting), ((), False))
        self.assertFalse(ActionDue.objects.exists())

    def test_there_is_nothing_to_throw_before_the_choices_are_made(self):
        self.choose(actor=self.wolf_ref)
        read = self.read()
        self.assertTrue(workbench.action_why_not(read))
        self.assertIsNone(action_due.reading(self.fresh(), read))
        self.assertIsNone(action_due.throw(self.expedition.pk, self.game_master))
        self.assertFalse(ActionDue.objects.exists())

    def test_dice_held_one_at_a_time_keep_the_two_ways_apart(self):
        self.chosen()
        self.state(self.hit())
        read = self.read()
        self.assertEqual(workbench.action_why_not(read), read.held)
        self.assertIsNone(action_due.throw(self.expedition.pk, self.game_master))


@with_fixed_wording
class KeptDiceTest(ActionDueTestCase):
    def test_drawing_the_page_throws_and_writes_nothing(self):
        self.chosen()
        read = self.read()
        with CaptureQueriesContext(connection) as asked:
            reading = action_due.reading(self.expedition, read)
        assert reading is not None
        self.assertTrue(reading.waiting)
        self.assertEqual(self.totals(reading), [None])
        self.assertEqual(reading.unneeded, ())
        self.assertFalse(
            [query for query in asked if not query["sql"].startswith("SELECT")]
        )
        self.assertFalse(ActionDue.objects.exists())

    def test_only_a_game_master_throws(self):
        self.chosen()
        with self.assertRaises(PermissionDenied):
            action_due.throw(self.expedition.pk, self.create_player())

    def test_choosing_makes_nothing_at_the_table(self):
        self.chosen()
        kinds = self.kinds()
        self.throw(self.hit(), DAMAGE_FACE)
        self.assertFalse(Seat.objects.exists())
        self.assertFalse(Pairing.objects.exists())
        self.assertEqual(self.kinds(), kinds)

    def test_choices_changed_and_changed_back_find_the_same_dice(self):
        letter = self.chosen()
        before = self.throw(self.hit(), DAMAGE_FACE)
        self.attack(self.wolf_ref, self.mira_ref)
        other = self.throw(self.hit(), 5)
        self.assertNotEqual(other.key, before.key)
        self.assertEqual(self.chosen(), letter)
        self.assertEqual(self.throw(), before)
        self.assertEqual(ActionDue.objects.count(), 2)

    def test_a_response_moves_the_number_needed_and_keeps_the_dice(self):
        letter = self.chosen()
        before = self.throw(self.hit(), DAMAGE_FACE)
        self.choose(
            actor=self.wolf_ref,
            target=self.kael_ref,
            letter=letter,
            response=DEFENDING,
        )
        after = self.throw()
        self.assertEqual(after.key, before.key)
        self.assertEqual(after.rows[0].total, before.rows[0].total)
        self.assertNotEqual(after.rows[0].target_number, before.rows[0].target_number)

    def test_each_target_and_each_action_has_its_own_dice(self):
        """A shot at one target, the same shot by the same letter at another,
        and a strike in close at the first."""
        self.kael_equipped("longbow")
        keys, letters = [], []
        for target, hexes in (
            (self.wolf_ref, str(SHOT_RANGE)),
            (self.mira_ref, str(SHOT_RANGE)),
            (self.wolf_ref, ""),
        ):
            self.choose(actor=self.mira_ref)
            self.attack(self.kael_ref, target, range=hexes)
            letters.append(self.read().letter)
            keys.append(self.drawn().key)
        self.assertEqual(letters[0], letters[1])
        self.assertNotEqual(letters[0], letters[2])
        self.assertEqual(len(set(keys)), 3)

    def test_two_fighters_with_the_same_weapon_share_no_dice(self):
        keys = set()
        for member, ref in ((self.kael, self.kael_ref), (self.mira, self.mira_ref)):
            Character.objects.filter(pk=member.pk).update(
                equipment=[{"item_id": "broadsword", "quantity": 1}]
            )
            self.attack(ref, self.wolf_ref)
            keys.add(self.throw(1, 6).key)
        self.assertEqual(len(keys), 2)

    def test_the_side_and_the_modifier_move_no_die(self):
        """The engine gives a blow another letter from the side, and a bow's
        shot another name in melee; it is the same action, with its dice."""
        for weapon in ("broadsword", "longbow", None):
            with self.subTest(weapon=weapon):
                ActionDue.objects.all().delete()
                self.kael_equipped(*([weapon] if weapon else []))
                shot = weapon == "longbow"
                self.attack(self.kael_ref, self.wolf_ref, shot=shot, arc=ARC_FRONT)
                letters = {self.read().letter}
                thrown = self.throw(1, 6)
                for facts in (
                    {"arc": ARC_SIDE},
                    {"arc": ARC_REAR},
                    {"arc": ARC_FRONT},
                    {"arc": ARC_FRONT, "modifier": "2"},
                    {"arc": ARC_FRONT, "modifier": "0"},
                ):
                    self.attack(self.kael_ref, self.wolf_ref, shot=shot, **facts)
                    letters.add(self.read().letter)
                    now = self.throw()
                    self.assertEqual(now.key, thrown.key)
                    self.assertEqual(self.totals(now), self.totals(thrown))
                self.assertEqual(ActionDue.objects.count(), 1)
                # Bare hands strike by the one letter from every side.
                self.assertEqual(len(letters), 2 if weapon else 1)

    def test_a_shot_s_range_moves_no_die(self):
        self.kael_equipped("longbow")
        self.attack(self.kael_ref, self.wolf_ref, shot=True, range=str(SHOT_RANGE))
        thrown = self.throw(1, 6)
        for hexes in ("3", "1", "", str(SHOT_RANGE)):
            with self.subTest(range=hexes):
                self.attack(self.kael_ref, self.wolf_ref, shot=True, range=hexes)
                self.assertEqual(self.throw().key, thrown.key)

    def test_a_weapon_thrown_is_a_shot_and_another_action_than_its_blow(self):
        for weapon in ("javelin", "dagger"):
            with self.subTest(weapon=weapon):
                ActionDue.objects.all().delete()
                self.kael_equipped(weapon)
                self.attack(self.kael_ref, self.wolf_ref, range="")
                blow = self.throw(1, 6)
                self.attack(self.kael_ref, self.wolf_ref, range="3")
                shot = self.throw(1, 5)
                self.assertNotEqual(shot.key, blow.key)
                self.attack(self.kael_ref, self.wolf_ref, range="")
                self.assertEqual(self.throw(), blow)
                self.attack(self.kael_ref, self.wolf_ref, range="3")
                self.assertEqual(self.throw(), shot)

    def test_no_two_options_offered_together_are_the_same_one(self):
        for items in (
            ("broadsword", "dagger"),
            ("longbow", "broadsword"),
            ("light_crossbow",),
            ("javelin",),
            (),
        ):
            self.kael_equipped(*items)
            for arc in ARCS:
                for hexes in ("", "1", "3"):
                    self.choose(actor=self.kael_ref)
                    self.choose(actor=self.kael_ref, target=self.wolf_ref)
                    read = self.choose(
                        actor=self.kael_ref,
                        target=self.wolf_ref,
                        arc=arc,
                        range=hexes,
                    )
                    offered = [option.identity for option in read.shown_options]
                    with self.subTest(items=items, arc=arc, range=hexes):
                        self.assertTrue(offered)
                        self.assertEqual(len(set(offered)), len(offered))

    def test_another_weapon_in_the_hand_is_another_action(self):
        self.attack(self.kael_ref, self.wolf_ref)
        blow = self.throw(self.hit(), 1)
        self.kael_equipped("dagger")
        self.assertNotEqual(self.drawn().key, blow.key)
        self.assertEqual(self.totals(self.drawn()), [None])

    def test_an_attribute_changed_on_the_sheet_moves_the_numbers_only(self):
        self.attack(self.kael_ref, self.wolf_ref)
        before = self.throw(self.hit(), 4)
        Character.objects.filter(pk=self.kael.pk).update(strength=F("strength") + 6)
        after = self.drawn()
        self.assertFalse(after.waiting)
        self.assertEqual(self.totals(after), self.totals(before))
        self.assertGreater(after.rows[1].modifier, before.rows[1].modifier)
        self.assertEqual(
            after.loss[0] - before.loss[0],
            after.rows[1].modifier - before.rows[1].modifier,
        )

    def test_a_die_keeps_the_faces_it_was_thrown_with(self):
        self.attack(self.kael_ref, self.wolf_ref)
        self.throw(self.hit(), 4)
        damage = self.drawn().rows[1]
        self.assertEqual((damage.dice, damage.faces), ("2d6", (4, 4)))
        self.assertEqual(damage.total, 8)

    def test_a_second_game_master_is_shown_the_same_dice(self):
        self.chosen()
        before = self.throw(self.hit(), DAMAGE_FACE)
        self.game_master = self.create_dm(username="another-gm")
        self.chosen()
        self.assertEqual(self.throw(), before)

    def test_a_die_the_stat_block_changed_is_thrown_again_alone_and_says_so(self):
        self.chosen()
        hit = self.hit()
        attack, damage = self.throw(hit, 1).rows
        stats = deepcopy(self.wolf.stats)
        for listed in stats[ATTACKS]:
            listed[ATTACK_DAMAGE] = "2d6"
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(stats=stats)
        drawn = self.drawn()
        # The page throws nothing: it shows the roll as still to be made.
        self.assertTrue(drawn.waiting)
        self.assertEqual(self.totals(drawn), [hit, None])
        self.assertEqual((drawn.loss, drawn.lines), ((0, 0), ()))
        self.assertEqual(drawn.rows[1].dice, "2d6")
        reading = self.throw(2)
        self.assertEqual(reading.rows[0].total, attack.total)
        self.assertEqual(reading.rows[1].total, 4)
        self.assertEqual(
            reading.rows[1].replaced,
            words().action_panel.die_replaced.format(was=damage.dice, dice="2d6"),
        )

    def test_one_draw_costs_little(self):
        """The most a draw plays: a miss, whose damage row is found by a
        second playing; between two at the table already."""
        pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        self.chosen()
        self.throw(self.hit() - 1)
        expedition, read = self.fresh(), self.read()
        with CaptureQueriesContext(connection) as asked:
            action_due.reading(expedition, read)
        self.assertLessEqual(len(asked), QUERIES_OF_A_DRAW)


class WhenDiceGoTest(ActionDueTestCase):
    def setUp(self):
        super().setUp()
        self.chosen()
        self.throw(self.hit(), DAMAGE_FACE)

    def test_the_actor_s_go_when_they_act_and_another_s_stay(self):
        self.attack(self.kael_ref, self.wolf_ref)
        self.throw(self.hit() - 1)
        self.attack(self.wolf_ref, self.mira_ref)
        self.throw(self.hit() - 1)
        self.chosen()
        self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        self.assertEqual(
            list(ActionDue.objects.values_list("actor", flat=True)), [self.kael_ref]
        )

    def test_an_undo_brings_none_back_and_the_line_keeps_its_own(self):
        """The same action chosen again is thrown for anew. Nothing is
        hidden: the undone line still says what was thrown."""
        line = self.resolve_now(Named((self.hit(),), (DAMAGE_FACE,)))
        rolls = line.payload[ROLLS]
        self.undo_last()
        self.assertFalse(ActionDue.objects.exists())
        self.chosen()
        self.assertEqual(self.totals(self.drawn()), [None])
        self.assertEqual(self.totals(self.throw(self.hit(), 5)), [self.hit(), 5])
        line.refresh_from_db()
        self.assertEqual(line.payload[ROLLS], rolls)

    def test_they_go_when_the_turn_ends(self):
        begin_next_turn(self.expedition.pk, self.game_master, self.fresh().turn)
        self.assertFalse(ActionDue.objects.exists())

    def test_they_go_when_the_fight_ends(self):
        begin_next_turn(self.expedition.pk, self.game_master, self.fresh().turn)
        self.chosen()
        self.throw(self.hit(), DAMAGE_FACE)
        combat.end_combat(self.expedition.pk, self.game_master)
        self.assertFalse(ActionDue.objects.exists())

    def test_they_go_with_the_actor_or_the_target(self):
        self.attack(self.wolf_ref, self.mira_ref)
        self.throw(self.hit() - 1)
        self.attack(self.mira_ref, self.wolf_ref)
        self.throw(self.hit() - 1)
        services.remove_member(self.expedition.pk, self.game_master, self.kael.pk)
        self.assertEqual(
            set(ActionDue.objects.values_list("actor", "target")),
            {(self.wolf_ref, self.mira_ref), (self.mira_ref, self.wolf_ref)},
        )
        encounters.remove_figure(self.expedition.pk, self.game_master, self.wolf.pk)
        self.assertFalse(ActionDue.objects.exists())
