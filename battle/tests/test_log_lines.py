"""The battle log reads as play (tarmar-studio #205).

The engine's decision message is the AI's working ("Forecast — A chooses
ATTACK (j): ... P(hit) 0.450 ... = 2.408"). The log leads with a line of play
built from the decision's payload, in the configured line for the option
chosen, and keeps the working beneath it for the scoring switch. A phase
banner shows its name, with the engine's detail behind the same switch, and a
banner for a phase in which nothing happened is not shown.

Run under fixed words (``rulings_words``), with a fixed line for every
option, so each test proves which sentence was chosen and what filled it, not
the shipped file's wording; only the shipped table's keys are checked.
"""

import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from string import Formatter
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from tarmar_engine.classic.narrative import narrate_turn

from battle import log_lines, turn_menu
from battle.engine.state import BattleState, RunawayState
from battle.log_lines import (
    CAST_NAMES,
    PHASE_DETAIL_SEPARATOR,
    SPELL_PLACEHOLDER,
    TARGET_PLACEHOLDER,
    chosen_option,
    chosen_option_names,
    decision_play_line,
    phases_newest_first,
    readable_log,
)
from battle.models import BattleEvent
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.services import VERDICT_KEYS, _catalog_weapon, advance_turn, create_battle
from battle.views import event_turns
from common.test_helpers import BaseTestCase
from common.wording import fixed_sentence

from . import true_magic_play
from .magic_fixtures import DEFAULT_MAGIC_RULES, RUNAWAY_RULES, seated_rules
from .rulings_words import FIXED_WORDS
from .test_event_partials import lines_played
from .test_turn_menu import figure, plain_line_board
from .test_turn_menu_wording import _wizard

NAMES = {7: "Ravan", 9: "Ulfa"}

#: The shipped line for each option.
SHIPPED_OPTIONS = tomllib.loads(
    (Path(settings.BASE_DIR) / "config" / "battle-rulings.toml").read_text(
        encoding="utf-8"
    )
)["battle_log"]["options"]


def line_placeholders(option: str) -> frozenset[str]:
    """The names ``option``'s shipped line fills."""
    return frozenset(
        placeholder
        for _text, placeholder, _spec, _conversion in Formatter().parse(
            SHIPPED_OPTIONS[option]
        )
        if placeholder
    )


def option_line(option: str) -> str:
    """The fixed line for ``option``: its key, then the placeholders its shipped
    line uses, "battle_log.options.ATTACK {name} {target}"; so the shipped
    choice of what each line names meets real decisions, in fixed words."""
    return fixed_sentence(f"battle_log.options.{option}", line_placeholders(option))


def openings(option: str) -> tuple[str, ...]:
    """How a decision for ``option`` may open: its line, or one that says on
    whom a cast goes."""
    own = f"battle_log.options.{option} "
    if option not in CAST_NAMES:
        return (own,)
    said = ("cast_at", "cast_on", "cast_on_themselves")
    return (own, *(f"battle_log.{key} " for key in said))


#: The fixed words, with a fixed line for every option an engine can choose.
OPTION_WORDS = replace(
    FIXED_WORDS,
    battle_log=replace(
        FIXED_WORDS.battle_log,
        options={option: option_line(option) for option in SHIPPED_OPTIONS},
    ),
)

with_option_words = override_settings(BATTLE_RULINGS_WORDING=OPTION_WORDS)


def needing_only_a_name(option: str) -> object:
    """Words in which ``option``'s line uses only ``{name}``."""
    lines = dict(OPTION_WORDS.battle_log.options)
    lines[option] = f"battle_log.options.{option} {{name}}"
    return replace(
        OPTION_WORDS, battle_log=replace(OPTION_WORDS.battle_log, options=lines)
    )


