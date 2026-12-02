"""A decision reads as play in the battle log (tarmar-studio #205).

The engine's decision message is the AI's working ("Forecast — A chooses
ATTACK (j): ... P(hit) 0.450 ... = 2.408"). The log leads with a line of play
built from the decision's payload, in the configured words, and keeps the
working beneath it for the scoring switch. Run under the fixed words
(``rulings_words``), so each test proves which sentence was chosen and what
filled it, not the shipped file's wording.
"""

from types import SimpleNamespace

from django.template.loader import render_to_string

from battle.log_lines import decision_play_line, with_play_lines
from battle.models import BattleEvent
from battle.services import advance_turn, create_battle
from battle.views import event_turns
from common.test_helpers import BaseTestCase

from .rulings_words import with_fixed_words

NAMES = {7: "Ravan", 9: "Ulfa"}


@with_fixed_words
class DecisionPlayLineTest(BaseTestCase):
    def test_an_aimed_option_names_its_target(self) -> None:
        self.assertEqual(
            decision_play_line("Ulfa", {"name": "ATTACK", "target_id": 7}, NAMES),
            "battle_log.decision_aimed Ulfa ATTACK Ravan",
        )

    def test_an_option_aimed_at_nobody_reads_without_a_target(self) -> None:
        for chosen in (
            {"name": "DODGE", "target_id": None},
            {"name": "DODGE"},
        ):
            with self.subTest(chosen=chosen):
                self.assertEqual(
                    decision_play_line("Ulfa", chosen, NAMES),
                    "battle_log.decision Ulfa DODGE",
                )

    def test_a_target_this_battle_does_not_hold_is_left_out(self) -> None:
        self.assertEqual(
            decision_play_line("Ulfa", {"name": "ATTACK", "target_id": 404}, NAMES),
            "battle_log.decision Ulfa ATTACK",
        )

    def test_a_real_turns_decisions_name_their_figures(self) -> None:
        game_master = self.create_dm()
        battle = create_battle(game_master, name="Duel", count=2, seed=7)
        advance_turn(battle.pk)
        names = dict(battle.combatants.values_list("pk", "display_name"))
        events = list(BattleEvent.objects.filter(battle=battle))

        with self.assertNumQueries(1):
            with_play_lines(events)

        decisions = [event for event in events if event.event_type == "decision"]
        self.assertTrue(decisions)
        for event in decisions:
            chosen = event.payload["chosen"]
            expected = (
                f"battle_log.decision_aimed {event.actor} {chosen['name']} "
                f"{names[chosen['target_id']]}"
                if chosen.get("target_id") in names
                else f"battle_log.decision {event.actor} {chosen['name']}"
            )
            self.assertEqual(event.play_line, expected)
        # The log's grouping gives each decision its line, for the page and
        # the endpoints alike.
        fresh = list(BattleEvent.objects.filter(battle=battle))
        grouped = [event for group in event_turns(fresh) for event in group["events"]]
        self.assertEqual(
            [event.play_line for event in grouped if event.event_type == "decision"],
            [event.play_line for event in decisions],
        )

    def test_a_log_without_decisions_asks_nothing(self) -> None:
        phase = BattleEvent(event_type="phase", turn=1)
        with self.assertNumQueries(0):
            self.assertEqual(with_play_lines([phase]), [phase])


class DecisionMarkupTest(BaseTestCase):
    def test_the_line_of_play_leads_and_the_working_follows_escaped(self) -> None:
        event = SimpleNamespace(
            turn=1,
            sequence=3,
            event_type="decision",
            message="Forecast — <i>A</i> chooses ATTACK (j): P(hit) 0.450",
            play_line="<b>A</b> chooses ATTACK against B",
            payload={"candidates": []},
        )
        html = " ".join(
            render_to_string("battle/_event.html", {"event": event}).split()
        )
        self.assertIn(
            '<span class="event-play">&lt;b&gt;A&lt;/b&gt; chooses ATTACK against B'
            '</span> <details class="event-working"> <summary>Forecast — '
            "&lt;i&gt;A&lt;/i&gt; chooses ATTACK (j): P(hit) 0.450</summary>",
            html,
        )
