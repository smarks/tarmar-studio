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
from expeditions import combat, due, initiative, services, undo
from expeditions import days as day_count
from expeditions.combat import figure_ref, member_ref
from expeditions.models import (
    KIND_INITIATIVE_ROLLED,
    KIND_INITIATIVE_SET,
    KIND_TURN,
    Expedition,
)
from expeditions.panels import TURN_PANELS
from expeditions.seating import NotSeated, seat_ref, seated
from expeditions.services import ExpeditionRefusal, Unchanged
from expeditions.wording import words

from .helpers import begin_next_turn, keeping_nothing
from .test_combat import TableTestCase
from .test_combat_views import CombatPanelTestCase
from .test_encounter_views import found
from .test_refine import form_fields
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
        return self.roll_initiative_as_shown(roller)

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
    def test_a_turn_s_is_rolled_as_the_engine_does_on_the_same_dice(self):
        self.next_turn_with(Roller(A_SEED))
        order, totals = self.the_engine_s_own(A_SEED)
        self.assertEqual(self.order(), order)
        self.assertEqual(self.totals(), totals)
        self.assertEqual(self.kept()[initiative.ROLLED_FOR], 1)
        self.assertEqual(len(order), 3)

    def next_turn_with(self, roller: Roller):
        """Next turn, then every roll for initiative it asks for accepted."""
        turn = self.next_turn()
        self.roll_now(roller)
        return turn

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
        # The engine's lines under it: one a roll; not the line that opens
        # the phase, nor its order, which the line itself gives (#521).
        self.assertEqual(len(line.lines), 3)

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
        """The dead and the unconscious do not, by the engine's rule."""
        Character.objects.filter(pk=self.mira.pk).update(
            is_alive=False, death_cause="a fall"
        )
        self.roll_now(Named((5,), (2,)))
        self.assertEqual(
            set(self.order()), {member_ref(self.kael.pk), figure_ref(self.wolf.pk)}
        )

    def test_with_no_fight_to_order_nothing_is_rolled_and_it_says_why(self):
        """One of the party and one set against them, each able to act, or
        there is nothing to order."""
        refusals = words().refusals
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        self.assertEqual(
            combat.combat_table(self.expedition).initiative.why_not,
            refusals.initiative_no_foe,
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll_now()
        self.assertEqual(str(refused.exception), refusals.initiative_no_foe)
        self.assertEqual(self.kept(), {})
        # Next turn begins the turn and writes no initiative line.
        turn = begin_next_turn(self.expedition.pk, self.game_master, 0)
        self.assertEqual(self.kinds()[-1], KIND_TURN)
        self.assertEqual(turn.kind, KIND_TURN)
        # The other side: the party all down, the wolf up again.
        self.wolf.fatigue_damage = 0
        self.wolf.save(update_fields=["fatigue_damage"])
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            is_alive=False, death_cause="a fall"
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll_now()
        self.assertEqual(str(refused.exception), refusals.initiative_no_party)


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
        self.next_turn()
        self.roll_now(Named((6,), (5,), (4,)))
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

    def test_a_press_from_a_page_the_turn_has_left_behind_keeps_nothing(self):
        stale = list(self.initiative_shown().values())
        self.next_turn()
        self.assert_a_stale_page_is_refused(stale)
        self.expedition.refresh_from_db()
        self.assertIsNone(initiative.of_turn(self.expedition))

    def test_a_press_showing_other_fighters_than_the_table_holds_keeps_nothing(self):
        """A page drawn before a figure stood shows fewer than owe a roll:
        none of its rolls is taken, and it says the table moved on."""
        stale = list(self.initiative_shown().values())
        self.stand()
        self.assert_a_stale_page_is_refused(stale)
        self.assertEqual(self.kept(), {})

    def assert_a_stale_page_is_refused(self, stale: list[due.RollShown]) -> None:
        """Accept all pressed on a page that shows other rolls than are owed
        now."""
        self.assertEqual(len(stale), 3)
        with self.assertRaises(ExpeditionRefusal) as refused:
            due.accept_all_initiative(self.expedition.pk, self.game_master, stale)
        self.assertEqual(
            str(refused.exception), words().refusals.initiative_fighters_moved_on
        )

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
        # One roll line, for the newcomer; the order is the line's own.
        self.assertEqual(len(line.lines), 1)
        # The order is the engine's: highest total first.
        totals = [after[ref][initiative.TOTAL] for ref in self.order()]
        self.assertEqual(totals, sorted(totals, reverse=True))
        self.expedition.refresh_from_db()
        self.assertEqual(combat.combat_table(self.expedition).initiative.joined, ())

    def test_one_fallen_since_keeps_their_entry_when_those_who_joined_roll(self):
        """Rolling for a newcomer orders only those who can act, as the
        engine does, but keeps the entry of one who rolled and fell since,
        after everyone who moves: struck through in the strip, left out of
        the line's order, and read as rolled, not joined, once revived."""
        self.roll_now(Named((2,), (5,), (3,)))
        wolf = figure_ref(self.wolf.pk)
        was = next(
            entry
            for entry in self.kept()[initiative.ORDER]
            if entry[initiative.REF] == wolf
        )
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        (newcomer,) = self.stand()
        line = self.roll_now(Named((6,)))
        self.assertEqual(self.order()[-1], wolf)
        self.assertEqual(self.kept()[initiative.ORDER][-1], was)
        # The line's order names those who move, the fallen left out.
        moving = [
            entry[initiative.NAME]
            for entry in self.kept()[initiative.ORDER]
            if entry[initiative.REF] != wolf
        ]
        self.assertIn(newcomer.display_name, moving)
        # The sentence ends with the order.
        self.assertTrue(
            line.message.endswith(words().combat_panel.initiative_joiner.join(moving))
        )
        self.expedition.refresh_from_db()
        entries = {
            entry.ref: entry
            for entry in combat.combat_table(self.expedition).initiative.entries
        }
        self.assertEqual(entries[wolf].down, words().combat_panel.unconscious)
        self.wolf.fatigue_damage = 0
        self.wolf.save(update_fields=["fatigue_damage"])
        self.expedition.refresh_from_db()
        seats = combat.seats_at_the_table(self.expedition)
        self.assertEqual(initiative.reading(self.expedition, seats).joined, ())

    def test_with_nobody_new_the_press_rolls_nothing(self):
        self.roll_now(Named((2,), (5,), (3,)))
        (newcomer,) = self.stand()
        newcomer.is_dead = True
        newcomer.save(update_fields=["is_dead"])
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.roll_now()
        self.assertEqual(
            str(refused.exception),
            words().refusals.initiative_already_rolled.format(turn=0),
        )

    def test_one_who_rolled_and_fell_since_is_marked_where_they_stand(self):
        self.roll_now(Named((2,), (5,), (3,)))
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        self.expedition.refresh_from_db()
        entries = {
            entry.ref: entry
            for entry in combat.combat_table(self.expedition).initiative.entries
        }
        self.assertEqual(
            entries[figure_ref(self.wolf.pk)].down,
            words().combat_panel.unconscious,
        )
        self.assertEqual(entries[member_ref(self.kael.pk)].down, "")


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
        self.next_turn()
        self.roll_now(Named(*[(6,)] * 3))
        self.undo_the_turn_s_initiative()
        # What was kept before: turn 0's, which is no roll for turn 1.
        self.assertEqual(self.kept(), first)
        self.expedition.refresh_from_db()
        self.assertIsNone(initiative.of_turn(self.expedition))

    def test_once_a_later_turn_has_begun_undo_passes_over_the_roll(self):
        """A turn from before Undo took one back stands, and the turn before's
        lines with it: Undo reaches past them in one press, to the line
        before."""
        stepped = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        first = self.roll_now(Named((1,), (2,), (3,)))
        self.set_initiative_as_shown(member_ref(self.kael.pk), 20)
        self.next_turn()
        keeping_nothing(self.expedition.events.get(kind=KIND_TURN))
        self.roll_now(Named(*[(6,)] * 3))
        with self.assertRaises(services.MovedOn):
            undo.undo(self.expedition.pk, self.game_master, first.sequence)
        self.undo_the_turn_s_initiative()
        offered, _why = undo.next_undo(self.expedition)
        self.assertEqual(offered, stepped)

    def test_an_initiative_changed_since_is_left_and_the_line_set_aside(self):
        self.roll_now(Named((1,), (2,), (3,)))
        Expedition.objects.filter(pk=self.expedition.pk).update(initiative={})
        with self.assertRaises(undo.SetAside) as refused:
            undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)