class ShippedOptionLinesTest(SimpleTestCase):
    def test_every_option_either_profile_can_choose_has_a_line_and_no_other(self):
        """An option an engine adds later fails here until it has a line."""
        self.assertEqual(set(SHIPPED_OPTIONS), set(chosen_option_names()))

    def test_both_profiles_options_are_among_them(self):
        names = chosen_option_names()
        # One the classic catalog alone has, one the Tarmar letters alone
        # have, and the Tarmar engine's keyed actions.
        for option in ("HALF MOVE", "ATTEMPT HTH", "COUNTER SPELL", "ANCHOR"):
            with self.subTest(option=option):
                self.assertIn(option, names)


class ChosenOptionTest(SimpleTestCase):
    def test_every_option_reads_as_itself(self):
        names = chosen_option_names()
        for option in names:
            with self.subTest(option=option):
                self.assertEqual(chosen_option(option, names).key, option)

    def test_an_engines_decorations_are_read_past(self):
        names = chosen_option_names()
        for printed, key, named in (
            ("CAST SPELL (PUSH 2 MANA)", "CAST SPELL", ""),
            ("CAST SPELL (TRUE CAST)", "CAST SPELL", ""),
            ("MOVE (YIELD: MOVE IN FINAL MOVEMENT)", "MOVE", ""),
            ("MOVE (SPRINT) (YIELD: MOVE IN FINAL MOVEMENT)", "MOVE (SPRINT)", ""),
            ("CAST SPELL Glimmerfall", "CAST SPELL", "Glimmerfall"),
            ("Anchor Ravan's Glimmerfall", "ANCHOR", "Ravan's Glimmerfall"),
            ("CRAFT WORKING Bright Ward (PUSH 1 MANA)", "CRAFT WORKING", "Bright Ward"),
            ("ATTEMPT HTH", "ATTEMPT HTH", ""),
            ("CHANGE WEAPONS", "CHANGE WEAPONS", ""),
        ):
            with self.subTest(printed=printed):
                read = chosen_option(printed, names)
                self.assertEqual((read.key, read.named), (key, named))

    def test_a_name_no_key_begins_is_no_option(self):
        self.assertIsNone(chosen_option("JUGGLE", chosen_option_names()).key)
        self.assertIsNone(chosen_option("MOVEMENT", {"MOVE"}).key)


