"""The words of choosing a school, learning a spell, granting mana and casting
are configuration (tarmar-studio #194).

``characters/magic.py`` used to write its refusals and history lines in Python.
They are the ``[magic]`` table of ``config/characters-refusals.toml``, and the
three refusals every roll off the board shares (a dead or unconscious
character, an unrecorded attribute, a stated total the dice cannot make) are
its ``[skill_checks]`` table. The shipped file is Spencer's to edit, so these
tests pin none of its sentences: they run under fixed words, in which each
sentence is its own table and key followed by the names it fills, so a
sentence that reached the player proves which key it came from and what filled
it. The cast's own lines are tested beside the cast, in ``test_story_cast.py``.
"""

import ast
import json
import re
import tempfile
from collections.abc import Iterable
from dataclasses import fields
from pathlib import Path
from typing import get_type_hints

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import SimpleTestCase
from django.urls import reverse
from tarmar_engine.spells import SPELLS

from battle.magic_rules import CASTING_DICE, magic_schools
from battle.tests.magic_fixtures import seated_schools
from characters.magic import (
    MAX_MANA_GRANT,
    MAX_MANA_POOL,
    cast_in_story,
    choose_school,
    grant_mana,
    learn_spell,
)
from characters.models import (
    magic_school_refusal,
    validate_magic_school_roll,
    validate_spells,
)
from characters.refusal_words import (
    CharactersRefusalWords,
    MagicWords,
    SkillChecksWords,
    load_refusal_words,
    refusal_words,
)
from characters.rules import DiceRollRules
from characters.services import CharacterChangeError
from characters.skill_checks import (
    attribute_check,
    attribute_not_recorded,
    check_stated_total,
    skill_check,
    unconscious_refusal,
)
from characters.skills import MAX_SKILL_POINTS, format_skill_level
from characters.tests.fixed_refusals import with_fixed_refusals
from common.test_helpers import BaseTestCase, create_character
from common.tests.refusal_scan import (
    imported_words,
    literal_words,
    misplaced_joiners,
    writers,
)

ROOT = Path(settings.BASE_DIR)

#: A spell of the Elemental school, and the school and roll that open it, in
#: the invented table ``seated_schools`` seats: roll 23 opens Usual (Elemental,
#: Mending) and roll 90 opens Rarer (Passage, Control, Sky).
SPELL = SPELLS["fire_missile"]
USUAL_ROLL = 23
RARER_ROLL = 90
RARER_SCHOOLS = "Passage, Control, Sky"

#: What ``characters/magic.py`` may import as words from another project
#: module: the casting roll's dice, a rule of the canon in dice notation, and
#: the record's attribute fields with their short names, which the sheet and
#: the rules key on. None is a sentence. Any other imported string, or
#: container of strings, is wording kept outside the configuration.
IMPORTED_STRUCTURE = frozenset({"CASTING_DICE", "CORE_ATTRIBUTE_FIELDS"})

#: The joiners ``characters/help_text.py`` writes between its configured
#: sentences, by function: a space, or a semicolon between the items of a list.
#: A joiner added, in a listed function or another, fails the scan, and so
#: does one taken away until this is lowered (tarmar-studio #261).
HELP_TEXT_WRITE = {
    "_attribute_help": (" ", " "),
    "_checks_help": (" ",),
    "_fatigue_part": (" ", " "),
    "_free_skill_points_help": (" ",),
    "_location_help": (" ",),
    "_movement_help": ("; ",),
    "_origin_grants": (" ", " ", "; "),
    "_wealth_level_help": (" ",),
}

#: The strings with a letter that ``characters/magic.py`` may still write: the
#: aim's dice, a rule of the engine in dice notation, and the name of the
#: attribute whose absence ``attribute_not_recorded`` words.
MAGIC_STRUCTURE = frozenset({"3d6", "dexterity"})