class SetByHandTest(InitiativeTestCase):
    """The Game Master's own total for one fighter, over the dice."""

    def test_a_total_set_is_kept_and_everyone_ordered_again_by_the_engine(self):
        self.roll_now(Named((1,), (1,), (1,)))
        before = self.kept()
        wolf = figure_ref(self.wolf.pk)
        line = self.set_initiative_as_shown(wolf, 30)
        self.assertEqual(line.kind, KIND_INITIATIVE_SET)
        self.assertTrue(line.undoable)
        self.assertEqual(self.order()[0], wolf)
        self.assertEqual(self.totals()[wolf], 30)
        # Everyone else keeps what they rolled; the wolf keeps the die it threw.
        kept = {entry[initiative.REF]: entry for entry in self.kept()[initiative.ORDER]}
        for entry in before[initiative.ORDER]:
            self.assertEqual(
                kept[entry[initiative.REF]][initiative.FACE], entry[initiative.FACE]
            )
        self.assertEqual(line.payload[initiative.PAYLOAD_BEFORE], before)
        self.assertEqual(
            line.message,
            words().log.initiative_set.format(
                name=self.wolf.display_name,
                turn=0,
                total=30,
                before=before[initiative.ORDER][0][initiative.TOTAL]
                if before[initiative.ORDER][0][initiative.REF] == wolf
                else next(
                    entry[initiative.TOTAL]
                    for entry in before[initiative.ORDER]
                    if entry[initiative.REF] == wolf
                ),
                order=words().combat_panel.initiative_joiner.join(
                    entry[initiative.NAME] for entry in self.kept()[initiative.ORDER]
                ),
            ),
        )
        # The engine sorts: set lowest, the wolf moves last.
        self.set_initiative_as_shown(wolf, -30)
        self.assertEqual(self.order()[-1], wolf)
        # Undo puts back what the line found, one press each.
        undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        self.assertEqual(self.totals()[wolf], 30)
        undo.undo(self.expedition.pk, self.game_master, self.shown_undo())
        self.assertEqual(self.kept(), before)

    def test_one_fallen_since_cannot_be_set_and_keeps_their_entry(self):
        self.roll_now(Named((2,), (5,), (3,)))
        wolf, kael = figure_ref(self.wolf.pk), member_ref(self.kael.pk)
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        kept = self.kept()
        name = next(
            entry[initiative.NAME]
            for entry in kept[initiative.ORDER]
            if entry[initiative.REF] == wolf
        )
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.set_initiative_as_shown(wolf, 30)
        self.assertEqual(
            str(refused.exception),
            words().refusals.initiative_set_fallen.format(
                name=name, state=words().combat_panel.unconscious
            ),
        )
        self.assertEqual(self.kept(), kept)
        # Setting another keeps the fallen one's entry, after everyone who
        # moves, and the line's order leaves them out.
        line = self.set_initiative_as_shown(kael, 30)
        self.assertEqual(self.order()[-1], wolf)
        self.assertEqual(
            self.totals()[wolf],
            next(
                entry[initiative.TOTAL]
                for entry in kept[initiative.ORDER]
                if entry[initiative.REF] == wolf
            ),
        )
        self.assertNotIn(name, line.message)
        # Revived, they read as rolled, not as joined.
        self.wolf.fatigue_damage = 0
        self.wolf.save(update_fields=["fatigue_damage"])
        self.expedition.refresh_from_db()
        seats = combat.seats_at_the_table(self.expedition)
        self.assertEqual(initiative.reading(self.expedition, seats).joined, ())

    def test_each_wrong_setting_is_refused_and_changes_nothing(self):
        refusals = words().refusals
        kael = member_ref(self.kael.pk)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.set_initiative_as_shown(kael, 5)
        self.assertEqual(
            str(refused.exception), refusals.initiative_set_before_roll.format(turn=0)
        )
        self.roll_now(Named((2,), (5,), (3,)))
        kept = self.kept()
        (newcomer,) = self.stand()
        out_of_range = refusals.initiative_total_out_of_range.format(
            lowest=initiative.LOWEST_TOTAL, highest=initiative.HIGHEST_TOTAL
        )
        for fighter, total, refusal in (
            (figure_ref(newcomer.pk), 5, refusals.initiative_not_in_order),
            (kael, initiative.HIGHEST_TOTAL + 1, out_of_range),
            (kael, initiative.LOWEST_TOTAL - 1, out_of_range),
            (kael, "5", out_of_range),
            (kael, True, out_of_range),
        ):
            with (
                self.subTest(fighter=fighter, total=total),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                self.set_initiative_as_shown(fighter, total)
            self.assertEqual(str(refused.exception), refusal)
        # From a page drawn before the order changed.
        for stale, refusal in (
            ("", refusals.initiative_order_moved_on),
            (None, refusals.nothing_seen),
        ):
            with (
                self.subTest(seen=stale),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                combat.set_initiative(
                    self.expedition.pk, self.game_master, stale, kael, 9
                )
            self.assertEqual(str(refused.exception), refusal)
        self.assertEqual(self.kept(), kept)

    def test_the_total_a_fighter_has_already_changes_nothing_and_is_said(self):
        """Issue #553: an answer, not a refusal, and no line."""
        self.roll_now(Named((2,), (5,), (3,)))
        kael = member_ref(self.kael.pk)
        kept, lines, total = self.kept(), self.kinds(), self.totals()[kael]
        said = words().combat_panel.initiative_total_same
        self.assertEqual(
            self.set_initiative_as_shown(kael, total),
            Unchanged(said.format(name="Kael", total=total)),
        )
        self.assertEqual((self.kept(), self.kinds()), (kept, lines))


class ThePanelTest(CombatPanelTestCase):
    def strip(self, panel: str | None = None) -> str:
        return found(
            r'<div class="expedition-initiative".*?(?=<div class="expedition-combat-sides")',
            panel if panel is not None else self.panel(),
        )

    def rows(self, strip: str) -> list[str]:
        """The rolls the strip shows, by fighter."""
        return re.findall(r'id="expedition-initiative-rolls-([a-z]+-\d+)"', strip)

    def test_with_none_accepted_it_shows_a_roll_for_each_and_no_order(self):
        strip = self.strip()
        self.assertEqual(
            self.rows(strip), [self.kael_ref, member_ref(self.mira.pk), self.wolf_ref]
        )
        said = words().combat_panel
        self.assertIn(escape(said.initiative_heading.format(turn=0)), strip)
        self.assertIn(escape(said.initiative_waiting), strip)
        self.assertNotIn("data-initiative-total", strip)
        self.assertNotIn(escape(said.initiative_none.format(turn=0)), strip)

    def test_every_roll_and_accept_all_are_sent_where_they_are_taken(self):
        strip = self.strip()
        take = f'action="{self.url("roll_initiative")}"'
        self.assertEqual(strip.count(f'action="{self.url("reroll")}"'), 3)
        self.assertEqual(strip.count(take), 4)
        whole = found(r"<form[^>]*data-expedition-gathers=.*?</form>", strip)
        self.assertIn(take, whole)
        # The reason it would be off waits for the script, and the line that
        # describes the button holds no words while it is on.
        self.assertIn(f'data-why-not="{escape(words().roll.set_why_not)}"', strip)
        self.assertRegex(whole, r"<p[^>]*data-roll-set-why-not[^>]* hidden></p>")

    def test_with_some_in_the_order_so_far_stands_over_those_still_owed(self):
        shown = self.initiative_shown()
        due.accept_initiative(
            self.expedition.pk, self.game_master, shown[self.wolf_ref]
        )
        strip = self.strip()
        self.assertEqual(
            re.findall(r'data-initiative-ref="([^"]+)" data-initiative-total', strip),
            [self.wolf_ref],
        )
        self.assertEqual(self.rows(strip), [self.kael_ref, member_ref(self.mira.pk)])

    def test_once_the_expedition_has_ended_who_has_not_rolled_is_only_named(self):
        shown = self.initiative_shown()
        due.accept_initiative(
            self.expedition.pk, self.game_master, shown[self.wolf_ref]
        )
        services.end_expedition(self.expedition.pk, self.game_master)
        strip = self.strip()
        self.assertEqual(self.rows(strip), [])
        said = words().workbench
        for name in ("Kael", "Mira"):
            self.assertIn(
                escape(
                    said.actor_entry.format(
                        name=name, initiative=said.initiative_not_rolled
                    )
                ),
                strip,
            )

    def test_with_no_fight_to_order_no_roll_is_shown_and_it_says_why(self):
        self.wolf.is_dead = True
        self.wolf.save(update_fields=["is_dead"])
        strip = self.strip()
        self.assertNotIn(self.url("roll_initiative"), strip)
        self.assertIn(escape(words().refusals.initiative_no_foe), strip)
        Character.objects.filter(pk__in=(self.kael.pk, self.mira.pk)).update(
            is_alive=False, death_cause="a fall"
        )
        strip = self.strip()
        self.assertNotIn(self.url("roll_initiative"), strip)
        self.assertIn(escape(words().refusals.initiative_no_party), strip)

    def roll(self):
        """Accept all, from the page just drawn."""
        return self.post_json(self.url("roll_initiative"), self.initiative_sent())

    def test_once_rolled_the_order_is_listed_with_each_total(self):
        response = self.roll()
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

    def test_one_who_joined_since_has_a_roll_of_their_own_under_the_order(self):
        self.roll()
        (newcomer,) = self.stand()
        strip = self.strip()
        self.assertEqual(strip.count("data-initiative-total="), 3)
        self.assertEqual(self.rows(strip), [figure_ref(newcomer.pk)])
        self.assertIn(escape(newcomer.display_name), strip)
        self.assertEqual(self.roll().status_code, 200)
        self.assertEqual(self.rows(self.strip()), [])

    def test_a_total_set_from_the_form_reorders_the_list(self):
        self.roll()
        form = found(
            r'<form[^>]*action="[^"]*/set-initiative/".*?</form>', self.strip()
        )
        fields = {"seen": form_fields(form)["seen"]}
        self.assertIn('name="fighter"', form)
        self.assertIn(f'max="{initiative.HIGHEST_TOTAL}"', form)
        answer = self.post_json(
            self.url("set_initiative"),
            {**fields, "fighter": self.wolf_ref, "total": "40"},
        ).json()
        strip = self.strip(answer["panels"]["combat"])
        first = re.search(
            r'data-initiative-ref="([^"]+)" data-initiative-total="40"', strip
        )
        assert first is not None
        self.assertEqual(first.group(1), self.wolf_ref)

    def test_the_total_is_set_in_a_fold_that_holds_the_chosen_fighter_s(self):
        """Issue #553: shut under one line, each fighter's total carried for
        the page to follow the list with, the first's in the box."""
        self.roll()
        fold = found(
            r'<details[^>]*id="expedition-initiative-set".*?</details>', self.strip()
        )
        opening = found(r"<details[^>]*>", fold)
        self.assertIn('data-expedition-details="initiative-set"', opening)
        self.assertNotIn(" open", opening)
        self.assertIn(
            f">{escape(words().combat_panel.set_initiative_summary)}</summary>", fold
        )
        offered = re.findall(r'<option value="([^"]+)" data-total="([^"]+)">', fold)
        expedition = Expedition.objects.get(pk=self.expedition.pk)
        # What is typed and not sent is for this turn's roll alone.
        self.assertIn(f'data-expedition-typed-for="{expedition.turn}"', fold)
        self.assertEqual(
            {ref: int(total) for ref, total in offered},
            {
                entry[initiative.REF]: entry[initiative.TOTAL]
                for entry in initiative.of_turn(expedition) or ()
            },
        )
        self.assertIn(
            f'value="{offered[0][1]}"',
            found(r'<input[^>]*id="expedition-initiative-total"[^>]*>', fold),
        )

    def test_the_total_a_fighter_has_is_answered_beside_set(self):
        self.roll()
        form = found(
            r'<form[^>]*action="[^"]*/set-initiative/".*?</form>', self.strip()
        )
        option = re.search(r'<option value="([^"]+)" data-total="([^"]+)">', form)
        assert option is not None
        answer = self.post_json(
            self.url("set_initiative"),
            {
                "seen": form_fields(form)["seen"],
                "fighter": option.group(1),
                "total": option.group(2),
            },
        )
        self.assertEqual(answer.status_code, 200)
        self.assertIs(answer.json()["unchanged"], True)
        self.assertIn("data-expedition-unchanged", form)

    def test_one_who_fell_since_is_struck_through(self):
        self.roll()
        self.wolf.fatigue_damage = self.wolf.fatigue_maximum
        self.wolf.save(update_fields=["fatigue_damage"])
        strip = self.strip()
        item = found(rf'<li data-initiative-ref="{self.wolf_ref}".*?</li>', strip)
        self.assertIn('data-initiative-down="1"', item)
        self.assertIn("<s>", item)
        # Issue #518: Set by hand offers only those who can act; the strip
        # says the wolf has fallen.
        form = found(r'<form[^>]*action="[^"]*/set-initiative/".*?</form>', strip)
        self.assertNotIn(f'<option value="{self.wolf_ref}"', form)
        self.assertIn(f'<option value="{member_ref(self.kael.pk)}"', form)
        self.assertNotIn(" disabled", form)
        said = words().combat_panel
        self.assertIn(
            escape(said.initiative_cannot_act.format(reason=said.unconscious)), item
        )
