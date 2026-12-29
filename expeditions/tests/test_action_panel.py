"""The Action Resolution panel's rows, words and boxes in each of its states
(:mod:`expeditions.action_view`), and the option that stays chosen under it
(issue #594). What the dice are and do is test_action_due's."""

from dataclasses import replace
from unittest import mock

import tarmar_rules
from django.utils.html import escape

from battle.roll_lines import DAMAGE_PURPOSE
from battle.roll_outcomes import ATTACK_PURPOSE
from expeditions import action_due, action_view, combat, log_entries, workbench
from expeditions.action_due import DieRow
from expeditions.action_view import BAD, GOOD, PLAIN, ActionPanel
from expeditions.combat import CONFIRM_PURPOSE
from expeditions.dice import HeldDie, SlotDie
from expeditions.models import (
    ARC_FRONT,
    ARC_REAR,
    ARC_SIDE,
    ActionDue,
    ExpeditionFigure,
)
from expeditions.seating import DEFENDING, DODGING, WEAPON, seated, weapon_kept
from expeditions.wording import words

from .helpers import action_shown, pair
from .test_action_due import SHOT_RANGE, ActionDueTestCase
from .test_damage_set import STAND_IN_PURPOSE, a_craft_standing
from .test_workbench_resolve import DAMAGE_FACE


class ActionPanelTestCase(ActionDueTestCase):
    def panel(self) -> ActionPanel:
        """The panel as a page just drawn shows it."""
        return action_view.panel_of(self.fresh(), self.read())

    def verdicts(self, panel: ActionPanel) -> list[tuple[str, str]]:
        return [(row.verdict, row.tone) for row in panel.rows]

    def titles(self, panel: ActionPanel) -> list[str]:
        return [row.title for row in panel.rows]

    def beside_the_points(self, panel: ActionPanel) -> list[str]:
        return [row.slot for row in panel.rows if row.has_points]