#: The record's own methods that take field names or keys as their positional
#: arguments, so a name handed to one is a key, not words (#261).
MODELS_KEY_READERS = frozenset(
    {
        "_any_missing",
        "_carried_indices",
        "_held_index",
        "_sum_armor_field",
        "_sum_armor_field_with",
        "_sum_weapon_mod",
    }
)

#: The identifier-shaped strings ``characters/models.py`` writes where no key
#: stands that are still structure: the table's name in the database, an
#: index's name, and the encumbrance badge's class while the level is unknown.
MODELS_STRUCTURE = frozenset(
    {"accounts_character", "char_deleted_created_idx", "unknown"}
)

#: The skill a literacy check is recorded under, a key of the record.
SKILL_CHECKS_STRUCTURE = frozenset({"literacy"})

#: The suffixes of the help keys ``characters/help_text.py`` reads entries by.
HELP_TEXT_STRUCTURE = frozenset({"_governs", "_help"})

#: The words, and joiners where ``_joins_where_it_may`` allows none, each
#: place of ``characters/models.py`` and ``characters/skill_checks.py`` still
#: writes, by its qualified name (#261): the other record validators and
#: properties, the model's fields and choices, the sheet's lines and the skill
#: check's refusals and outcomes, left for the wider sweeps (tarmar-studio
#: #162, #246, #441), none of them about a school, a spell or mana. A string
#: shaped like a name counts as words unless it stands where a key stands
#: (``common.tests.refusal_scan``), so a state the sheet prints ("unhurt") is
#: counted; a few counted here are structure of other shapes (``Meta``'s
#: ordering and index, ``user``'s model path, ``_DEMON_DIE_CHAIN``'s pattern).
#: Any word added, in a listed place or a new one, fails the scan, and so does
#: any taken away until the record is lowered.
MODELS_WRITE = {
    "CHARACTER_CHOICE_FIELDS": ("No", "Yes"),
    "Character.Meta.indexes": ("-created_at",),
    "Character.Meta.ordering": ("-created_at",),
    "Character.PEOPLES": ("Human", "Human", "Kanu", "Kanu"),
    "Character.SHIELD_BESIDE_TWO_HANDED": (
        "Not in use: the weapon in hand takes both hands, so no shield counts",
    ),
    "Character.__str__": (" (", ")"),
    "Character.apply_experience_run": (
        "+1 ",
        "skill point",
        "spell point",
        "Failed survival check as a ",
        "_",
        " ",
        " at age ",
    ),
    "Character.background_summary": (
        "Consult ",
        " for starting coin",
        " starting coin",
        " (",
        "'s figure)",
        "origin ",
        " (",
        ", the ",
        "'s ruling)",
        "provenance ",
        " (",
        ")",
        "wealth ",
        ", ",
        "; ",
        " (not rolled)",
    ),
    "Character.clean_field_value": (
        "Name cannot be empty",
        "Name",
        "Name may contain letters, numbers, spaces, hyphens, underscores, periods, and apostrophes only",
        "1",
        "0",
        " must be yes or no",
        " must be one of: ",
        " must be die faces 1 to 6, joined by dots for a chain of 1s and 6s: 4, or 6.6.2",
        "Value is required",
        "Invalid number",
        "Value must be positive",
        "Value must be ",
        " or more",
        "Value must be ",
        " or fewer",
    ),
    "Character.encumbrance_badge_classes": ("load-", " load-heaviest"),
    "Character.is_dragonborn": ("No", "Yes"),
    "Character.literacy_result": (
        "Literate",
        "Illiterate",
        " (",
        "'s ruling)",
        "Roll cleared; the ",
        " decides",
        "Not rolled",
        "Rolled ",
        " − ",
        "Literate (rolled ",
        " ≤ ",
        ")",
        "Illiterate (rolled ",
        " > ",
        ")",
    ),
    "Character.literacy_summary": (", ",),
    "Character.maker_skill_level": ("maker skill",),
    "Character.movement_restriction_label": (" (", ")"),
    "Character.people": ("Human", "Human"),
    "Character.pools": (" is not complete: ",),
    "Character.status": (
        "Deleted & Deceased",
        "Deleted",
        "Deceased",
        "Incomplete",
        "Played",
        "Ready",
    ),
    "Character.status_css_class": (
        "status-deleted",
        "status-dead",
        "incomplete-mark",
        "status-played",
        "status-ready",
    ),
    "Character.user": ("accounts.User",),
    "CurrentCondition.pools_text": ("Fatigue ", "/", ", Body ", "/"),
    "CurrentCondition.state": (
        "dead",
        " ",
        "unconscious; survival save each turn (",
        " ≤ CON ",
        ")",
        "unconscious",
        "unhurt",
        "hurt, no penalty yet",
    ),
    "CurrentCondition.summary": (" (", ")"),
    "DIE_ROLL_FIELDS": ("Height", "Weight"),
    "NEEDS_ATTRIBUTES": ("needs attributes",),
    "NEEDS_FATIGUE_ROLL": ("needs Fatigue roll",),
    "_DEMON_DIE_CHAIN": ("^(?:[16]\\.)*[1-6]$",),
    "mana_owed_text": (", owes ",),
    "mana_pool_text": ("Mana ", "/"),
    "validate_attribute_maximum": ("Attribute max is ",),
    "validate_combat_log_size": (
        "Combat log must be a list of resolved-attack entries.",
        "Too many combat log entries (",
        "); max is ",
        ".",
    ),
    "validate_equipment_size": (
        "Equipment must be a list of item objects.",
        "Too many equipment items (",
        "); max is ",
        ".",
    ),
    "validate_experience_log_size": (
        "Experience log must be a list of term entries.",
        "Too many experience entries (",
        "); max is ",
        ".",
    ),
    "validate_fatigue_roll": ("The Fatigue roll",),
    "validate_history_size": (
        "History must be a list of change entries.",
        "Too many history entries (",
        "); max is ",
        ".",
    ),
    "validate_literacy_roll": ("The literacy roll",),
    "validate_skills_size": (
        "Skills must be an object mapping skill name to points.",
        "Too many skills (",
        "); max is ",
        ".",
    ),
    "validate_starting_age": (
        "Every character starts at ",
        ", so the age must be at least ",
        "; ",
        " was given",
    ),
}
SKILL_CHECKS_WRITE = {
    "AttributeCheck.line": (
        " ",
        " ",
        " injured",
        " ",
        "≤",
        ">",
        " check, ",
        " ",
        " ",
        " (",
        "): ",
        "passes",
        "fails",
    ),
    "ILLITERATE_REASON": (
        "This character failed the literacy check, the check to be literate at all, and cannot read; only a ",
        " can call for a Literacy check",
    ),
    "SkillCheck.line": (
        " ",
        " = ",
        " check: ",
        " ",
        " ",
        " ",
        " level",
        " ",
        " focus",
        " ",
        " injured",
        " = ",
        " (",
        ")",
        " vs ",
        ": ",
        " (",
        ")",
    ),
    "attribute_check": (
        "unconscious",
        "Unknown attribute: ",
        "Only a ",
        " can set a modifier or state the dice",
        "modifier must be a whole number from -",
        " to ",
    ),
    "literacy_unsettled_reason": (
        " (or, at ",
        ", ruled)",
        "This character's literacy check has not been rolled",
        ", so nothing says they can read; only a ",
        " can call for a Literacy check until it is",
    ),
    "skill_check": (
        "not known to read",
        "unconscious",
        "Unknown skill: ",
        "Luck is not rolled as a check: once per session per level, after seeing a roll, add its level to that roll",
        "Only a ",
        " can set the difficulty, name the attribute or state the dice",
        "Unknown attribute: ",
        "No rule names the attribute ",
        " rides on; a ",
        " names one for the check",
        "Difficulty must be between 0 and ",
        "natural ",
        "success",
        "failure",
        "success",
        "failure",
    ),
}


