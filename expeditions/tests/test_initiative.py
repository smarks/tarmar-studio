"""Initiative on the dashboard's combat table (tarmar-studio #427).

The dashboard rolls nothing of its own: the engine's ``TurnRunner
.phase_initiative`` rolls each fighter's die and orders them. These tests
hold what the dashboard keeps and shows to what the engine does with the
same dice, and hold the keeping to the turn, to Undo and to End combat.
"""

import re
from typing import Any

from django.utils.html import escape
from tarmar_engine.engine import TurnRunner
from tarmar_engine.state import BattleState

from battle.profiles import tarmar_engine_profile
from characters.models import Character
from common.rolling import Roller
from expeditions import combat, initiative, undo
from expeditions.combat import figure_ref, member_ref
from expeditions.models import KIND_INITIATIVE_ROLLED, KIND_TURN, Expedition
from expeditions.panels import TURN_PANELS
from expeditions.seating import NotSeated, seat_ref, seated
from expeditions.services import ExpeditionRefusal
from expeditions.wording import words

from .test_combat import TableTestCase
from .test_combat_views import CombatPanelTestCase
from .test_encounter_views import found
from .test_resolve import Named

#: A seed of the site's roller, for the dice both the dashboard and the
#: engine run alone are given.
A_SEED = 427


class InitiativeTestCase(TableTestCase):
    """Kael, Mira and a wolf at the table."""

    def kept(self) -> dict[str, Any]:
        return Expedition.objects.get(pk=self.expedition.pk).initiative

    def order(self) -> list[str]:
        return [entry[initiative.REF] for entry in self.kept()[initiative.ORDER]]

    def totals(self) -> dict[str, int]:
        return {
            entry[initiative.REF]: entry[initiative.TOTAL]
            for entry in self.kept()[initiative.ORDER]
        }

    def roll_now(self, roller: Roller | None = None):
        self.expedition.refresh_from_db()
        return combat.roll_initiative(
            self.expedition.pk, self.game_master, self.expedition.turn, roller=roller
        )

    def the_engine_s_own(self, seed: int) -> tuple[list[str], dict[str, int]]:
        """The order and totals the engine gives the same fighters on the
        same dice, run here with nothing of the dashboard but the seats."""
        figures, refs = [], {}
        for seat in combat.seats_at_the_table(self.expedition):
            try:
                figure = seated(seat, len(figures) + 1)
            except NotSeated:
                continue
            figure.position = (len(figures) * initiative.SPACING, 0)
            refs[figure.combatant_id] = seat_ref(seat)
            figures.append(figure)
        state = BattleState(arena_radius=len(figures) * 10, combatants=figures)
        told: list[dict[str, Any]] = []
        order = TurnRunner(
            state, Roller(seed), told.append, tarmar_engine_profile()
        ).phase_initiative()
        totals = {
            refs[figure.combatant_id]: event["payload"]["total"]
            for figure, event in zip(
                state.active_combatants(),
                [event for event in told if event["event_type"] == "roll"],
                strict=True,
            )
        }
        return [refs[figure.combatant_id] for figure in order], totals