@with_option_words
class DecisionPlayLineTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        # Each test meets the warnings as a fresh process would.
        log_lines.REPORTED_WARNINGS.clear()
        self.addCleanup(log_lines.REPORTED_WARNINGS.clear)

    def test_an_option_reads_in_its_own_line_with_its_target(self):
        self.assertEqual(
            decision_play_line("Ulfa", {"name": "MOVE", "target_id": 7}, NAMES),
            "battle_log.options.MOVE Ulfa Ravan",
        )

    def test_a_classic_target_is_its_combatants_pk_as_text(self):
        self.assertEqual(
            decision_play_line("Ulfa", {"name": "MOVE", "target_id": "7"}, NAMES),
            "battle_log.options.MOVE Ulfa Ravan",
        )

    def test_an_attack_names_no_target_the_engine_may_change(self):
        """Whom a blow lands on is the engine's to settle when it lands, so
        the shipped line for an attack, a shot and a charge names none; the
        dice beneath it say whom it struck. Nor does a cast's, which is for
        one that names nobody."""
        for option in (
            "ATTACK",
            "CHARGE ATTACK",
            "MISSILE ATTACK",
            "ONE LAST SHOT",
            "SHIFT AND ATTACK",
            "HTH ATTACK",
            "CAST SPELL",
        ):
            with self.subTest(option=option):
                self.assertNotIn("{target}", SHIPPED_OPTIONS[option])

    def test_a_line_that_needs_no_target_is_used_without_one(self):
        with override_settings(BATTLE_RULINGS_WORDING=needing_only_a_name("DODGE")):
            for chosen in (
                {"name": "DODGE", "target_id": 7},
                {"name": "DODGE", "target_id": None},
            ):
                with self.subTest(chosen=chosen):
                    self.assertEqual(
                        decision_play_line("Ulfa", chosen, NAMES),
                        "battle_log.options.DODGE Ulfa",
                    )

    def test_a_line_whose_target_is_missing_falls_back_to_the_option_in_lower_case(
        self,
    ):
        for chosen in (
            {"name": "MOVE", "target_id": None},
            {"name": "MOVE", "target_id": 404},
            {"name": "MOVE", "target_id": "not-a-pk"},
            # isdigit() let these through to int(), which refused them (#442).
            {"name": "MOVE", "target_id": "²"},
            {"name": "MOVE", "target_id": "9" * 5000},
            # JSON's true is no figure, though Python counts it as 1.
            {"name": "MOVE", "target_id": True},
        ):
            with self.subTest(chosen=chosen):
                self.assertEqual(
                    decision_play_line("Ulfa", chosen, NAMES),
                    "battle_log.decision Ulfa move",
                )

    def test_the_fallback_names_the_option_without_its_decorations(self):
        """A Tarmar cast whose spell cannot be named falls back on the option
        as configured, not on the engine's "(PUSH 1 MANA)"."""
        with mock.patch("battle.log_lines.loaded_spell", side_effect=KeyError("g")):
            line = decision_play_line(
                "Ulfa",
                {
                    "name": "CAST SPELL (PUSH 1 MANA)",
                    "target_id": None,
                    "spell_key": "g",
                },
                NAMES,
            )
        self.assertEqual(line, "battle_log.decision Ulfa cast spell")

    def test_an_option_with_no_line_falls_back_to_the_generic_one(self):
        with self.assertLogs("battle.log_lines", level="WARNING"):
            self.assertEqual(
                decision_play_line("Ulfa", {"name": "JUGGLE", "target_id": 7}, NAMES),
                "battle_log.decision_aimed Ulfa juggle Ravan",
            )
            self.assertEqual(
                decision_play_line("Ulfa", {"name": "JUGGLE"}, NAMES),
                "battle_log.decision Ulfa juggle",
            )

    def test_an_option_with_no_line_says_so_by_name(self):
        """An option no line begins (one an engine adds, or a standalone key
        the shipped table cannot be checked against) is logged, not only
        read in the generic line."""
        with self.assertLogs("battle.log_lines", level="WARNING") as logged_lines:
            decision_play_line("Ulfa", {"name": "Juggle Three Knives"}, NAMES)
        self.assertEqual(len(logged_lines.output), 1)
        self.assertIn("'Juggle Three Knives'", logged_lines.output[0])
        # The next render of the log reads the same decision again, silently;
        # another option still says so.
        with self.assertNoLogs("battle.log_lines", level="WARNING"):
            decision_play_line("Ulfa", {"name": "Juggle Three Knives"}, NAMES)
        with self.assertLogs("battle.log_lines", level="WARNING"):
            decision_play_line("Ulfa", {"name": "Juggle Four Knives"}, NAMES)

    def test_an_option_with_a_line_logs_nothing(self):
        with self.assertNoLogs("battle.log_lines", level="WARNING"):
            decision_play_line("Ulfa", {"name": "MOVE", "target_id": None}, NAMES)

    def test_a_classic_cast_names_the_spell_its_name_carries(self):
        self.assertEqual(
            decision_play_line(
                "Ulfa",
                {"name": "CAST SPELL Glimmerfall", "target_id": "7", "spell_key": "g"},
                NAMES,
            ),
            "battle_log.cast_at Ulfa Glimmerfall Ravan",
        )

    def test_a_tarmar_cast_names_its_spell_from_the_loaded_canon(self):
        spell = SimpleNamespace(name="Glimmerfall", friend_beside=False)
        with mock.patch("battle.log_lines.loaded_spell", return_value=spell) as found:
            line = decision_play_line(
                "Ulfa",
                {"name": "CAST SPELL (PUSH 1 MANA)", "target_id": 7, "spell_key": "g"},
                NAMES,
            )
        found.assert_called_once_with("g")
        self.assertEqual(line, "battle_log.cast_at Ulfa Glimmerfall Ravan")

    def test_a_cast_says_on_whom_or_where(self):
        at = "at the hex where Ravan stands"
        for friend_beside, chosen, line in (
            (True, {"target_id": 7}, "cast_on Ulfa Glimmerfall Ravan"),
            (True, {"target_id": 9}, "cast_on_themselves Ulfa Glimmerfall"),
            # Stored before the menu named the caster.
            (True, {"target_id": None}, "cast_on_themselves Ulfa Glimmerfall"),
            (False, {"target_id": 9}, "cast_on_themselves Ulfa Glimmerfall"),
            (
                False,
                {"target_id": None, "target_hex": [1, 0], "aimed_at": at},
                f"cast_aimed {at} Ulfa Glimmerfall",
            ),
        ):
            spell = SimpleNamespace(name="Glimmerfall", friend_beside=friend_beside)
            with (
                self.subTest(friend_beside=friend_beside, chosen=chosen),
                mock.patch("battle.log_lines.loaded_spell", return_value=spell),
            ):
                self.assertEqual(
                    decision_play_line(
                        "Ulfa",
                        {"name": "CAST SPELL", "spell_key": "g", **chosen},
                        NAMES,
                    ),
                    f"battle_log.{line}",
                )

    def test_a_tarmar_cast_with_no_target_still_names_its_spell(self):
        spell = SimpleNamespace(name="Glimmerfall", friend_beside=False)
        with mock.patch("battle.log_lines.loaded_spell", return_value=spell):
            line = decision_play_line(
                "Ulfa",
                {"name": "CAST SPELL", "target_id": None, "spell_key": "g"},
                NAMES,
            )
        self.assertEqual(line, "battle_log.options.CAST SPELL Ulfa Glimmerfall")

    def test_a_spell_the_canon_no_longer_holds_falls_back_and_says_so(self):
        with (
            mock.patch("battle.log_lines.loaded_spell", side_effect=KeyError("g")),
            self.assertLogs("battle.log_lines", level="WARNING"),
        ):
            line = decision_play_line(
                "Ulfa", {"name": "CAST SPELL", "target_id": 7, "spell_key": "g"}, NAMES
            )
        self.assertEqual(line, "battle_log.decision_aimed Ulfa cast spell Ravan")
        with (
            mock.patch("battle.log_lines.loaded_spell", side_effect=KeyError("g")),
            self.assertNoLogs("battle.log_lines", level="WARNING"),
        ):
            decision_play_line(
                "Ulfa", {"name": "CAST SPELL", "target_id": 7, "spell_key": "g"}, NAMES
            )

    def test_a_real_tarmar_turns_decisions_read_in_their_options_lines(self):
        game_master = self.create_dm()
        battle = create_battle(game_master, name="Duel", count=2, seed=7)
        self.assert_each_decision_reads_in_its_line(battle)

    def test_a_real_classic_turns_decisions_name_their_targets(self):
        game_master = self.create_dm()
        battle = create_battle(
            game_master, name="Duel", count=2, seed=7, rules_profile=CLASSIC_PROFILE
        )
        self.assert_each_decision_reads_in_its_line(battle)

    def assert_each_decision_reads_in_its_line(self, battle) -> None:
        """Three turns of ``battle``: every decision names its option's line,
        its figure and, where the line names the figure the option is aimed
        at, that figure; in one query. Every option the engine scored beside
        the one chosen would read in its own line too."""
        for _turn in range(3):
            advance_turn(battle.pk)
        names = dict(battle.combatants.values_list("pk", "display_name"))
        events = list(BattleEvent.objects.filter(battle=battle))

        with self.assertNumQueries(1):
            shown = readable_log(events)

        decisions = [event for event in shown if event.event_type == "decision"]
        self.assertTrue(decisions)
        aimed = 0
        for event in decisions:
            chosen = event.payload["chosen"]
            option = chosen_option(chosen["name"], chosen_option_names()).key
            with self.subTest(sequence=event.sequence, option=option):
                assert option is not None
                self.assertTrue(
                    event.play_line.startswith(openings(option)), event.play_line
                )
                self.assertIn(event.actor, event.play_line)
            for candidate in event.payload["candidates"]:
                offered = chosen_option(candidate["name"], chosen_option_names()).key
                line = decision_play_line(event.actor, candidate, names)
                with self.subTest(sequence=event.sequence, offered=candidate["name"]):
                    assert offered is not None, candidate["name"]
                    self.assertTrue(line.startswith(openings(offered)), line)
                    if TARGET_PLACEHOLDER in line_placeholders(offered):
                        self.assertIn(names[int(candidate["target_id"])], line)
                        aimed += 1
        self.assertTrue(aimed)
        # The log's grouping gives each decision its line, for the page and
        # the endpoints alike.
        fresh = list(BattleEvent.objects.filter(battle=battle))
        grouped = [
            event
            for group in reversed(event_turns(fresh))
            for event in lines_played(group)
        ]
        self.assertEqual(
            [event.play_line for event in grouped if event.event_type == "decision"],
            [event.play_line for event in decisions],
        )