def _joins_where_it_may(
    node: ast.Constant, parents: dict[ast.AST, ast.AST], function: str
) -> bool:
    """Whether a string with no letter in it sits where structure may sit: the
    comma that lists (the receiver of ``.join``) and the brackets of
    ``_parenthesised`` (the one place a configured note is put in
    parentheses). A format spec such as ``+d`` is never read."""
    parent = parents.get(node)
    if (
        node.value == ", "
        and isinstance(parent, ast.Attribute)
        and parent.attr == "join"
    ):
        return True
    return function == "_parenthesised" and node.value in {" (", ")"}


def _table_of(words_type: type) -> str:
    """The attribute of ``CharactersRefusalWords`` that holds ``words_type``."""
    (table,) = [
        name
        for name, hint in get_type_hints(CharactersRefusalWords).items()
        if hint is words_type
    ]
    return table


def keys_read(paths: Iterable[Path], words_type: type) -> set[str]:
    """The keys of ``words_type`` the code at ``paths`` reads from its table.

    A key counts only read off the table itself: ``refusal_words().magic.key``,
    or ``words.key`` where ``words`` was bound to the table, or is a parameter
    annotated with its type, in the same function (#261). An attribute of the
    same name read off anything else is not the key.
    """
    table = _table_of(words_type)
    read: set[str] = set()
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        scopes: list[ast.AST] = [
            tree,
            *(
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            ),
        ]
        for scope in scopes:
            holders = {
                name.id
                for node in ast.walk(scope)
                if isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == table
                for target in node.targets
                for name in ast.walk(target)
                if isinstance(name, ast.Name)
            }
            if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
                holders.update(
                    argument.arg
                    for argument in (*scope.args.args, *scope.args.kwonlyargs)
                    if argument.annotation is not None
                    and words_type.__name__ in ast.unparse(argument.annotation)
                )
            read.update(
                node.attr
                for node in ast.walk(scope)
                if isinstance(node, ast.Attribute)
                and (
                    (isinstance(node.value, ast.Attribute) and node.value.attr == table)
                    or (isinstance(node.value, ast.Name) and node.value.id in holders)
                )
            )
    return read