class RolledByTheEngineTest(InitiativeTestCase):
    def test_next_turn_rolls_it_as_the_engine_does_on_the_same_dice(self):
        self.next_turn_with(Roller(A_SEED))
        order, totals = self.the_engine_s_own(A_SEED)
        self.assertEqual(self.order(), order)
        self.assertEqual(self.totals(), totals)
        self.assertEqual(self.kept()[initiative.ROLLED_FOR], 1)
        self.assertEqual(len(order), 3)

    def next_turn_with(self, roller: Roller):
        self.expedition.refresh_from_db()
        return combat.next_turn(
            self.expedition.pk, self.game_master, self.expedition.turn, roller=roller
        )

    def test_the_turn_s_line_comes_first_and_the_initiative_line_after_it(self):
        turn = self.next_turn_with(Named((4,), (2,), (6,)))
        self.assertEqual(turn.kind, KIND_TURN)
        line = self.expedition.events.get(sequence=turn.sequence + 1)
        self.assertEqual(line.kind, KIND_INITIATIVE_ROLLED)
        self.assertTrue(line.undoable)
        rolls = line.payload[initiative.PAYLOAD_ROLLS]
        self.assertEqual([roll["faces"] for roll in rolls], [[4], [2], [6]])
        self.assertEqual(
            {roll["purpose"] for roll in rolls}, {"initiative"}, "the engine's word"
        )
        self.assertEqual(line.payload[initiative.PAYLOAD_BEFORE], {})
        self.assertEqual(line.payload[initiative.PAYLOAD_AFTER], self.kept())
        names = [entry[initiative.NAME] for entry in self.kept()[initiative.ORDER]]
        self.assertEqual(
            line.message,
            words().log.initiative_rolled.format(
                turn=1,
                joined="",
                order=words().combat_panel.initiative_joiner.join(names),
            ),
        )
        # The engine's lines under it: one a roll, and its order; not the
        # line that opens the phase.
        self.assertEqual(len(line.lines), 4)

    def test_each_total_is_the_die_and_the_engine_s_modifier(self):
        """What a fighter adds is the engine's: their DEX step, less what
        their wounds take off a roll."""
        self.next_turn_with(Named((3,), (3,), (3,)))
        for entry in self.kept()[initiative.ORDER]:
            with self.subTest(fighter=entry[initiative.NAME]):
                self.assertEqual(entry[initiative.FACE], 3)
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue - 1
        )
        self.next_turn_with(Named((3,), (3,), (3,)))
        kael = combat.seats_at_the_table(self.expedition)[0]
        figure = seated(kael, 1)
        penalty = tarmar_engine_profile().reactions.injury_penalty(figure)
        self.assertGreater(penalty, 0, "Kael is hurt enough to roll worse")
        self.assertEqual(
            self.totals()[member_ref(self.kael.pk)], 3 + figure.dex_bonus - penalty
        )

    def test_a_tie_goes_to_the_higher_adj_dex_and_then_to_the_party_s_order(self):
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            dexterity=12
        )
        # Everyone throws the same face; Kael and Mira tie on everything and
        # stand in the roster's order, Kael added first.
        self.next_turn_with(Named((1,), (1,), (1,)))
        order = self.order()
        self.assertLess(
            order.index(member_ref(self.kael.pk)), order.index(member_ref(self.mira.pk))
        )
        self.assertEqual(self.order(), self.the_engine_s_own_on_faces(1))

    def the_engine_s_own_on_faces(self, face: int) -> list[str]:
        figures, refs = [], {}
        for seat in combat.seats_at_the_table(self.expedition):
            figure = seated(seat, len(figures) + 1)
            figure.position = (len(figures) * initiative.SPACING, 0)
            refs[figure.combatant_id] = seat_ref(seat)
            figures.append(figure)
        state = BattleState(arena_radius=40, combatants=figures)
        order = TurnRunner(
            state,
            Named(*[(face,)] * len(figures)),
            lambda event: None,
            tarmar_engine_profile(),
        ).phase_initiative()
        return [refs[figure.combatant_id] for figure in order]

    def test_only_those_who_can_act_roll(self):
        """The dead and the unconscious do not, by the engine's rule; nor
        does a figure whose character cannot be seated."""
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.roll_now(Named((5,)))
        self.assertEqual(self.order(), [member_ref(self.kael.pk)])

    def test_with_nobody_able_to_act_nothing_is_rolled_and_it_says_why(self):
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            is_alive=False, death_cause="a fall"
        )
        self.wolf.is_dead = True
        self.wolf.save(update_fields=["is_dead"])
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll_now()
        self.assertEqual(str(refused.exception), words().refusals.initiative_nobody)
        self.assertEqual(self.kept(), {})
        # Next turn begins the turn and writes no initiative line.
        turn = combat.next_turn(self.expedition.pk, self.game_master, 0)
        self.assertEqual(self.kinds()[-1], KIND_TURN)
        self.assertEqual(turn.kind, KIND_TURN)