def logged(
    sequence: int,
    event_type: str,
    *,
    phase: int,
    turn: int = 1,
    message: str = "",
    payload: dict | None = None,
) -> BattleEvent:
    """An event as the log reads one, never saved."""
    return BattleEvent(
        sequence=sequence,
        event_type=event_type,
        phase=phase,
        turn=turn,
        message=message,
        payload=payload or {},
        actor="",
        battle_id=1,
    )


class PhaseBannerTest(SimpleTestCase):
    def banner(self, sequence, phase, *, turn=1, detail="a detail"):
        name = f"Phase {phase}: Stage {phase}"
        message = f"{name}{PHASE_DETAIL_SEPARATOR}{detail}" if detail else name
        return logged(sequence, "phase", phase=phase, turn=turn, message=message)

    def test_a_banner_shows_its_name_and_keeps_its_detail_for_the_switch(self):
        banner = self.banner(1, 5, detail="in some order, high to low")
        (shown, _line) = readable_log([banner, logged(2, "info", phase=5)])

        self.assertEqual(shown.play_line, "Phase 5: Stage 5")
        self.assertEqual(
            shown.working_tail, f"{PHASE_DETAIL_SEPARATOR}in some order, high to low"
        )
        html = " ".join(
            render_to_string("battle/_phase_heading.html", {"event": shown}).split()
        )
        self.assertIn(
            'Phase 5: Stage 5<span class="event-working"> — in some order, high to'
            " low</span>",
            html,
        )

    def test_a_banner_without_detail_has_nothing_behind_the_switch(self):
        banner = self.banner(1, 6, detail="")
        (shown, _line) = readable_log([banner, logged(2, "info", phase=6)])

        self.assertEqual(shown.working_tail, "")
        html = render_to_string("battle/_phase_heading.html", {"event": shown})
        self.assertIn("Phase 6: Stage 6", html)
        self.assertNotIn("event-working", html)

    def test_a_phase_in_which_nothing_happened_is_not_shown(self):
        events = [
            self.banner(1, 1),
            logged(2, "roll", phase=1),
            self.banner(3, 2),  # nothing before the next banner
            self.banner(4, 3),
            logged(5, "roll", phase=3),
            self.banner(6, 6),  # nothing before the turn ends
            self.banner(7, 1, turn=2),
            logged(8, "roll", phase=1, turn=2),
        ]

        shown = readable_log(events)

        self.assertEqual([event.sequence for event in shown], [1, 2, 4, 5, 7, 8])

    def test_a_line_filed_between_turns_does_not_fill_the_last_phase(self):
        """A Game Master's ruling lands in the turn's group with phase 0, after
        the turn was drawn; the banner is left out on a reload as it was live."""
        events = [
            self.banner(1, 5),
            logged(2, "roll", phase=5),
            self.banner(3, 6),
            logged(4, "status", phase=0),
        ]

        shown = readable_log(events)

        self.assertEqual([event.sequence for event in shown], [1, 2, 4])

    def test_the_verdict_does_not_keep_the_last_phase_on_screen(self):
        """The victory or stalemate line is filed under the turn's last phase
        whichever phase the fight ended in; it is not that phase's doing."""
        for key in VERDICT_KEYS:
            with self.subTest(key=key):
                events = [
                    self.banner(1, 5),
                    logged(2, "damage", phase=5),
                    self.banner(3, 6),
                    logged(4, "info", phase=6, payload={key: 1}),
                ]

                shown = readable_log(events)

                self.assertEqual([event.sequence for event in shown], [1, 2, 4])

    def test_a_phase_that_did_something_keeps_its_banner_beside_the_verdict(self):
        events = [
            self.banner(1, 6),
            logged(2, "movement", phase=6),
            logged(3, "info", phase=6, payload={VERDICT_KEYS[0]: 1}),
        ]

        self.assertEqual([event.sequence for event in readable_log(events)], [1, 2, 3])


