"""The characters app's refusals and its Game Master's call are configuration
(issue #85).

The field table's reasons for the values only a Game Master sets, the service
refusals that share them, and the phrase that marks a Game Master's override
(on a history line, a check's line, the skill check's options and the line the
sheet's script writes) are read from ``config/characters-refusals.toml``
(``settings.CHARACTERS_REFUSAL_WORDS``). The shipped file is Spencer's to edit,
so these tests pin none of its sentences: they run under fixed words in which
each sentence is its own table and key. Changing the words must not change who
is refused, so both sides are checked under the fixed words too.
"""

import ast
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse

from battle.tests.fixed_refusals import (
    with_fixed_refusals as with_fixed_battle_refusals,
)
from characters import services
from characters.constants import unnamed_character
from characters.help_text import GOVERNS_KEY_SUFFIX, WRITTEN_KEY_SUFFIX
from characters.import_service import CharacterImportError, validate_import_payload
from characters.purse import PurseError, format_purse, given_by_game_master, move_coin
from characters.refusal_words import load_refusal_words, starting_coin_summary
from characters.services import CharacterChangeError
from characters.skill_checks import skill_check
from characters.tests.fixed_refusals import with_fixed_refusals
from characters.tests.test_skill_checks import FacesRoller
from characters.views.characters import skill_check_options_context
from characters.views.mechanics import GAME_MASTER_CALL_NOTE
from common import roles as role_names
from common.test_helpers import BaseTestCase, create_character
from common.tests.refusal_scan import (
    docstrings,
    fixed_words,
    literal_refusals,
    literal_returns,
    literal_words,
)

ROOT = Path(settings.BASE_DIR)

#: The modules whose refusals tarmar-studio #246 moved into the configuration,
#: and the calls in each that hand a player words.
REFUSING_CALLS: dict[str, set[str]] = {
    "characters/equipment_service.py": {"_json_error"},
    "characters/views/equipment.py": {"_json_error"},
    "characters/views/skills.py": {"_json_error"},
    "characters/views/characters.py": {"_json_error"},
    "characters/views/mechanics.py": {"_json_error", "CharacterChangeError"},
    "characters/views/combat.py": {"_json_error"},
    "characters/skill_checks.py": {"CharacterChangeError"},
    "characters/import_service.py": {"CharacterImportError"},
}

#: Where the Game Master's call used to be written out (issue #85), and must
#: not be again: the string constants of every module of the app (docstrings
#: aside, so #18's ``characters/magic.py`` is held to it at the merge), and the
#: script and template text.
PHRASE = "Game Master's call"
PHRASE_SOURCES = tuple(
    path.relative_to(ROOT).as_posix()
    for path in sorted((ROOT / "characters").rglob("*.py"))
    if "tests" not in path.parts
    and "migrations" not in path.parts
    and not path.name.startswith("test")
)
PHRASE_PAGES = (
    "characters/templates/characters/_skill_check_options.html",
    "static/js/mechanics.js",
)


class ShippedRefusalWordsTest(SimpleTestCase):
    def test_the_shipped_file_loads_and_settings_hold_the_named_file(self):
        load_refusal_words(ROOT / "config" / "characters-refusals.toml")
        self.assertEqual(
            load_refusal_words(settings.CHARACTERS_REFUSAL_WORDS_FILE),
            settings.CHARACTERS_REFUSAL_WORDS,
        )