class EachStateTest(ActionPanelTestCase):
    def test_a_hit_names_what_it_needs_and_puts_the_points_by_the_damage(self):
        self.chosen()
        reading = self.throw(self.hit(), DAMAGE_FACE)
        panel, said = self.panel(), words().action_panel
        self.assertEqual(self.titles(panel), [said.attack_title, said.damage_title])
        attack, damage = panel.rows
        self.assertEqual(
            attack.needs, said.attack_needs.format(face=self.hit(), highest=20)
        )
        self.assertEqual(self.verdicts(panel), [(words().roll.hit, GOOD), ("", PLAIN)])
        self.assertIn(reading.rows[1].dice, damage.needs)
        self.assertEqual(self.beside_the_points(panel), [damage.slot])
        assert panel.points is not None
        self.assertEqual((panel.points.fatigue, panel.points.body), reading.loss)
        self.assertFalse(panel.points.is_off or panel.points_apart or panel.waits)
        self.assertEqual(panel.points.by_dice, "")
        # The rows say it all: none of the engine's lines is said again.
        self.assertEqual(panel.effects, ())
        self.assertEqual(panel.why_not, "")

    def test_armour_is_said_once_with_the_first_damage(self):
        """The wolf has no hide to stop a blow: one is stood in."""
        self.attack(self.kael_ref, self.wolf_ref)
        self.throw(20, 1, DAMAGE_FACE, DAMAGE_FACE)
        read = self.read()
        assert read.exchange is not None and read.exchange.blow
        dice, modifier, _stops = read.exchange.blow
        armoured = replace(
            read, exchange=replace(read.exchange, blow=(dice, modifier, 3))
        )
        first, second = (
            row
            for row in action_view.panel_of(self.fresh(), armoured).rows
            if "damage" in row.slot
        )
        said = words().action_panel
        self.assertTrue(
            first.needs.endswith(said.damage_less_armour.format(dice="", stops=3))
        )
        self.assertTrue(second.needs.endswith(said.more_damage.format(dice="")))

    def test_a_miss_keeps_its_damage_in_its_place_gray(self):
        self.chosen()
        self.throw(self.hit() - 1)
        panel, said = self.panel(), words().action_panel
        attack, damage = panel.rows
        self.assertEqual((attack.verdict, attack.tone), (words().roll.miss, BAD))
        self.assertEqual(
            (damage.title, damage.needs), (said.damage_title, said.no_damage)
        )
        self.assertEqual((attack.is_off, damage.is_off), (False, True))
        self.assertEqual(self.beside_the_points(panel), [damage.slot])
        assert panel.points is not None
        self.assertTrue(panel.points.is_off)

    def test_a_critical_says_what_its_second_roll_is_for_and_came_to(self):
        self.chosen()
        hit = self.hit()
        self.throw(20, hit, DAMAGE_FACE, DAMAGE_FACE, DAMAGE_FACE)
        panel, said = self.panel(), words().action_panel
        self.assertEqual(
            self.titles(panel),
            [
                said.attack_title,
                said.confirm_title,
                said.damage_title,
                said.second_damage_title,
                said.third_damage_title,
            ],
        )
        self.assertEqual(
            panel.rows[1].needs, said.confirm_needs.format(face=hit, highest=20)
        )
        self.assertEqual(
            self.verdicts(panel)[:2],
            [(words().roll.critical, GOOD), (said.severe, GOOD)],
        )
        self.assertEqual(self.beside_the_points(panel), ["1-damage-3"])
        self.show("1-confirm-1", hit - 1)
        self.assertEqual(self.verdicts(self.panel())[1], (said.not_severe, PLAIN))

    def test_a_weapon_s_name_keeps_its_brackets_when_it_is_dropped(self):
        self.attack(self.kael_ref, self.wolf_ref)
        pairing = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        weapon = seated(pairing.attacker, combat.ATTACKER_ID).weapon
        named = replace(weapon, name="Broadsword (notched)")
        pairing.attacker.table_state = {WEAPON: weapon_kept(named)}
        pairing.attacker.save()
        for face in range(1, 7):
            self.throw(1, face)
            effects = self.panel().effects
            if any("notched" in line for line in effects):
                break
            ActionDue.objects.all().delete()
        self.assertTrue(
            any("Broadsword (notched)" in line for line in effects), effects
        )

    def test_a_severe_critical_and_a_second_shot_are_said_without_the_asides(self):
        """The engine's asides: who settles the bleeding, and the DEX a second
        shot needs. A name of the table's own keeps its brackets."""
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            display_name="Fang (the old one)"
        )
        self.two_shots()
        hit = self.hit()
        reading = self.throw(20, hit, 1, 1, 1, 2)
        asides = [line for line in reading.lines if "adjDEX" in line]
        asides += [line for line in reading.lines if "severe critical;" in line]
        self.assertEqual(len(asides), 2)
        effects = self.panel().effects
        self.assertIn("Fang (the old one) is bleeding", effects)
        self.assertIn("Kael looses a second shot this turn", effects)
        self.assertFalse([line for line in effects if "adjDEX" in line])
        # Who settles it is said once, in the page's words, and last.
        said = words().workbench.bleeding_to_settle
        self.assertEqual((effects.count(said), effects[-1]), (1, said))

    def test_who_settles_a_bleeding_is_said_until_the_next_action(self):
        """On the panel before it is accepted, and under the action last
        resolved after: once in each."""
        self.chosen()
        self.throw(20, self.hit(), 1, 1, 1)
        self.assert_said_of_the_bleeding(1)

    def test_nothing_is_said_of_bleeding_where_nobody_bleeds(self):
        self.chosen()
        self.throw(self.hit(), 1)
        self.assert_said_of_the_bleeding(0)

    def assert_said_of_the_bleeding(self, times: int) -> None:
        said = words().workbench.bleeding_to_settle
        self.login_as(self.game_master)
        self.assertEqual(self.panel().effects.count(said), times)
        self.assertEqual(self.times_said(said), times)
        shown = self.drawn()
        action_due.accept(
            self.expedition.pk, self.game_master, action_shown(self.read(), shown), {}
        )
        last = self.read().last_blow
        assert last is not None
        self.assertEqual(last.note, said if times else "")
        self.assertEqual(self.times_said(said), times)

    def times_said(self, sentence: str) -> int:
        page = self.client.get(self.url("dashboard")).content.decode()
        return page.count(escape(sentence))

    def test_the_highest_face_is_a_critical_for_a_blow_a_shot_and_bare_hands(self):
        """What the panel says of every attack (``attack_needs``). The engine
        rolls them all in one place, by the rules' one number."""

        def bare_hands() -> None:
            self.kael_equipped()
            self.attack(self.kael_ref, self.wolf_ref, range="")

        for attack, after in (
            (self.chosen, ()),
            (self.two_shots, (2,)),
            (bare_hands, ()),
        ):
            with self.subTest(attack=attack.__name__):
                attack()
                self.throw(tarmar_rules.DIE_FACES, 1, 1, 1, *after)
                self.assertEqual(
                    self.verdicts(self.panel())[0], (words().roll.critical, GOOD)
                )

    def test_what_is_added_to_the_dice_is_said_apart_from_them(self):
        """The box takes the dice alone."""
        said = words().action_panel
        row = DieRow(
            slot="1-damage-1",
            attack=1,
            kind=DAMAGE_PURPOSE,
            place=1,
            dice="2d6",
            minimum=2,
            maximum=12,
            modifier=0,
            target_number=None,
        )
        for modifier, dice in (
            (0, "2d6"),
            (2, said.dice_then_added.format(dice="2d6", modifier=2)),
            (-1, said.dice_then_taken_off.format(dice="2d6", modifier=1)),
        ):
            with self.subTest(modifier=modifier):
                rolled = replace(row, modifier=modifier)
                self.assertEqual(
                    action_view._needs(rolled, 0), said.throws.format(dice=dice)
                )
                self.assertEqual(
                    action_view._needs(rolled, 3),
                    said.damage_less_armour.format(dice=dice, stops=3),
                )

    def test_a_roll_of_no_kind_of_its_own_says_which_way_it_must_go(self):
        """No action here rolls one yet: the words are held to all the same."""
        said = words().action_panel
        row = DieRow(
            slot="1-aim-1",
            attack=1,
            kind="aim",
            place=1,
            dice="3d6",
            minimum=3,
            maximum=18,
            modifier=0,
            target_number=11,
        )
        for roll_under, needs in (
            (False, said.other_needs),
            (True, said.other_needs_or_less),
        ):
            with self.subTest(roll_under=roll_under):
                self.assertEqual(
                    action_view._needs(replace(row, roll_under=roll_under), 0),
                    needs.format(dice="3d6", target=11),
                )
        self.assertNotEqual(said.other_needs, said.other_needs_or_less)

    def test_what_the_action_costs_its_own_actor_is_a_line_of_its_own(self):
        """No attack here costs its attacker anything today."""
        self.chosen()
        reading = self.throw(self.hit(), DAMAGE_FACE)
        read = self.read()
        self.assertEqual(self.panel().effects, ())
        with mock.patch.object(
            action_due, "reading", return_value=replace(reading, attacker_loss=(2, 1))
        ):
            effects = self.panel().effects
        assert read.actor_box is not None
        self.assertEqual(
            effects,
            (
                words().workbench.outcome_would_take.format(
                    name=read.actor_box.card.name, fatigue=2, body=1
                ),
            ),
        )

    def test_only_the_engine_s_asides_are_cut_and_never_a_part_of_a_name(self):
        names = {"Fang (the old one)", "Sword (rusty)", "Kael", "Pike (long) (bent)"}
        for line, said in (
            ("Kael is hit (stops 2)", "Kael is hit"),
            ("Fang (the old one) is bleeding (GM)", "Fang (the old one) is bleeding"),
            (
                "Kael drops the Sword (rusty) (fumble 3)",
                "Kael drops the Sword (rusty)",
            ),
            ("Kael drops the Pike (long) (bent)", "Kael drops the Pike (long) (bent)"),
            (
                "Kael falls (struck by Fang (the old one) twice) hard",
                "Kael falls hard",
            ),
        ):
            with self.subTest(line=line):
                self.assertEqual(log_entries.plainly(line, names), said)
        self.assertEqual(log_entries.plainly("One (two) three", ()), "One three")

    def test_a_roll_with_no_number_to_beat_is_named_all_the_same(self):
        """Whatever the engine calls it, and whatever it says came of it."""
        for kind in (ATTACK_PURPOSE, CONFIRM_PURPOSE):
            with self.subTest(kind=kind):
                row = DieRow(
                    slot=f"1-{kind}-1",
                    attack=1,
                    kind=kind,
                    place=1,
                    dice="1d20",
                    minimum=1,
                    maximum=20,
                    modifier=0,
                    target_number=None,
                    total=7,
                    outcome="hit",
                )
                self.assertEqual(
                    action_view._needs(row, 0),
                    words().action_panel.throws.format(dice="1d20"),
                )
                self.assertEqual(action_view._verdict(row)[0], words().roll.hit)

    def test_where_only_the_highest_hits_it_says_so(self):
        self.attack(self.wolf_ref, self.kael_ref, modifier="-20")
        self.throw(20, 1, DAMAGE_FACE, DAMAGE_FACE)
        said = words().action_panel
        attack, confirm, *_damage = self.panel().rows
        self.assertEqual(attack.needs, said.attack_needs_highest.format(highest=20))
        self.assertEqual(confirm.needs, said.confirm_needs_highest.format(highest=20))

    def test_a_fumble_has_its_roll_before_the_gray_damage_and_says_what_it_does(self):
        self.chosen()
        reading = self.throw(1, 6)
        panel = self.panel()
        self.assertEqual(
            [(row.slot, row.is_off) for row in panel.rows],
            [("1-attack-1", False), ("1-fumble-1", False), ("1-damage-1", True)],
        )
        self.assertEqual(self.verdicts(panel)[0], (words().roll.fumble, BAD))
        effect = panel.effects[0]
        # The engine's line without what it adds in brackets, which the log
        # keeps.
        self.assertNotIn("(", effect)
        self.assertTrue(any(line.startswith(effect) for line in reading.lines))
        self.assertNotIn(effect, reading.lines)

    def test_two_shots_share_one_pair_of_points_under_their_rows(self):
        self.two_shots()
        hit = self.hit()
        reading = self.throw(hit, 1, 2)
        panel, said = self.panel(), words().action_panel
        self.assertEqual(
            self.titles(panel),
            [
                said.attack_title,
                said.damage_title,
                said.second_shot_title.format(title=said.attack_title),
                said.second_shot_title.format(title=said.damage_title),
            ],
        )
        self.assertEqual(
            [row.is_off for row in panel.rows], [False, False, False, True]
        )
        self.assertTrue(panel.points_apart)
        self.assertEqual(self.beside_the_points(panel), [])
        assert panel.points is not None
        self.assertFalse(panel.points.is_off)
        self.assertEqual((panel.points.fatigue, panel.points.body), reading.loss)

    def test_a_roll_made_before_the_attack_is_no_second_shot(self):
        """The points stay beside the damage."""
        self.chosen()
        reading = self.throw(self.hit(), DAMAGE_FACE)
        attack = reading.rows[0]
        before = replace(
            attack, slot="0-aim-1", attack=0, kind="aim", target_number=None
        )
        with mock.patch.object(
            action_due,
            "reading",
            return_value=replace(reading, rows=(before, *reading.rows)),
        ):
            panel = self.panel()
        self.assertEqual(len(panel.rows), 3)
        self.assertFalse(panel.points_apart)
        self.assertEqual(self.beside_the_points(panel), ["1-damage-1"])

    def test_any_other_roll_is_a_row_named_for_what_it_is(self):
        self.chosen()
        with a_craft_standing():
            self.throw(self.hit(), DAMAGE_FACE, 4)
            last = self.panel().rows[-1]
        said = words().action_panel
        self.assertEqual(
            last.title.lower(),
            said.other_title.format(purpose=STAND_IN_PURPOSE).lower(),
        )
        self.assertEqual((last.total, last.minimum, last.maximum), (4, 1, 10))
        self.assertIn("1d10", last.needs)

    def test_an_action_with_no_dice_has_no_rows_and_no_points(self):
        self.own_action()
        panel = self.panel()
        self.assertEqual((panel.rows, panel.points, panel.waits), ((), None, False))
        self.assertEqual(panel.effects, ())
        assert panel.reading is not None
        self.assertTrue(panel.reading.lines)
        self.assertFalse(panel.owes_a_die)

    def test_before_the_choices_it_keeps_its_place_gray_and_says_what_is_next(self):
        self.choose(actor=self.wolf_ref)
        panel = self.panel()
        self.assertTrue(panel.waits)
        self.assertNotEqual(panel.why_not, "")
        self.assertEqual(
            [(row.slot, row.is_off) for row in panel.rows],
            [(ATTACK_PURPOSE, True), (DAMAGE_PURPOSE, True)],
        )
        assert panel.points is not None
        self.assertTrue(panel.points.is_off)
        self.assertEqual((panel.points.fatigue, panel.points.body), (None, None))
        self.assertIsNone(panel.reading)

    def test_an_actor_who_is_down_has_a_gray_panel_and_the_reason(self):
        self.chosen()
        self.throw(self.hit(), DAMAGE_FACE)
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            fatigue_damage=self.wolf.fatigue_maximum
        )
        panel = self.panel()
        self.assertNotEqual(panel.why_not, "")
        self.assertEqual((panel.waits, panel.reading), (True, None))

    def test_a_die_not_thrown_is_owed_and_no_points_are_shown(self):
        """A choice completed by something other than a press on the
        workbench."""
        self.chosen()
        panel = self.panel()
        self.assertTrue(panel.owes_a_die)
        self.assertEqual([row.total for row in panel.rows], [None])
        self.assertIsNone(panel.points)
        self.assertEqual(
            action_view.outcome_said(panel.reading), words().action_panel.still_to_roll
        )

    def test_no_points_are_shown_while_the_damage_is_owed(self):
        self.chosen()
        self.throw(self.hit() - 1)
        due = ActionDue.objects.get()
        attack = SlotDie.read(due.rolls["1-attack-1"])
        due.rolls["1-attack-1"] = replace(attack, die=HeldDie(self.hit())).kept()
        due.save()
        panel = self.panel()
        self.assertTrue(panel.owes_a_die)
        self.assertEqual([row.total for row in panel.rows], [self.hit(), None])
        self.assertIsNone(panel.points)

    def test_points_set_by_hand_say_what_the_dice_give(self):
        self.chosen()
        reading = self.throw(self.hit(), DAMAGE_FACE)
        read = self.read()
        action_due.change(
            self.expedition.pk,
            self.game_master,
            action_due.Shown(read.mark, reading.key, reading.revision, reading.result),
            {},
            (1, 2),
        )
        panel = self.panel()
        assert panel.points is not None
        self.assertEqual((panel.points.fatigue, panel.points.body), (1, 2))
        self.assertEqual(
            panel.points.by_dice,
            words().action_panel.by_dice.format(
                fatigue=reading.loss[0], body=reading.loss[1]
            ),
        )

    def test_what_is_read_out_is_each_roll_and_the_points(self):
        self.chosen()
        reading = self.throw(self.hit(), DAMAGE_FACE)
        said = words().action_panel
        self.assertEqual(
            action_view.outcome_said(reading),
            " ".join(
                (
                    said.row_said.format(
                        title=said.attack_title,
                        total=self.hit(),
                        verdict=words().roll.hit,
                    ),
                    said.row_said_plain.format(
                        title=said.damage_title, total=DAMAGE_FACE
                    ),
                    said.loss_said.format(
                        fatigue=reading.loss[0], body=reading.loss[1]
                    ),
                )
            ),
        )
        self.assertEqual(action_view.outcome_said(None), "")