class PhasesNewestFirstTest(SimpleTestCase):
    """The order a turn is printed in (tarmar-studio #364)."""

    def laid_out(self, events) -> list[tuple[int | None, list[tuple[int, int]]]]:
        """Each phase as its banner's sequence and its lines' (number, sequence)."""
        return [
            (
                phase.banner.sequence if phase.banner else None,
                [(line.played, line.sequence) for line in phase.lines],
            )
            for phase in phases_newest_first(events)
        ]

    def test_phases_and_their_lines_run_from_the_newest(self):
        events = [
            logged(1, "phase", phase=1),
            logged(2, "roll", phase=1),
            logged(3, "roll", phase=1),
            logged(4, "phase", phase=3),
            logged(5, "decision", phase=3),
            logged(6, "movement", phase=3),
            logged(7, "roll", phase=3),
        ]
        self.assertEqual(
            self.laid_out(events),
            [(4, [(5, 7), (4, 6), (3, 5)]), (1, [(2, 3), (1, 2)])],
        )

    def test_the_events_handed_in_keep_their_order(self):
        events = [logged(1, "roll", phase=0), logged(2, "roll", phase=0)]
        phases_newest_first(events)
        self.assertEqual([event.sequence for event in events], [1, 2])

    def test_a_line_no_phase_wrote_stands_under_no_phases_heading(self):
        """A ruling filed between turns, and the verdict, which is filed under
        the last phase whichever phase the fight ended in."""
        verdict = {VERDICT_KEYS[0]: 1}
        for stray in (
            logged(3, "status", phase=0),
            logged(3, "info", phase=6, payload=verdict),
        ):
            with self.subTest(payload=stray.payload):
                events = [
                    logged(1, "phase", phase=6),
                    logged(2, "movement", phase=6),
                    stray,
                    logged(4, "status", phase=0),
                ]
                self.assertEqual(
                    self.laid_out(events),
                    [(None, [(3, 4), (2, 3)]), (1, [(1, 2)])],
                )

    def test_a_turn_with_no_phases_is_one_list(self):
        """A classic turn: its engine has none."""
        events = [logged(sequence, "info", phase=0) for sequence in (4, 5, 6)]
        self.assertEqual(self.laid_out(events), [(None, [(3, 6), (2, 5), (1, 4)])])

    def test_no_events_make_no_phases(self):
        self.assertEqual(phases_newest_first([]), [])