class NothingWrittenInCodeTest(SimpleTestCase):
    def test_the_purse_and_the_constants_write_no_sentence_of_their_own(self):
        """The purse's lines and refusals, the point-buy note, the unnamed
        character and a missing one are configuration (#136)."""
        self.assertEqual(
            literal_refusals(
                ROOT / "characters/purse.py", {"PurseError", "too_long", "move_coin"}
            ),
            [],
        )
        self.assertEqual(
            literal_returns(
                ROOT / "characters/purse.py",
                {
                    "format_purse",
                    "move_coin",
                    "purchase_before_wealth_note",
                    "given_by_game_master",
                    "charge_for_catalog_item",
                    "charge_for_custom_item",
                },
            ),
            [],
        )
        self.assertEqual(
            literal_returns(
                ROOT / "characters/constants.py",
                {"too_long", "point_buy_budget_note", "unnamed_character"},
            ),
            [],
        )
        self.assertEqual(
            literal_refusals(
                ROOT / "characters/views/access.py", {"_json_error", "Http404"}
            ),
            [],
        )

    def test_the_sheets_help_writes_no_sentence_of_its_own(self):
        """Every sentence of ``characters/help_text.py`` is configuration: the
        module fills the rules' numbers and the role names into it (#230).
        Any string literal with a letter is a finding, whichever function or
        call it sits in; only the two key suffixes are structure."""
        self.assertEqual(
            literal_words(
                ROOT / "characters/help_text.py",
                frozenset({GOVERNS_KEY_SUFFIX, WRITTEN_KEY_SUFFIX}),
            ),
            [],
        )

    def test_the_sheets_refusals_write_no_sentence_of_their_own(self):
        """tarmar-studio #246: the equipment, experience, import, skill-check
        and sheet refusals read the configuration, each module's refusing
        calls checked."""
        for module, calls in REFUSING_CALLS.items():
            with self.subTest(module=module):
                self.assertEqual(literal_refusals(ROOT / module, calls), [])

    def test_a_custom_item_is_refused_in_the_configured_words(self):
        """``custom_equipment_item`` returns its refusal beside the item, so
        the second member of each returned pair is read too (#246)."""
        tree = ast.parse((ROOT / "characters/equipment_service.py").read_text())
        (builder,) = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "custom_equipment_item"
        ]
        self.assertEqual(
            [
                node.lineno
                for node in ast.walk(builder)
                if isinstance(node, ast.Return)
                and isinstance(node.value, ast.Tuple)
                and any(fixed_words(element, set()) for element in node.value.elts)
            ],
            [],
        )

    def test_no_field_reason_is_a_literal(self):
        self.assertEqual(
            literal_refusals(
                ROOT / "characters/services.py", {"_game_master", "_said"}
            ),
            [],
        )

    def test_the_rolled_choices_and_the_fallback_read_the_configuration(self):
        """``ROLL_FIXED_REASONS`` holds readers, not sentences, and
        ``field_refusal`` returns no words of its own."""
        tree = ast.parse((ROOT / "characters/services.py").read_text())
        (table,) = [
            node
            for node in tree.body
            if isinstance(node, ast.AnnAssign)
            and getattr(node.target, "id", None) == "ROLL_FIXED_REASONS"
        ]
        assert table.value is not None
        (mapping,) = [
            node for node in ast.walk(table.value) if isinstance(node, ast.Dict)
        ]
        self.assertFalse(
            [value for value in mapping.values if fixed_words(value, set())]
        )
        (refusal,) = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "field_refusal"
        ]
        self.assertFalse(
            [
                node.lineno
                for node in ast.walk(refusal)
                if isinstance(node, ast.Return)
                and node.value is not None
                and fixed_words(node.value, set())
            ]
        )

    def test_the_phrase_is_written_nowhere_but_the_configuration(self):
        for name in PHRASE_SOURCES:
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
            skipped = docstrings(tree)
            written = [
                node.lineno
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and PHRASE in node.value
                and node not in skipped
            ]
            with self.subTest(source=name):
                self.assertEqual(written, [])
        for name in PHRASE_PAGES:
            with self.subTest(page=name):
                self.assertNotIn(PHRASE, (ROOT / name).read_text(encoding="utf-8"))