class NothingWrittenInCodeTest(SimpleTestCase):
    maxDiff = None

    def test_magic_writes_no_words_of_its_own(self):
        """Every string with a letter left in ``characters/magic.py`` is
        structure."""
        self.assertEqual(
            literal_words(ROOT / "characters/magic.py", MAGIC_STRUCTURE), []
        )

    def test_magic_imports_no_wording(self):
        """A sentence kept in another module and imported by name is as much
        written in code as one written in ``magic.py``."""
        self.assertEqual(
            sorted(
                set(imported_words(ROOT / "characters/magic.py")) - IMPORTED_STRUCTURE
            ),
            [],
        )

    def test_magic_joins_only_where_a_joiner_may_sit(self):
        self.assertEqual(
            misplaced_joiners(ROOT / "characters/magic.py", _joins_where_it_may), []
        )

    def test_a_joiner_is_structure_only_where_it_joins(self):
        """The commas and brackets that join configured sentences are allowed
        by where they sit, not by what they say."""
        source = (
            "def _parenthesised(note):\n"
            "    return f' ({note}){note:+d}'\n"
            "def elsewhere(note):\n"
            "    return ', '.join(note) + ', ' + ' (' + note + ')' + ' = '\n"
        )
        with tempfile.TemporaryDirectory() as scratch:
            module = Path(scratch) / "joiners.py"
            module.write_text(source, encoding="utf-8")
            found = misplaced_joiners(module, _joins_where_it_may)
        self.assertEqual(
            found,
            [f"4 (elsewhere): {text!r}" for text in (", ", " (", ")", " = ")],
        )

    def test_the_record_writes_words_only_where_this_sweep_left_them(self):
        """``characters.models``' check of a school, of a school roll and of its
        spells read their refusals from the configuration; every place that
        still writes words is counted, and none of them is about magic."""
        self.assertEqual(
            writers(
                ROOT / "characters/models.py",
                _joins_where_it_may,
                MODELS_STRUCTURE,
                MODELS_KEY_READERS,
            ),
            MODELS_WRITE,
        )

    def test_the_skill_check_writes_words_only_where_this_sweep_left_them(self):
        self.assertEqual(
            writers(
                ROOT / "characters/skill_checks.py",
                _joins_where_it_may,
                SKILL_CHECKS_STRUCTURE,
            ),
            SKILL_CHECKS_WRITE,
        )

    def test_every_key_of_the_tables_is_read_somewhere(self):
        """A key nothing reads is a sentence nobody can see reworded. Read off
        its own table in the code, not as text, so neither a comment nor an
        attribute of the same name on something else can count."""
        paths = [
            path
            for path in (ROOT / "characters").rglob("*.py")
            if "tests" not in path.parts
            and "migrations" not in path.parts
            and path.name != "refusal_words.py"
        ]
        for words_type in (MagicWords, SkillChecksWords):
            read = keys_read(paths, words_type)
            for word_field in fields(words_type):
                with self.subTest(table=words_type.__name__, key=word_field.name):
                    self.assertIn(word_field.name, read)

    def test_a_key_counts_only_read_off_its_table(self):
        """An attribute named like a key on anything else is not the key
        (#261)."""
        key, other_key, third_key = (field.name for field in fields(MagicWords)[:3])
        table = _table_of(MagicWords)
        source = (
            f"def unrelated(thing):\n    return thing.{key}\n"
            f"def held(words):\n    words = refusal_words().{table}\n"
            f"    return words.{other_key}\n"
            f"def given(words: MagicWords):\n    return words.{third_key}\n"
        )
        with tempfile.TemporaryDirectory() as scratch:
            module = Path(scratch) / "keys.py"
            module.write_text(source, encoding="utf-8")
            self.assertEqual(
                keys_read([module], MagicWords) & {key, other_key, third_key},
                {other_key, third_key},
            )

    def test_the_sheets_help_joins_only_where_it_did(self):
        """``characters/help_text.py`` writes no sentence (``test_refusal_words``
        holds it to that); the spaces and semicolons that join its configured
        sentences are the joiners it writes, by function, and no other (#261)."""
        self.assertEqual(
            writers(
                ROOT / "characters/help_text.py",
                _joins_where_it_may,
                HELP_TEXT_STRUCTURE,
            ),
            HELP_TEXT_WRITE,
        )