class ClassicTurnMarkerTest(BaseTestCase):
    """The classic engine ends each turn's lines with "— Turn N —" for the
    turn to come, filed under the turn before; the log's own heading marks
    every turn, so the marker would mark each turn twice."""

    def test_a_classic_log_marks_each_turn_once_and_every_turn_still_has_its_heading(
        self,
    ):
        battle = create_battle(
            self.create_dm(),
            name="Duel",
            count=2,
            seed=7,
            rules_profile=CLASSIC_PROFILE,
        )
        for _turn in range(3):
            advance_turn(battle.pk)
        events = list(BattleEvent.objects.filter(battle=battle))
        markers = [
            event for event in events if event.message == narrate_turn(event.turn + 1)
        ]
        self.assertEqual(len(markers), 3)

        groups = event_turns(events)

        shown = [event for group in groups for event in lines_played(group)]
        self.assertFalse(set(markers) & set(shown))
        self.assertEqual(
            [group["turn"] for group in groups],
            sorted({event.turn for event in events}, reverse=True),
        )
        html = render_to_string("battle/_turn_group.html", {"group": groups[0]})
        self.assertIn(f"Turn {groups[0]['turn']}", html)
        self.assertNotIn(narrate_turn(groups[0]["turn"] + 1), html)

    def test_a_turn_whose_only_line_is_the_marker_keeps_it(self):
        events = [
            logged(1, "info", phase=0, turn=1, message="Ulfa advances."),
            logged(2, "info", phase=0, turn=1, message=narrate_turn(2)),
            logged(3, "info", phase=0, turn=2, message=narrate_turn(3)),
        ]

        self.assertEqual([event.sequence for event in readable_log(events)], [1, 3])

    def test_a_line_that_names_another_turn_is_kept(self):
        events = [
            logged(1, "info", phase=0, turn=1, message="Ulfa advances."),
            logged(2, "info", phase=0, turn=1, message=narrate_turn(5)),
        ]

        self.assertEqual([event.sequence for event in readable_log(events)], [1, 2])