@with_fixed_refusals
class TheWordsFollowTheConfigurationTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.player = self.create_user(username="words-player")
        self.game_master = self.create_dm(username="words-gm")

    def test_the_purse_prints_and_refuses_in_the_configured_words(self):
        """The purse's line, its refusal and a gift read the configuration
        (#136); who is refused is unchanged."""
        character = create_character(self.player, name="Wren")
        line = move_coin(character, Decimal(5), reason="a find")
        self.assertEqual(line, f"purse.received 5 {format_purse(character)} a find")
        self.assertTrue(format_purse(character).startswith("purse."))
        with self.assertRaisesMessage(PurseError, "purse.not_enough "):
            move_coin(character, Decimal(-1_000_000), reason="a castle")
        self.assertEqual(
            given_by_game_master(2, "Rope"),
            "purse.given_by_game_master purse.quantity_of Rope 2",
        )
        self.assertEqual(unnamed_character(), "constants.unnamed_character")

    def test_an_import_and_the_starting_coin_read_the_configured_words(self):
        """tarmar-studio #246 and #258: an import's refusal and the starting
        coin's one line are the configuration's."""
        with self.assertRaisesMessage(
            CharacterImportError, "import_service.not_an_object"
        ):
            validate_import_payload([])
        self.assertEqual(
            starting_coin_summary(None),
            "purse.undecided_starting_coin_summary purse.undecided_coin",
        )
        self.assertEqual(starting_coin_summary(40), "purse.starting_coin_summary 40")

    @with_fixed_battle_refusals
    def test_the_sheet_and_the_create_page_show_the_configured_words(self):
        """tarmar-studio #246: the words the sheet and the create page took out
        of their templates are the configuration's, each where it stands. The
        way back to the battle setup and its note are the setup's own
        configured words (``battle.return_links``, tarmar-studio #427)."""
        character = create_character(self.player, name="Ivo", equipment=[])
        self.login_as(self.player)
        setup_url = "/tarmar/battles/setup/1/"
        sheet = self.client.get(
            f"{reverse('characters:edit', args=[character.pk])}?next={setup_url}"
        )
        self.assertContains(
            sheet,
            f'<a href="{setup_url}" class="button" id="setup-return-link">'
            "&larr; return_link.setup</a>",
            html=True,
        )
        self.assertContains(sheet, "pages.public_choice")
        self.assertContains(
            sheet, '<p class="no-equipment">pages.no_equipment</p>', html=True
        )
        self.assertContains(
            sheet, '<option value="">pages.select_item</option>', html=True
        )
        self.assertRegex(
            sheet.content.decode(),
            r'id="workbench-survival-preview">pages\.survival_target_varies \S+<',
        )
        create = self.client.get(f"/tarmar/characters/create/?next={setup_url}")
        self.assertContains(
            create,
            f'<a href="{setup_url}" id="setup-return-link">'
            "&larr; return_link.setup</a>",
            html=True,
        )
        self.assertContains(create, "pages.public_choice")
        self.assertContains(
            create,
            '<span class="setup-return-note">return_link.setup_note</span>',
            html=True,
        )
        self.assertContains(create, f"pages.private_choice {role_names.DMS}")
        self.assertContains(
            create, "<legend>pages.visibility_question</legend>", html=True
        )
        self.assertContains(
            sheet,
            '<span class="setup-return-note">return_link.setup_note</span>',
            html=True,
        )
        self.assertContains(
            sheet,
            '<span id="visibility-badge" class="status-badge visibility-private">'
            "pages.visibility_private</span>",
            html=True,
        )

    def test_whose_sheet_it_is_and_who_sees_it_are_the_configured_words(self):
        """tarmar-studio #246: a viewer who cannot edit reads the configured
        note, and the badge says Public in the configuration's word wherever it
        stands (the sheet and the character list)."""
        character = create_character(self.player, name="Ona", is_public=True)
        onlooker = self.create_user(username="words-onlooker")
        self.login_as(onlooker)
        sheet = self.client.get(reverse("characters:edit", args=[character.pk]))
        self.assertContains(
            sheet,
            f'<span class="visibility-note">pages.viewing_someone_elses '
            f"{role_names.DMS} {self.player.username}</span>",
            html=True,
        )
        self.assertContains(
            sheet,
            '<span id="visibility-badge" class="status-badge visibility-public">'
            "pages.visibility_public</span>",
            html=True,
        )
        self.switch_to(self.player)
        listing = self.client.get(reverse("characters:list"))
        self.assertContains(
            listing,
            '<span class="status-badge visibility-public">'
            "pages.visibility_public</span>",
            html=True,
        )

    def test_a_field_reason_is_the_configured_one(self):
        self.assertEqual(
            services.field_refusal("is_dragonborn"),
            "services.dragonborn_game_master_only",
        )
        self.assertEqual(
            services.field_refusal("provenance_class"), "services.field_provenance"
        )
        self.assertEqual(
            services.field_refusal("height_roll"), "services.roll_fixed_height"
        )
        self.assertEqual(
            services.field_refusal("import_notice"),
            "services.nobody_sets import_notice",
        )

    def test_a_player_is_refused_in_the_configured_words_and_a_game_master_is_not(
        self,
    ):
        character = create_character(self.player, name="Aldwin")
        with self.assertRaisesMessage(
            CharacterChangeError, "services.pools_game_master_only"
        ):
            services.set_current_pools(character.pk, fatigue=10)
        done = services.set_current_pools(
            character.pk, fatigue=10, is_game_master=True, actor=self.game_master
        )
        self.assertEqual(done.character.current_fatigue, 10)

    def test_a_history_note_marks_the_game_masters_call(self):
        note = services.check_attribute("strength", 22, is_game_master=True)
        self.assertIn("common.the_game_masters_call", note)
        self.assertEqual(services.check_attribute("strength", 12, False), "")

    def test_a_check_line_and_its_answer_mark_the_call(self):
        reader = create_character(
            self.player,
            name="Dain",
            intelligence=10,
            skills={"literacy": 3},
            literacy_roll=18,
            literacy_rolled=True,
        )
        check = skill_check(
            reader, "literacy", is_game_master=True, roller=FacesRoller(3, 3)
        )
        self.assertTrue(
            check.line.endswith(" (common.a_game_masters_call: not known to read)")
        )
        self.login_as(self.game_master)
        response = self.post_json(
            reverse("characters:skill_check", args=[reader.pk]), {"skill": "Literacy"}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            response.json()["check"][GAME_MASTER_CALL_NOTE],
            " (common.a_game_masters_call: not known to read)",
        )
        options = render_to_string(
            "characters/_skill_check_options.html",
            skill_check_options_context(reader),
        )
        self.assertIn("not known to read; common.a_game_masters_call", options)