class LoaderRequiresTheNamesTest(SimpleTestCase):
    """A sentence that drops a name carrying part of the line stops the server
    at startup (``common.wording``), not a player's cast."""

    def load_without(self, key: str, name: str) -> None:
        shipped = (ROOT / "config" / "characters-refusals.toml").read_text(
            encoding="utf-8"
        )
        broken = "\n".join(
            re.sub(rf"\{{{name}\}}", "", line) if line.startswith(f"{key} =") else line
            for line in shipped.splitlines()
        )
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "refusals.toml"
            path.write_text(broken, encoding="utf-8")
            with self.assertRaisesMessage(ImproperlyConfigured, f"must use ['{name}']"):
                load_refusal_words(path)

    def test_a_roll_to_hit_that_drops_who_rolled_it_is_refused(self):
        self.load_without("hit_landed", "rolled_by")
        self.load_without("hit_missed", "rolled_by")

    def test_a_stated_roll_that_drops_its_total_is_refused(self):
        self.load_without("stated_dice", "total")


@with_fixed_refusals
class SchoolWordsTest(BaseTestCase):
    """Choosing a school: each refusal and each history line."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_schools())
        self.words = refusal_words().magic
        self.owner = self.create_user("school-words-player")
        self.character = create_character(self.owner, name="Chooser")

    def refused(self, school: str, *, is_game_master: bool = False) -> str:
        with self.assertRaises(CharacterChangeError) as refused:
            choose_school(self.character, school, is_game_master=is_game_master)
        return str(refused.exception)

    def test_a_school_already_held(self):
        self.character.magic_school = "Control"
        self.assertEqual(
            self.refused("Control", is_game_master=True),
            self.words.school_already_held.format(school="Control"),
        )

    def test_a_player_chooses_only_after_the_roll_and_only_once(self):
        self.assertEqual(self.refused("Control"), self.words.school_roll_first)
        self.character.magic_school_roll = USUAL_ROLL
        self.character.magic_school = "Mending"
        self.assertEqual(
            self.refused("Elemental"),
            self.words.school_already_chosen.format(held="Mending"),
        )

    def test_a_player_may_not_name_a_school_the_roll_did_not_open(self):
        self.character.magic_school_roll = RARER_ROLL
        self.assertEqual(
            self.refused("Elemental"),
            self.words.school_not_opened.format(
                roll=RARER_ROLL, label="Rarer", schools=RARER_SCHOOLS
            ),
        )

    def test_the_history_line_names_the_school_and_a_game_masters_choice(self):
        self.character.magic_school_roll = RARER_ROLL
        line = choose_school(self.character, "Control", is_game_master=False)
        self.assertEqual(
            line,
            self.words.school_change_line.format(
                held=self.words.unchosen, school="Control"
            ),
        )
        outside = choose_school(self.character, "Elemental", is_game_master=True)
        self.assertEqual(
            outside,
            self.words.school_change_line.format(held="Control", school="Elemental")
            + f" ({self.words.game_master_school_outside_roll.format(label='Rarer')})",
        )
        unrolled = create_character(self.owner, name="Unrolled")
        self.assertEqual(
            choose_school(unrolled, "Mending", is_game_master=True),
            self.words.school_change_line.format(
                held=self.words.unchosen, school="Mending"
            )
            + f" ({self.words.game_master_school_no_roll})",
        )

    def test_the_record_refuses_a_school_the_canon_does_not_name(self):
        table = magic_schools()
        assert table is not None, "seated_schools seats the invented table"
        self.assertEqual(
            magic_school_refusal("Necromancy"),
            self.words.not_a_named_school.format(
                school="Necromancy", schools=", ".join(table.schools)
            ),
        )
        with seated_schools(None):
            self.assertEqual(magic_school_refusal("Sky"), self.words.no_schools_named)
            self.assertEqual(
                self.refused("Sky", is_game_master=True), self.words.no_schools_named
            )

    def test_the_record_refuses_a_school_roll_no_d100_makes(self):
        with self.assertRaises(ValidationError) as refused:
            validate_magic_school_roll(0)
        self.assertEqual(
            refused.exception.messages,
            [self.words.school_roll_range.format(top=100, value=0)],
        )

    def test_the_sheet_answers_with_the_configured_refusal_and_keeps_the_line(self):
        url = reverse("characters:choose_school", args=[self.character.pk])
        self.login_as(self.owner)
        refused = self.post_json(url, {"school": "Control"})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], self.words.school_roll_first)
        self.character.magic_school_roll = RARER_ROLL
        self.character.save()
        chosen = self.post_json(url, {"school": "Control"})
        self.assertEqual(chosen.status_code, 200, chosen.content)
        self.character.refresh_from_db()
        self.assertEqual(
            self.character.history[-1]["new"],
            self.words.school_change_line.format(
                held=self.words.unchosen, school="Control"
            ),
        )


@with_fixed_refusals
class LearnWordsTest(BaseTestCase):
    """Learning a spell: each refusal, the history line and a Game Master's
    notes."""

    def setUp(self):
        super().setUp()
        self.enterContext(seated_schools())
        self.words = refusal_words().magic
        self.owner = self.create_user("learn-words-player")
        self.character = create_character(
            self.owner,
            name="Learner",
            free_skill_points=2,
            magic_school_roll=12,
            magic_school="Elemental",
        )

    def refused(self, spell_key: str, points: int = 1, **options) -> str:
        options.setdefault("is_game_master", False)
        with self.assertRaises(CharacterChangeError) as refused:
            learn_spell(self.character, spell_key, points, **options)
        return str(refused.exception)

    def test_an_unknown_spell(self):
        self.assertEqual(
            self.refused("wish"), self.words.unknown_spell.format(spell_key="wish")
        )

    def test_no_points_and_too_many(self):
        self.assertEqual(self.refused(SPELL.key, 0), self.words.invest_at_least_one)
        self.assertEqual(
            self.refused(SPELL.key, MAX_SKILL_POINTS + 1, is_game_master=True),
            self.words.spell_points_at_most.format(max_points=MAX_SKILL_POINTS),
        )

    def test_a_player_short_of_free_points(self):
        self.assertEqual(
            self.refused(SPELL.key, 3),
            self.words.not_enough_free_points.format(
                spell=SPELL.name, points=3, free=2
            ),
        )
        self.assertEqual(self.character.free_skill_points, 2)

    def test_the_history_line(self):
        line = learn_spell(self.character, SPELL.key, 2, is_game_master=False)
        self.assertEqual(
            line,
            self.words.learn_line.format(
                spell=SPELL.name, held=0, points=2, mastery=format_skill_level(2)
            ),
        )

    def test_a_game_master_teaching_outside_the_school_is_noted_in_the_words(self):
        self.character.magic_school = ""
        line = learn_spell(self.character, SPELL.key, is_game_master=True)
        outside = self.words.game_master_outside_school.format(
            school=self.words.unchosen
        )
        self.assertEqual(
            line,
            self.words.learn_line.format(
                spell=SPELL.name, held=0, points=1, mastery=format_skill_level(1)
            )
            + f" ({outside})",
        )

    def test_the_record_refuses_a_spell_it_cannot_hold(self):
        for value, expected in (
            ([], self.words.spells_not_a_table),
            ({"wish": 1}, self.words.unknown_spell.format(spell_key="wish")),
            (
                {SPELL.key: "many"},
                self.words.spell_points_not_whole.format(spell_key=SPELL.key),
            ),
            (
                {SPELL.key: MAX_SKILL_POINTS + 1},
                self.words.spell_points_out_of_range.format(
                    spell_key=SPELL.key, max_points=MAX_SKILL_POINTS
                ),
            ),
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError) as bad:
                validate_spells(value)
            self.assertEqual(bad.exception.messages, [expected])

    def test_the_sheet_answers_with_the_configured_refusal_and_keeps_the_line(self):
        url = reverse("characters:learn_spell", args=[self.character.pk])
        self.login_as(self.owner)
        refused = self.post_json(url, {"spell": SPELL.key, "points": 3})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(
            refused.json()["error"],
            self.words.not_enough_free_points.format(
                spell=SPELL.name, points=3, free=2
            ),
        )
        learned = self.post_json(url, {"spell": SPELL.key})
        self.assertEqual(learned.status_code, 200, learned.content)
        self.character.refresh_from_db()
        self.assertEqual(
            self.character.history[-1]["new"],
            self.words.learn_line.format(
                spell=SPELL.name, held=0, points=1, mastery=format_skill_level(1)
            ),
        )


@with_fixed_refusals
class GrantManaWordsTest(BaseTestCase):
    """Granting mana: each refusal and the history line."""

    def setUp(self):
        super().setUp()
        self.words = refusal_words().magic
        self.character = create_character(
            self.create_user("grant-words-player"),
            name="Granted",
            free_spell_points=6,
            mana_spent=4,
        )

    def refused(self, amount: int, *, is_game_master: bool = True) -> str:
        with self.assertRaises(CharacterChangeError) as refused:
            grant_mana(self.character, amount, is_game_master=is_game_master)
        return str(refused.exception)

    def test_a_player_is_refused(self):
        self.assertEqual(
            self.refused(3, is_game_master=False), self.words.grant_game_master_only
        )

    def test_nothing_and_too_much_at_once(self):
        expected = self.words.grant_out_of_range.format(limit=MAX_MANA_GRANT)
        self.assertEqual(self.refused(0), expected)
        self.assertEqual(self.refused(MAX_MANA_GRANT + 1), expected)

    def test_a_pool_outside_what_the_record_holds(self):
        self.assertEqual(
            self.refused(-7),
            self.words.pool_cannot_go.format(before=6, after=-1),
        )
        self.character.free_spell_points = MAX_MANA_POOL - 1
        self.assertEqual(
            self.refused(2),
            self.words.pool_cannot_go.format(
                before=MAX_MANA_POOL - 1, after=MAX_MANA_POOL + 1
            ),
        )

    def test_a_pool_below_the_mana_spent(self):
        self.assertEqual(
            self.refused(-3),
            self.words.pool_below_spent.format(before=6, spent=4, after=3),
        )

    def test_the_history_line(self):
        self.assertEqual(
            grant_mana(self.character, 2, is_game_master=True),
            self.words.grant_line.format(before=6, after=8),
        )


@with_fixed_refusals
class SharedRefusalWordsTest(BaseTestCase):
    """The refusals every roll off the board shares, as ``skill_checks`` words
    them."""

    def setUp(self):
        super().setUp()
        self.words = refusal_words().skill_checks
        self.owner = self.create_user("shared-words-player")
        self.character = create_character(self.owner, name="Rolled")

    def test_a_dead_character_and_an_unconscious_one(self):
        self.character.is_alive = False
        self.assertEqual(
            unconscious_refusal(self.character),
            self.words.dead.format(name="Rolled"),
        )
        self.character.is_alive = True
        self.character.fatigue_damage = self.character.fatigue
        self.assertEqual(
            unconscious_refusal(self.character),
            self.words.unconscious.format(name="Rolled"),
        )

    def test_a_game_masters_stated_dice_and_named_attribute_are_the_configured_words(
        self,
    ):
        """The marks a player's line never carries (#843) are two sentences."""
        stated = attribute_check(
            self.character, "constitution", stated_total=13, is_game_master=True
        )
        self.assertIn(self.words.stated_dice.format(dice="3d6", total=13), stated.line)
        modified = attribute_check(
            self.character, "constitution", modifier=-2, is_game_master=True
        )
        self.assertIn(
            f" {self.words.modifier_set_by.format(modifier='-2')}", modified.line
        )
        named = skill_check(
            self.character,
            "stealth",
            attribute="wisdom",
            stated_total=10,
            is_game_master=True,
        )
        self.assertIn(
            self.words.stated_dice.format(dice=named.dice, total=10), named.line
        )
        self.assertIn(f" ({self.words.named_by.format(attribute='WIS')})", named.line)

    def test_a_stated_cast_prints_its_dice_in_the_configured_words(self):
        self.character.free_spell_points = 6
        self.character.spells = {SPELL.key: 1}
        cast = cast_in_story(
            self.character, SPELL.key, is_game_master=True, stated_total=9
        )
        self.assertEqual(
            cast.dice, self.words.stated_dice.format(dice=CASTING_DICE, total=9)
        )

    def test_the_sheet_sends_its_script_the_stated_dice_sentence(self):
        """``static/js/mechanics.js`` fills this sentence rather than writing
        its own."""
        self.login_as(self.owner)
        page = self.client.get(reverse("characters:edit", args=[self.character.pk]))
        block = re.search(
            r'<script id="mechanics-config"[^>]*>(.*?)</script>',
            page.content.decode(),
            re.DOTALL,
        )
        assert block is not None, "the sheet carries its mechanics configuration"
        self.assertEqual(
            json.loads(block.group(1))["statedDice"], self.words.stated_dice
        )

    def test_an_attribute_nobody_recorded(self):
        self.assertEqual(
            attribute_not_recorded("dexterity"),
            self.words.attribute_not_recorded.format(attribute="Dexterity"),
        )

    def test_a_stated_total_the_dice_cannot_make(self):
        with self.assertRaises(CharacterChangeError) as refused:
            check_stated_total(DiceRollRules("3d6"), 19)
        self.assertEqual(
            str(refused.exception),
            self.words.stated_total_range.format(dice="3d6", minimum=3, maximum=18),
        )