class KeptForTheTurnTest(InitiativeTestCase):
    def test_it_belongs_to_the_turn_it_was_rolled_for(self):
        self.roll_now(Named((1,), (2,), (3,)))
        self.expedition.refresh_from_db()
        self.assertIsNotNone(initiative.of_turn(self.expedition))
        Expedition.objects.filter(pk=self.expedition.pk).update(turn=4)
        self.expedition.refresh_from_db()
        self.assertIsNone(initiative.of_turn(self.expedition))
        self.assertFalse(combat.combat_table(self.expedition).initiative.rolled)

    def test_each_turn_begun_rolls_it_again(self):
        self.roll_now(Named((1,), (1,), (1,)))
        combat.next_turn(
            self.expedition.pk, self.game_master, 0, roller=Named((6,), (5,), (4,))
        )
        self.assertEqual(self.kept()[initiative.ROLLED_FOR], 1)
        self.assertEqual(
            {entry[initiative.FACE] for entry in self.kept()[initiative.ORDER]},
            {6, 5, 4},
        )

    def test_a_second_press_rolls_nothing_and_says_it_is_rolled(self):
        self.roll_now(Named((1,), (2,), (3,)))
        kept = self.kept()
        kinds = self.kinds()
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll_now()
        self.assertEqual(
            str(refused.exception),
            words().refusals.initiative_already_rolled.format(turn=0),
        )
        self.assertEqual((self.kept(), self.kinds()), (kept, kinds))

    def test_a_press_from_a_page_the_turn_has_left_behind_rolls_nothing(self):
        combat.next_turn(
            self.expedition.pk, self.game_master, 0, roller=Named(*[(1,)] * 3)
        )
        undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        refusals = words().refusals
        for stale, refusal in (
            (0, refusals.initiative_turn_moved_on.format(turn=1)),
            (True, refusals.initiative_turn_moved_on.format(turn=1)),
            (None, refusals.nothing_seen),
        ):
            with (
                self.subTest(seen=stale),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                combat.roll_initiative(self.expedition.pk, self.game_master, stale)
            self.assertEqual(str(refused.exception), refusal)
        self.expedition.refresh_from_db()
        self.assertIsNone(initiative.of_turn(self.expedition))

    def test_end_combat_lets_it_go(self):
        self.roll_now(Named((1,), (2,), (3,)))
        # Nobody seated and no turn counted: the roll alone is a fight to end.
        self.assertIsNotNone(combat.end_combat(self.expedition.pk, self.game_master))
        self.assertEqual(self.kept(), {})
        self.assertIsNone(combat.end_combat(self.expedition.pk, self.game_master))


class JoinedSinceTest(InitiativeTestCase):
    def test_those_who_joined_roll_and_the_rest_keep_what_they_rolled(self):
        self.roll_now(Named((2,), (5,), (3,)))
        before = {
            entry[initiative.REF]: entry for entry in self.kept()[initiative.ORDER]
        }
        # Kael is hurt since he rolled, so he would add less now: what he
        # rolled for the turn stands all the same.
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.fatigue - 1
        )
        (newcomer,) = self.stand()
        self.expedition.refresh_from_db()
        self.assertEqual(
            combat.combat_table(self.expedition).initiative.joined,
            (newcomer.display_name,),
        )
        line = self.roll_now(Named((6,)))
        after = {
            entry[initiative.REF]: entry for entry in self.kept()[initiative.ORDER]
        }
        for ref, entry in before.items():
            with self.subTest(fighter=entry[initiative.NAME]):
                self.assertEqual(after[ref], entry)
        self.assertEqual(after[figure_ref(newcomer.pk)][initiative.FACE], 6)
        self.assertEqual(
            [roll["faces"] for roll in line.payload[initiative.PAYLOAD_ROLLS]], [[6]]
        )
        self.assertIn(
            words().log.initiative_joined.format(names=newcomer.display_name),
            line.message,
        )
        # One roll line, for the newcomer, and the order.
        self.assertEqual(len(line.lines), 2)
        # The order is the engine's: highest total first.
        totals = [after[ref][initiative.TOTAL] for ref in self.order()]
        self.assertEqual(totals, sorted(totals, reverse=True))
        self.expedition.refresh_from_db()
        self.assertEqual(combat.combat_table(self.expedition).initiative.joined, ())

    def test_with_nobody_new_the_press_rolls_nothing(self):
        self.roll_now(Named((2,), (5,), (3,)))
        (newcomer,) = self.stand()
        newcomer.is_dead = True
        newcomer.save(update_fields=["is_dead"])
        with self.assertRaises(ExpeditionRefusal):
            self.roll_now()


