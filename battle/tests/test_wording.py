"""The rulings' words are configuration, checked at startup (issues #867, #37)."""

import tempfile
import tomllib
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from battle import control, wording
from battle.tests.rulings_words import (
    RulingsValue,
    rulings_text,
    with_fixed_words,
)
from common.tests.refusal_scan import literal_refusals, literal_returns
from common.wording import PHRASE_TABLE, sentence_pattern

ROOT = Path(settings.BASE_DIR)
SHIPPED = ROOT / "config" / "battle-rulings.toml"


class LoadRulingsWordingTest(SimpleTestCase):
    """``load_rulings_wording`` refuses a bad file by name, at startup."""

    def write(self, directory: Path, text: str, name: str = "rulings.toml") -> Path:
        path = directory / name
        path.write_text(text, encoding="utf-8")
        return path

    def shipped_with(
        self, table: str, key: str | None, value: RulingsValue | None
    ) -> str:
        """The shipped file's text with one key changed, or dropped (None), or
        with a whole table dropped (``key`` None). A table (a dict) is
        written inline."""
        raw = tomllib.loads(SHIPPED.read_text(encoding="utf-8"))
        if key is None:
            del raw[table]
        elif value is None:
            del raw[table][key]
        else:
            raw[table][key] = value
        return rulings_text(raw)

    def test_the_shipped_file_loads_and_settings_hold_the_named_file(self):
        """The shipped file passes every check; its sentences are Spencer's
        and are not pinned here."""
        wording.load_rulings_wording(SHIPPED)
        self.assertEqual(
            wording.load_rulings_wording(settings.BATTLE_RULINGS_WORDING_FILE),
            settings.BATTLE_RULINGS_WORDING,
        )

    def test_a_bad_file_is_refused_by_name(self):
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            cases = {
                "missing": directory / "absent.toml",
                "not TOML": self.write(
                    directory, "this is = = not toml", "not-toml.toml"
                ),
                "unknown table": self.write(
                    directory,
                    SHIPPED.read_text(encoding="utf-8") + '\n[extra]\nword = "x"\n',
                    "extra-table.toml",
                ),
                "missing table": self.write(
                    directory,
                    self.shipped_with("common", None, None),
                    "no-common.toml",
                ),
            }
            for label, path in cases.items():
                with (
                    self.subTest(label),
                    self.assertRaisesMessage(ImproperlyConfigured, str(path)),
                ):
                    wording.load_rulings_wording(path)
            shipped_log = tomllib.loads(SHIPPED.read_text(encoding="utf-8"))[
                "battle_log"
            ]
            shipped_options = shipped_log["options"]
            shipped_outcomes = shipped_log["classic_outcomes"]
            for label, (table, key, value, message) in {
                "missing key": ("magic_bounds", "heading", None, "missing keys"),
                "unknown key": ("magic_bounds", "headline", "x", "unknown keys"),
                "blank": ("hth_agreement", "heading", "  ", "is not a sentence"),
                "stray name": (
                    "magic_bounds",
                    "log_lifted",
                    "{by} lifts {what} for {name}",
                    "[magic_bounds] log_lifted cannot be filled (KeyError('what'))",
                ),
                "unbalanced brace": (
                    "magic_bounds",
                    "log_lifted",
                    "{by lifts {bounds} for {name}",
                    "[magic_bounds] log_lifted cannot be filled (ValueError(",
                ),
                "nested spec": (
                    "magic_bounds",
                    "none_lifted",
                    "Nothing lifted: {bounds:{zz}}",
                    "[magic_bounds] none_lifted cannot be filled (KeyError('zz'))",
                ),
                "nested spec from an allowed name": (
                    "magic_bounds",
                    "log_lifted",
                    "{by:>{name}} lifts {bounds}",
                    "[magic_bounds] log_lifted has a field that is not a bare name",
                ),
                "attribute access": (
                    "magic_bounds",
                    "log_lifted",
                    "{by.upper} lifts {bounds} for {name}",
                    "[magic_bounds] log_lifted has a field that is not a bare name",
                ),
                "index": (
                    "magic_bounds",
                    "log_lifted",
                    "{by[0]} lifts {bounds} for {name}",
                    # The empty trial value already has no index 0.
                    "[magic_bounds] log_lifted cannot be filled (IndexError(",
                ),
                "conversion": (
                    "magic_bounds",
                    "log_lifted",
                    "{by!r} lifts {bounds} for {name}",
                    "[magic_bounds] log_lifted has a field that is not a bare name",
                ),
                "positional": (
                    "hth_agreement",
                    "pairs_line",
                    "Pairs: {}",
                    "[hth_agreement] pairs_line cannot be filled (IndexError(",
                ),
                # A join that drops the sentence it carries (#90).
                "dropped line": (
                    "tarmar_menu",
                    "yielded",
                    "Moving in Final Movement instead",
                    "[tarmar_menu] yielded must use ['line']",
                ),
                "dropped ruling": (
                    "tarmar_menu",
                    "cost_past_ruling",
                    "{cost}",
                    "[tarmar_menu] cost_past_ruling must use ['past']",
                ),
                "dropped guards": (
                    "tarmar_menu",
                    "dodge",
                    "Dodge: +4 to your Target Number",
                    "[tarmar_menu] dodge must use ['guards']",
                ),
                "option with a stray name": (
                    "battle_log",
                    "options",
                    shipped_options | {"ATTACK": "{name} hits {foe}"},
                    "[battle_log] options.ATTACK cannot be filled (KeyError('foe'))",
                ),
                "option without its figure": (
                    "battle_log",
                    "options",
                    shipped_options | {"ATTACK": "attacks {target}"},
                    "[battle_log] options.ATTACK must use ['name']",
                ),
                "options as a sentence": (
                    "battle_log",
                    "options",
                    "{name} acts",
                    "[battle_log] options is not a table of sentences",
                ),
                "options empty": (
                    "battle_log",
                    "options",
                    {},
                    "[battle_log] options is not a table of sentences",
                ),
                "outcome words as a sentence": (
                    "battle_log",
                    "classic_outcomes",
                    "hits",
                    "[battle_log] classic_outcomes is not a table of phrase lists",
                ),
                "no outcome words": (
                    "battle_log",
                    "classic_outcomes",
                    {},
                    "[battle_log] classic_outcomes: unknown keys [], missing keys "
                    "['failure', 'hits', 'misses', 'success']",
                ),
                "an outcome's words as a sentence": (
                    "battle_log",
                    "classic_outcomes",
                    shipped_outcomes | {"hits": "connects"},
                    "[battle_log] classic_outcomes.hits is not a list of phrases",
                ),
                "an outcome with no words": (
                    "battle_log",
                    "classic_outcomes",
                    shipped_outcomes | {"hits": []},
                    "[battle_log] classic_outcomes.hits is not a list of phrases",
                ),
                "an outcome with a blank word": (
                    "battle_log",
                    "classic_outcomes",
                    shipped_outcomes | {"hits": ["connects", " "]},
                    "[battle_log] classic_outcomes.hits is not a list of phrases",
                ),
                "an outcome's word twice": (
                    "battle_log",
                    "classic_outcomes",
                    shipped_outcomes | {"hits": ["connects", "connects"]},
                    "[battle_log] classic_outcomes.hits gives a phrase twice",
                ),
            }.items():
                path = self.write(directory, self.shipped_with(table, key, value))
                with (
                    self.subTest(label),
                    self.assertRaisesMessage(ImproperlyConfigured, message),
                ):
                    wording.load_rulings_wording(path)

    def test_a_table_of_words_to_look_for_holds_its_own_keys_and_no_others(self):
        """Nothing else would say so: a line whose list is not found is left
        unmarked, or has a word added, with no error."""
        shipped = wording.load_rulings_wording(SHIPPED).battle_log
        tables = [
            entry.name
            for entry in fields(wording.BattleLogWords)
            if PHRASE_TABLE in entry.metadata
        ]
        self.assertEqual(tables, ["classic_outcomes", "told_won", "told_lost"])
        with tempfile.TemporaryDirectory() as scratch:
            for table in tables:
                words = getattr(shipped, table)
                for key in words:
                    others = {name: said for name, said in words.items() if name != key}
                    mistyped = f"{key}z"
                    for held, unknown in (
                        (others, []),
                        (others | {mistyped: words[key]}, [mistyped]),
                    ):
                        path = self.write(
                            Path(scratch), self.shipped_with("battle_log", table, held)
                        )
                        with (
                            self.subTest(table=table, key=key, unknown=unknown),
                            self.assertRaisesMessage(
                                ImproperlyConfigured,
                                f"[battle_log] {table}: unknown keys {unknown}, "
                                f"missing keys {[key]}",
                            ),
                        ):
                            wording.load_rulings_wording(path)

    def test_a_sentence_may_leave_out_a_name(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = self.write(
                Path(scratch),
                self.shipped_with("magic_bounds", "log_lifted", "{by} lifts bounds"),
            )
            loaded = wording.load_rulings_wording(path)
        self.assertEqual(loaded.magic_bounds.log_lifted, "{by} lifts bounds")


class WordsTest(SimpleTestCase):
    """The helpers read the loaded words, never their own copy."""

    def test_lists_and_names_follow_the_configuration(self):
        changed = wording.load_rulings_wording(SHIPPED)
        changed = replace(
            changed,
            common=replace(
                changed.common,
                and_word="und",
                game_master="Spielleiter {name}",
                unknown_figure="niemand",
            ),
        )
        with override_settings(BATTLE_RULINGS_WORDING=changed):
            self.assertEqual(wording.listed(["A", "B", "C"]), "A, B und C")
            self.assertEqual(wording.listed(["A"]), "A")
            self.assertEqual(wording.game_master_name("dm"), "Spielleiter dm")
            self.assertEqual(wording.name_of({1: "Aldwin"}, 2), "niemand")


class NoPlaceholderSentenceTest(SimpleTestCase):
    """A sentence that takes no placeholders is sent unformatted, so it may
    not write a doubled brace (the batch merge of #90 and #97)."""

    def test_a_doubled_brace_in_a_placeholder_free_sentence_is_refused(self):
        from dataclasses import dataclass

        from common.wording import load_wording, sentence

        @dataclass(frozen=True)
        class Words:
            plain: str = sentence()

        @dataclass(frozen=True)
        class Wording:
            common: Words

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "words.toml"
            path.write_text('[common]\nplain = "a {{brace}} here"\n')
            with self.assertRaises(ImproperlyConfigured) as refused:
                load_wording(path, Wording, "WORDS_FILE")
            self.assertIn("doubled brace", str(refused.exception))
            path.write_text('[common]\nplain = "a plain sentence"\n')
            loaded = load_wording(path, Wording, "WORDS_FILE")
            self.assertEqual(loaded.common.plain, "a plain sentence")


class SentencePatternTest(SimpleTestCase):
    """``sentence_pattern`` finds a configured sentence in a line it was filled
    into (the behaviour check reads a Game Master's marks off a player's roll,
    tarmar-studio #194)."""

    def test_the_names_match_any_text_and_the_words_match_themselves(self):
        pattern = sentence_pattern("{dice} stated by a Game Master = {total}")
        self.assertTrue(pattern.search("check: 3d6 stated by a Game Master = 13 > 12"))
        self.assertIsNone(pattern.search("check: 3d6 [4, 4, 4] = 12"))
        self.assertIsNone(pattern.search("3d6 stated by a player = 13"))

    def test_punctuation_in_a_sentence_is_matched_as_written(self):
        pattern = sentence_pattern("{attribute} (named. by a Game Master)")
        self.assertTrue(pattern.search("INT (named. by a Game Master)"))
        self.assertIsNone(pattern.search("INT (named, by a Game Master)"))


class BattleLinesAreConfigurationTest(SimpleTestCase):
    """The battle log's own lines, the roster's notes and who decides for a
    figure read the configuration (issue #136)."""

    def test_no_log_line_is_written_in_code(self):
        self.assertEqual(
            literal_refusals(
                ROOT / "battle" / "services.py",
                {"_control_event", "mint_event"},
                structure_keywords=frozenset({"event_type", "actor"}),
            ),
            [],
        )

    def test_no_note_or_control_line_is_returned_from_code(self):
        self.assertEqual(
            literal_returns(
                ROOT / "battle" / "services.py",
                {"unarmed_attached_line", "unarmed_line", "bare_handed_line"},
            ),
            [],
        )
        self.assertEqual(
            literal_returns(
                ROOT / "battle" / "control.py",
                {
                    "seat_holder_label",
                    "owner_label",
                    "controller_label",
                    "mode_line",
                    "own_control_line",
                    "person_label",
                    "combatant_change_message",
                },
            ),
            [],
        )

    @with_fixed_words
    def test_a_change_of_mode_is_logged_in_the_configured_words(self):
        """One figure's change, the only change there is since #337: to a
        person, named, or to the AI. A guest's battle names its maker as the
        configured guest."""
        battle = SimpleNamespace(created_by_id=None)
        figure = SimpleNamespace(
            display_name="Aldwin", player_id=None, guest_key="", player=None
        )
        figure.control_mode = control.MANUAL
        self.assertEqual(
            control.combatant_change_message(battle, figure, control.MANUAL),
            "control.played_by_hand control.guest_owner Aldwin",
        )
        figure.control_mode = control.AUTOMATIC
        self.assertEqual(
            control.combatant_change_message(battle, figure, control.AUTOMATIC),
            "control.hands_to_ai control.ai_owner Aldwin",
        )