class TheOptionStaysChosenTest(ActionPanelTestCase):
    """The side and the range letter the options afresh: the one chosen is
    found again by what it is."""

    def chosen_now(self) -> tuple[str, str]:
        read = self.read()
        return read.option_identity, read.response

    def change(self, **facts: str) -> workbench.WorkbenchReading:
        """Send the form as the page would, one fact changed."""
        read = self.read()
        return self.choose(
            **{
                "actor": read.actor,
                "target": read.target,
                "letter": read.letter,
                "response": read.response,
                **facts,
            }
        )

    def test_a_blow_and_its_response_stay_from_every_side(self):
        self.attack(self.kael_ref, self.wolf_ref)
        self.change(response=DEFENDING)
        before = self.chosen_now()
        self.assertTrue(all(before))
        letters = set()
        for arc in (ARC_SIDE, ARC_REAR, ARC_FRONT):
            with self.subTest(arc=arc):
                letters.add(self.change(arc=arc).letter)
                self.assertEqual(self.chosen_now(), before)

    def test_a_shot_and_its_response_stay_at_another_range(self):
        self.two_shots()
        before = self.chosen_now()
        self.assertTrue(all(before))
        self.change(range=str(SHOT_RANGE + 2))
        self.assertEqual(self.chosen_now(), before)

    def test_a_shot_stays_and_a_response_no_longer_offered_is_let_go(self):
        """The wolf may dodge a shot from afar, and not one from beside it."""
        self.two_shots()
        self.change(response=DODGING)
        shot, response = self.chosen_now()
        self.assertEqual(response, DODGING)
        read = self.change(range="")
        self.assertNotIn(DODGING, [one.value for one in read.shown_responses])
        self.assertEqual(self.chosen_now(), (shot, ""))
        self.assertEqual(self.draft().response, "")

    def test_a_blow_is_let_go_with_its_response_once_out_of_reach(self):
        self.attack(self.kael_ref, self.wolf_ref)
        read = self.change(range=str(SHOT_RANGE))
        self.assertEqual((read.letter, read.response), ("", ""))
        self.assertEqual(self.draft().response, "")
        self.assertTrue(self.panel().waits)