class UndoTest(InitiativeTestCase):
    def test_undo_puts_back_what_was_there_and_the_roll_is_offered_again(self):
        self.roll_now(Named((1,), (2,), (3,)))
        offered, _why = undo.next_undo(self.expedition)
        assert offered is not None
        self.assertEqual(offered.kind, KIND_INITIATIVE_ROLLED)
        undo.undo(self.expedition.pk, self.game_master, offered.sequence)
        self.assertEqual(self.kept(), {})
        self.roll_now(Named((4,), (4,), (4,)))
        self.assertEqual(self.kept()[initiative.ROLLED_FOR], 0)

    def test_undo_of_a_turn_s_roll_leaves_that_turn_with_none(self):
        self.roll_now(Named((1,), (2,), (3,)))
        first = self.kept()
        combat.next_turn(
            self.expedition.pk, self.game_master, 0, roller=Named(*[(6,)] * 3)
        )
        self.undo_the_turn_s_initiative()
        # What was kept before: turn 0's, which is no roll for turn 1.
        self.assertEqual(self.kept(), first)
        self.expedition.refresh_from_db()
        self.assertIsNone(initiative.of_turn(self.expedition))

    def test_once_a_later_turn_has_begun_the_roll_stands_and_is_set_aside(self):
        self.roll_now(Named((1,), (2,), (3,)))
        combat.next_turn(
            self.expedition.pk, self.game_master, 0, roller=Named(*[(6,)] * 3)
        )
        self.undo_the_turn_s_initiative()
        offered, _why = undo.next_undo(self.expedition)
        assert offered is not None
        self.assertEqual(offered.kind, KIND_INITIATIVE_ROLLED)
        with self.assertRaises(undo.SetAside) as refused:
            undo.undo(self.expedition.pk, self.game_master, offered.sequence)
        self.assertEqual(
            str(refused.exception),
            words().refusals.undo_initiative_turn_passed.format(turn=0),
        )
        offered.refresh_from_db()
        self.assertFalse(offered.undoable)

    def test_an_initiative_changed_since_is_left_and_the_line_set_aside(self):
        self.roll_now(Named((1,), (2,), (3,)))
        Expedition.objects.filter(pk=self.expedition.pk).update(initiative={})
        with self.assertRaises(undo.SetAside) as refused:
            undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)


class ThePanelTest(CombatPanelTestCase):
    def strip(self, panel: str | None = None) -> str:
        return found(
            r'<div class="expedition-initiative".*?(?=<div class="expedition-combat-sides")',
            panel if panel is not None else self.panel(),
        )

    def test_with_none_rolled_it_says_so_and_offers_the_roll(self):
        strip = self.strip()
        self.assertIn(
            escape(words().combat_panel.initiative_none.format(turn=0)), strip
        )
        self.assertIn(f'action="{self.url("roll_initiative")}"', strip)
        self.assertIn('name="turn" value="0"', strip)

    def test_with_nobody_able_to_act_there_is_no_button_and_it_says_why(self):
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            is_alive=False, death_cause="a fall"
        )
        self.wolf.is_dead = True
        self.wolf.save(update_fields=["is_dead"])
        strip = self.strip()
        self.assertNotIn(self.url("roll_initiative"), strip)
        self.assertIn(escape(words().refusals.initiative_nobody), strip)

    def test_once_rolled_the_order_is_listed_with_each_total(self):
        response = self.post_json(self.url("roll_initiative"), {"turn": "0"})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), TURN_PANELS)
        self.expedition.refresh_from_db()
        strip = self.strip(answer["panels"]["combat"])
        self.assertNotIn(self.url("roll_initiative"), strip)
        listed = [
            (ref, int(total))
            for ref, total in re.findall(
                r'data-initiative-ref="([^"]+)" data-initiative-total="(-?\d+)"', strip
            )
        ]
        self.assertEqual(
            listed,
            [
                (entry[initiative.REF], entry[initiative.TOTAL])
                for entry in self.expedition.initiative[initiative.ORDER]
            ],
        )

    def test_one_who_joined_since_is_named_and_offered_the_roll(self):
        self.post_json(self.url("roll_initiative"), {"turn": "0"})
        (newcomer,) = self.stand()
        strip = self.strip()
        self.assertIn(
            escape(
                words().combat_panel.initiative_not_rolled.format(
                    names=newcomer.display_name
                )
            ),
            strip,
        )
        self.assertIn(f'action="{self.url("roll_initiative")}"', strip)