class RealPhaseBannerTest(BaseTestCase):
    def test_the_engines_banners_read_as_their_name_and_only_where_play_was(self):
        battle = create_battle(self.create_dm(), name="Duel", count=2, seed=7)
        for _turn in range(2):
            advance_turn(battle.pk)
        events = list(BattleEvent.objects.filter(battle=battle))
        banners = [event for event in events if event.event_type == "phase"]
        self.assertTrue(
            any(PHASE_DETAIL_SEPARATOR in banner.message for banner in banners)
        )

        shown = readable_log(events)

        kept = [event for event in shown if event.event_type == "phase"]
        self.assertTrue(kept)
        self.assertLess(len(kept), len(banners))
        for banner in kept:
            with self.subTest(sequence=banner.sequence):
                # The separator is where the engine puts it: after the name.
                self.assertEqual(
                    banner.play_line,
                    f"Phase {banner.phase}: {banner.payload['phase_name']}",
                )
                self.assertNotIn(PHASE_DETAIL_SEPARATOR, banner.play_line)
                self.assertEqual(
                    f"{banner.play_line}{banner.working_tail}", banner.message
                )


class DecisionMarkupTest(BaseTestCase):
    def test_the_line_of_play_leads_and_the_working_follows_escaped(self):
        event = BattleEvent(
            turn=1,
            sequence=3,
            event_type=BattleEvent.DECISION,
            message="Forecast — <i>A</i> chooses ATTACK (j): P(hit) 0.450",
            payload={"candidates": []},
        )
        event.play_line = "<b>A</b> attacks B"
        html = " ".join(
            render_to_string("battle/_event.html", {"event": event}).split()
        )
        self.assertIn(
            '<span class="event-play">&lt;b&gt;A&lt;/b&gt; attacks B'
            '</span> <details class="event-working"> <summary>Forecast — '
            "&lt;i&gt;A&lt;/i&gt; chooses ATTACK (j): P(hit) 0.450</summary>",
            html,
        )


#: The names a decision must carry for its option's own line to be used.
CARRIED_PLACEHOLDERS = frozenset({TARGET_PLACEHOLDER, SPELL_PLACEHOLDER})


def needing_what_a_decision_carries() -> frozenset[str]:
    """The options whose shipped line names a figure or a spell."""
    return frozenset(
        option
        for option in SHIPPED_OPTIONS
        if line_placeholders(option) & CARRIED_PLACEHOLDERS
    )


@dataclass(frozen=True)
class OfferedMenu:
    """What an engine offered one figure, as a decision payload carries it."""

    #: Where the menu came from, for a failure to name.
    board: str
    #: The figure choosing, as the log names it.
    actor: str
    #: Each option offered, as ``Candidate.to_payload`` writes it.
    candidates: list[dict]
    #: The board's figures' names by the id a candidate's ``target_id`` reads.
    names: dict[int, str]


@with_option_words
class EveryShippedLineIsMetByTheEnginesTest(BaseTestCase):
    """The class check (tarmar-studio #205 review): a line that names {target}
    or {spell} is used only when the decision carries one, so a line an
    engine never fills (DISENGAGE once named a target the Tarmar engine never
    sends) reads as the generic fallback every time. Every option such a line
    belongs to is met here, offered by the engines' own menu builders, in
    real battles of both profiles and on boards built for the options a short
    battle rarely reaches (a grapple, an anchor, a craft); and every option
    offered reads in its own line."""

    def test_every_option_offered_reads_in_its_own_line(self):
        options = chosen_option_names()
        met: set[str] = set()
        for menu in self.offered_menus():
            for candidate in menu.candidates:
                option = chosen_option(candidate["name"], options).key
                with self.subTest(board=menu.board, offered=candidate["name"]):
                    assert option is not None
                    line = decision_play_line(menu.actor, candidate, menu.names)
                    self.assertTrue(line.startswith(openings(option)), line)
                if option is not None:
                    met.add(option)
        self.assertLessEqual(needing_what_a_decision_carries(), met)

    def offered_menus(self) -> list[OfferedMenu]:
        """Real battles' scored options in both profiles, and the seated
        menus of the boards built for the rarer options."""
        menus = self.battle_menus()
        state, holder, held = plain_line_board()
        holder.grappling, held.grappled_by = held.combatant_id, holder.combatant_id
        menus.append(self.tarmar_menu("a grappler", state, holder))
        state, holder, held = plain_line_board()
        held.grappling, holder.grappled_by = holder.combatant_id, held.combatant_id
        menus.append(self.tarmar_menu("held", state, holder))
        state, striker, foe = plain_line_board()
        striker.hth_with, foe.hth_with = [foe.combatant_id], [striker.combatant_id]
        menus.append(self.tarmar_menu("in hand-to-hand", state, striker))
        state, stepper, foe = plain_line_board()
        foe.weapon = _catalog_weapon("great_sword")
        menus.append(self.tarmar_menu("beside a longer weapon", state, stepper))
        with seated_rules(RUNAWAY_RULES):
            wizard = _wizard(runaway=RunawayState("fire_missile", 3))
            friend = figure(3, "Bram", (0, 1), runaway=RunawayState("fire_missile", 3))
            state = BattleState(
                arena_radius=6, combatants=[wizard, figure(2, "Foe", (3, 0)), friend]
            )
            menus.append(self.tarmar_menu("a runaway to anchor", state, wizard))
        with seated_rules(DEFAULT_MAGIC_RULES):
            state = true_magic_play.board(friend=True)
            menus.append(self.tarmar_menu("a True mage", state, state.combatants[0]))
        return menus

    def battle_menus(self) -> list[OfferedMenu]:
        """Every option scored in one turn of a six-figure battle in each
        profile: casts, counters, a grapple attempt and both gaits of a move
        in the Tarmar one, a half move in the classic."""
        menus = []
        game_master = self.create_dm()
        for profile in (TARMAR_PROFILE, CLASSIC_PROFILE):
            battle = create_battle(
                game_master, name="Melee", count=6, seed=1, rules_profile=profile
            )
            advance_turn(battle.pk)
            names = dict(battle.combatants.values_list("pk", "display_name"))
            for event in BattleEvent.objects.filter(
                battle=battle, event_type="decision"
            ):
                menus.append(
                    OfferedMenu(
                        board=f"{profile} battle, {event.sequence}",
                        actor=event.actor,
                        candidates=event.payload["candidates"],
                        names=names,
                    )
                )
        return menus

    def tarmar_menu(self, board: str, state, actor) -> OfferedMenu:
        """``actor``'s seated menu on ``state``, read while its rules are."""
        return OfferedMenu(
            board=board,
            actor=actor.name,
            candidates=[
                candidate.to_payload()
                for candidate in turn_menu.player_menu(TARMAR_PROFILE, state, actor)
            ],
            names={
                combatant.combatant_id: combatant.name for combatant in state.combatants
            },
        )
