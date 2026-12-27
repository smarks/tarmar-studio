"""The template -> JavaScript boundary on the character edit page (issue #63).

The page's ~1,100 lines of client logic used to be an inline <script>, with
Django values interpolated straight into JavaScript expressions. It now lives
in static/js/character-edit.js and reads one json_script block. That block is
the entire contract between the two halves: every key here is something the
extracted module dereferences by name on load, so a dropped or renamed key
breaks a feature silently, with an `undefined` URL and no error until a fetch
lands on the wrong endpoint.
"""

import json
import re
from dataclasses import asdict, fields
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.utils.html import escape

from characters.constants import CHARACTER_TEXT_LIMITS
from characters.models import Character, character_field_options
from characters.refusal_words import refusal_words as characters_refusal_words
from characters.refusal_words import unknown_starting_coin
from characters.skill_rules import skill_rules
from characters.skills import (
    DEFAULT_RUN_YEARS,
    MAX_EXPERIENCE_YEARS_PER_RUN,
    aging_escalation_note,
    next_aging_change_after_age,
    survival_targets,
)
from characters.views.characters import (
    AGING_PREVIEW_HORIZON_STAGE,
    aging_preview_horizon_age,
    character_number_limits,
)
from common.roles import GAME_MASTER
from common.test_helpers import BaseTestCase

CHARACTER_DEFAULTS = {
    "strength": 12,
    "dexterity": 12,
    "intelligence": 12,
    "wisdom": 12,
    "constitution": 12,
    "charisma": 12,
    "appearance_roll": "3",
    "height_roll": "3",
    "weight_roll": "3",
    "fatigue_roll": 7,
}

# Every key static/js/character-edit.js reads off the config object.
EXPECTED_KEYS = {
    "canSetItemModifiers",
    # The rows holding the weapon in hand and the shield in use (#804, #846).
    "weaponInHandIndex",
    "shieldInUseIndex",
    # The default weapon's checkbox, its words and its refusals (#525).
    "defaultWeaponIndex",
    "defaultWeaponRefusals",
    "defaultWeaponLabel",
    "weaponNotes",
    # A Game Master's allocate controls stay at no free points (#770), and
    # an idle shield's row says why (review of #804).
    "canGrantSkillPoints",
    "shieldIdleReason",
    "updateFieldUrl",
    "addYearsUrl",
    "allocateUrl",
    "renameSkillUrl",
    "currentAge",
    "currentYears",
    "defaultRunYears",
    "maxRunYears",
    "maxExperienceLogEntries",
    "survivalDice",
    "survivalTargets",
    "trackLabels",
    "agingByAge",
    "agingHorizonAge",
    "agingEscalationNote",
    "catalogUrl",
    "equipmentAddUrl",
    "equipmentUpdateUrl",
    "equipmentRemoveUrl",
    "equipmentBulkRemoveUrl",
    "equipmentTogglePackUrl",
    "initialEquipment",
    "packDropped",
    "markDeadUrl",
    # Each text field's limit, for the inputs the script builds (#928).
    "textLimits",
    # And each number input's bound (#938).
    "numberLimits",
    "reviveUrl",
    "rollFatigueUrl",
    "rollLiteracyUrl",
    "ruleLiteracyUrl",
    "dismissImportNoticeUrl",
    "setPoolsUrl",
    "canEdit",
    "setVisibilityUrl",
    # The Weapon select's choices, in the panel's configured words (#297).
    "weaponChoice",
    "weaponChoiceInHand",
    # What a roll or a pick says when a save before it was not kept, so it
    # was not sent (issue #255 review).
    "earlierSaveNotKept",
    # What an unset starting coin repaints as, the configured phrase (#160).
    "unknownStartingCoin",
    # The survival preview, the equipment list's empty state and item picker,
    # and the missing cause of death, in the configured words (#246).
    "survivalTarget",
    "survivalTargetVaries",
    "noEquipment",
    "selectItem",
    "causeOfDeathRequired",
    # The visibility badge's two words, as the toggle repaints it (#246).
    "visibilityPublic",
    "visibilityPrivate",
}


class CharacterEditConfigBlockTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.user = self.create_user("player")
        self.character = Character.objects.create(
            user=self.user,
            name="Config Testwright",
            skills={"sword": 3},
            equipment=[{"item_id": "dagger", "quantity": 1}],
            free_skill_points=2,
            **CHARACTER_DEFAULTS,
        )
        self.login_as(self.user)
        self.response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.html = self.response.content.decode()

    def _config(self):
        match = re.search(
            r'<script id="character-edit-config" type="application/json">(.*?)</script>',
            self.html,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "the page has no #character-edit-config block")
        assert match is not None
        return json.loads(match.group(1))

    def test_config_block_carries_exactly_the_keys_the_module_reads(self):
        self.assertEqual(set(self._config()), EXPECTED_KEYS)

    def test_the_unset_coin_is_the_configured_phrase(self):
        """Issue #160: the script repaints an unset coin in the server's
        words, not ones it builds."""
        self.assertEqual(self._config()["unknownStartingCoin"], unknown_starting_coin())

    def test_the_scripts_words_are_the_configured_ones(self):
        """tarmar-studio #246: what the script writes on its own is sent to it
        from the configuration, never typed into it."""
        pages = characters_refusal_words().pages
        config = self._config()
        self.assertEqual(
            {
                key: config[key]
                for key in (
                    "survivalTarget",
                    "survivalTargetVaries",
                    "noEquipment",
                    "selectItem",
                    "causeOfDeathRequired",
                    "visibilityPublic",
                    "visibilityPrivate",
                )
            },
            {
                "survivalTarget": pages.survival_target,
                "survivalTargetVaries": pages.survival_target_varies,
                "noEquipment": pages.no_equipment,
                "selectItem": pages.select_item,
                "causeOfDeathRequired": (
                    characters_refusal_words().views_characters.cause_of_death_required
                ),
                "visibilityPublic": pages.visibility_public,
                "visibilityPrivate": pages.visibility_private,
            },
        )

    def test_config_urls_point_at_this_character(self):
        config = self._config()
        pk = self.character.pk
        self.assertEqual(
            config["updateFieldUrl"], f"/tarmar/characters/{pk}/update-field/"
        )
        self.assertEqual(config["addYearsUrl"], f"/tarmar/characters/{pk}/add-years/")
        self.assertEqual(
            config["allocateUrl"], f"/tarmar/characters/{pk}/allocate-skill/"
        )
        self.assertEqual(
            config["renameSkillUrl"], f"/tarmar/characters/{pk}/rename-skill/"
        )
        self.assertEqual(
            config["equipmentAddUrl"], f"/tarmar/characters/{pk}/equipment/add/"
        )
        self.assertEqual(
            config["equipmentUpdateUrl"], f"/tarmar/characters/{pk}/equipment/update/"
        )
        self.assertEqual(
            config["equipmentRemoveUrl"], f"/tarmar/characters/{pk}/equipment/remove/"
        )
        self.assertEqual(
            config["equipmentBulkRemoveUrl"],
            f"/tarmar/characters/{pk}/equipment/bulk-remove/",
        )
        self.assertEqual(
            config["equipmentTogglePackUrl"],
            f"/tarmar/characters/{pk}/equipment/toggle-pack/",
        )
        self.assertEqual(config["markDeadUrl"], f"/tarmar/characters/{pk}/mark-dead/")
        self.assertEqual(config["textLimits"], CHARACTER_TEXT_LIMITS)
        self.assertEqual(config["numberLimits"], character_number_limits())
        self.assertEqual(config["reviveUrl"], f"/tarmar/characters/{pk}/revive/")
        self.assertEqual(
            config["rollLiteracyUrl"], f"/tarmar/characters/{pk}/roll-literacy/"
        )
        self.assertEqual(
            config["ruleLiteracyUrl"], f"/tarmar/characters/{pk}/rule-literacy/"
        )
        self.assertEqual(
            config["dismissImportNoticeUrl"],
            f"/tarmar/characters/{pk}/dismiss-import-notice/",
        )
        self.assertEqual(
            config["setVisibilityUrl"], f"/tarmar/characters/{pk}/set-visibility/"
        )
        self.assertEqual(config["setPoolsUrl"], f"/tarmar/characters/{pk}/set-pools/")
        # The catalog is shared, not per-character.
        self.assertEqual(config["catalogUrl"], "/tarmar/characters/equipment/catalog/")

    def test_config_carries_the_rules_tables_python_owns(self):
        """The aging and survival numbers are the loaded canon's (issue #70)."""
        config = self._config()
        self.assertEqual(config["survivalTargets"], survival_targets())
        self.assertEqual(config["survivalDice"], skill_rules().survival_roll.dice)
        self.assertEqual(config["agingHorizonAge"], aging_preview_horizon_age())
        self.assertEqual(
            config["agingEscalationNote"],
            aging_escalation_note(aging_preview_horizon_age()),
        )
        self.assertEqual(config["defaultRunYears"], DEFAULT_RUN_YEARS)
        self.assertEqual(config["maxRunYears"], MAX_EXPERIENCE_YEARS_PER_RUN)
        # Aging change points keyed by the age they land at, 3-letter attrs.
        # Every age at which the cumulative totals move, through the preview
        # horizon (issue #163) -- the canon's aging escalates by formula past
        # its table, so very old characters get real numbers too.
        expected = {}
        scan_age = 16
        while True:
            change = next_aging_change_after_age(scan_age, AGING_PREVIEW_HORIZON_STAGE)
            if change is None:
                break
            change_age, penalties = change
            expected[str(change_age)] = {
                attr[:3]: value for attr, value in penalties.items()
            }
            scan_age = change_age
        self.assertEqual(config["agingByAge"], expected)

    def test_config_aging_preview_covers_ages_past_the_tabulated_data(self):
        """Past age 68 aging is formula-driven, and still previewed (issue #163)."""
        config = self._config()
        # Age 72 is the first change point past the aging table's last column.
        self.assertIn("72", config["agingByAge"])
        self.assertEqual(
            config["agingByAge"]["72"],
            {"str": -3, "dex": -3, "con": -3, "int": -1, "wis": -1},
        )
        # In the table's order, as every tabulated stage is (issue #70): the
        # page iterates the object as it arrives.
        self.assertEqual(
            list(config["agingByAge"]["72"]), ["str", "dex", "int", "wis", "con"]
        )
        self.assertEqual(list(config["agingByAge"]["40"]), ["str", "dex", "con"])
        # Nothing is precomputed past the horizon.
        self.assertTrue(
            all(int(age) <= aging_preview_horizon_age() for age in config["agingByAge"])
        )

    def test_config_carries_the_characters_current_state(self):
        config = self._config()
        self.assertEqual(config["currentAge"], self.character.age)
        self.assertEqual(config["currentYears"], self.character.experience_years)
        self.assertEqual(config["initialEquipment"], self.character.equipment)
        self.assertEqual(config["packDropped"], self.character.pack_dropped)
        # The CSRF token left this block in issue #338: base.html carries it
        # once, in a meta tag, for every page.
        self.assertIn('<meta name="csrf-token" content="', self.html)
        # The owner opened this page, so it renders editable.
        self.assertIs(config["canEdit"], True)

    def test_config_block_precedes_the_script_that_reads_it(self):
        """character-edit.js parses the block at load, so order is load-bearing."""
        self.assertLess(
            self.html.index('id="character-edit-config"'),
            self.html.index("js/character-edit.js"),
            "the config block must render before character-edit.js",
        )

    def test_api_js_and_autosave_js_load_before_character_edit_js(self):
        """character-edit.js calls postWithCsrf and initAutosave as bare globals.

        api.js publishes the first from <head>; autosave.js the second from
        this template's extra_js block. Reverse either order and the page
        throws ReferenceError before a single handler binds.
        """
        self.assertLess(
            self.html.index("js/api.js"), self.html.index("js/character-edit.js")
        )
        self.assertLess(
            self.html.index("js/autosave.js"), self.html.index("js/character-edit.js")
        )

    def test_a_hostile_equipment_note_cannot_escape_the_config_block(self):
        """json_script escapes < > &, so stored markup stays data.

        This is the property that replaced hand-quoting values into a
        JavaScript string literal; a note like `</script><script>...` used to
        be the kind of thing that could close the block early.
        """
        self.character.equipment = [
            {"item_id": "custom", "name": "</script><script>alert(1)</script>"}
        ]
        self.character.save()
        html = self.client.get(
            f"/tarmar/characters/{self.character.pk}/"
        ).content.decode()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("\\u003C", html)


# The Attack Resolution panel's own block (issue #101). Deliberately separate
# from the one above: attack-panel.js is a separate module, and folding its
# keys into the character-edit block would weaken that block's set-equality
# assertion into "the keys some module on this page reads". ``words`` is the
# breakdown's configured wording (issue #297).
ATTACK_PANEL_EXPECTED_KEYS = {"attackUrl", "maxCombatLogEntries", "words"}
ATTACK_PANEL_SCRIPT = Path(settings.BASE_DIR) / "static" / "js" / "attack-panel.js"
#: The breakdown words attack-panel.js's Jest tests draw the panel in.
JEST_BREAKDOWN_WORDS = (
    Path(settings.BASE_DIR)
    / "static"
    / "js"
    / "__tests__"
    / "fixtures"
    / "attack-breakdown-words.json"
)
#: The panel words character-edit.js's Jest tests draw the Weapon select in.
JEST_PANEL_WORDS = (
    Path(settings.BASE_DIR)
    / "static"
    / "js"
    / "__tests__"
    / "fixtures"
    / "attack-panel-words.json"
)
SHEET_TEMPLATES_DIR = (
    Path(settings.BASE_DIR) / "characters" / "templates" / "characters"
)
#: The templates that print the panel's and the tiles' words: the sheet, and
#: the Recent attacks line the attack endpoint renders too.
SHEET_TEMPLATES = (
    SHEET_TEMPLATES_DIR / "character_edit.html",
    SHEET_TEMPLATES_DIR / "_combat_log_entry.html",
)


def reads_word(source: str, prefix: str, name: str) -> bool:
    """Whether ``source`` names ``prefix.name`` whole: ``resolve_failed`` is
    not read by a script that reads only ``resolve_failed_because``."""
    return re.search(rf"\b{re.escape(prefix)}\.{re.escape(name)}\b", source) is not None


class AttackPanelConfigBlockTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.user = self.create_user("attacker")
        self.character = Character.objects.create(
            user=self.user,
            name="Panel Testwright",
            skills={"sword": 3},
            equipment=[
                {"item_id": "saber", "quantity": 1},
                {"item_id": "backpack", "quantity": 1},
            ],
            **CHARACTER_DEFAULTS,
        )
        self.login_as(self.user)
        self.response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.html = self.response.content.decode()

    def _config(self):
        match = re.search(
            r'<script id="attack-panel-config" type="application/json">(.*?)</script>',
            self.html,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "the page has no #attack-panel-config block")
        assert match is not None
        return json.loads(match.group(1))

    def test_config_block_carries_exactly_the_keys_the_module_reads(self):
        self.assertEqual(set(self._config()), ATTACK_PANEL_EXPECTED_KEYS)

    def test_the_attack_url_points_at_this_character(self):
        self.assertEqual(
            self._config()["attackUrl"],
            f"/tarmar/characters/{self.character.pk}/attack/",
        )
        # The token comes from base.html's meta tag now, not this block.
        self.assertIn('<meta name="csrf-token" content="', self.html)

    def test_the_breakdown_is_written_in_the_configured_words(self):
        """Issue #297: the rows attack-panel.js prints are configuration."""
        self.assertEqual(
            self._config()["words"],
            asdict(characters_refusal_words().attack_breakdown),
        )

    def test_the_jest_fixture_is_the_configured_breakdown_words(self):
        """A key added, dropped or reworded in the TOML fails here, not as a
        Jest suite drawing the panel in words the page no longer has."""
        self.assertEqual(
            json.loads(JEST_BREAKDOWN_WORDS.read_text(encoding="utf-8")),
            asdict(characters_refusal_words().attack_breakdown),
        )

    def test_the_script_reads_every_breakdown_word(self):
        script = ATTACK_PANEL_SCRIPT.read_text(encoding="utf-8")
        unread = [
            word_field.name
            for word_field in fields(characters_refusal_words().attack_breakdown)
            if not reads_word(script, "WORDS", word_field.name)
        ]
        self.assertEqual(unread, [])

    def test_the_panel_and_the_tiles_print_every_configured_word(self):
        """Issue #297: the panel's labels and the combat tiles' titles and
        lines are configuration, each key drawn by the sheet."""
        template = "\n".join(
            path.read_text(encoding="utf-8") for path in SHEET_TEMPLATES
        )
        words = characters_refusal_words()
        unprinted = [
            f"{context_name}.{word_field.name}"
            for context_name, table in (
                ("attack_panel_words", words.attack_panel),
                ("combat_tile_words", words.combat_tiles),
            )
            for word_field in fields(table)
            if not reads_word(template, context_name, word_field.name)
        ]
        self.assertEqual(unprinted, [])
        for word_field in fields(words.combat_tiles):
            self.assertContains(
                self.response, escape(getattr(words.combat_tiles, word_field.name))
            )
        for name in ("heading", "weapon_label", "resolve_button", "no_attacks"):
            self.assertContains(
                self.response, escape(getattr(words.attack_panel, name))
            )

    def test_the_weapon_choices_are_the_configured_words(self):
        """Issue #297: the sheet writes the Weapon select, and character-edit.js
        rewrites it after an equipment change, in the same configured words."""
        words = characters_refusal_words().attack_panel
        weapon = self.response.context["attack_weapons"][0]
        self.assertTrue(weapon["in_hand"])
        self.assertContains(
            self.response,
            escape(
                words.weapon_choice_in_hand.format(
                    name=weapon["name"],
                    weapon_class=weapon["weapon_class"],
                    damage=weapon["damage"],
                    length=weapon["length"],
                )
            ),
        )
        match = re.search(
            r'<script id="character-edit-config" type="application/json">(.*?)</script>',
            self.html,
            re.DOTALL,
        )
        assert match is not None
        edit_config = json.loads(match.group(1))
        self.assertEqual(edit_config["weaponChoice"], words.weapon_choice)
        self.assertEqual(edit_config["weaponChoiceInHand"], words.weapon_choice_in_hand)

    def test_the_jest_fixture_is_the_configured_panel_words(self):
        self.assertEqual(
            json.loads(JEST_PANEL_WORDS.read_text(encoding="utf-8")),
            asdict(characters_refusal_words().attack_panel),
        )

    def test_config_block_precedes_the_script_that_reads_it(self):
        self.assertLess(
            self.html.index('id="attack-panel-config"'),
            self.html.index("js/attack-panel.js"),
        )

    def test_api_js_loads_before_attack_panel_js(self):
        """attack-panel.js calls postWithCsrf and uiNotify as bare globals."""
        self.assertLess(
            self.html.index("js/api.js"), self.html.index("js/attack-panel.js")
        )

    def test_a_weapon_whose_damage_does_not_parse_is_not_offered(self):
        """Club, cestus, lasso, torch, bola: real class, no rollable damage.

        Offering one and then refusing it would be a trap, so the select omits
        it and a footnote names it — the player is told why rather than left
        hunting for a weapon they can see in their pack.
        """
        self.character.equipment = [
            {"item_id": "saber", "quantity": 1},
            {"item_id": "club", "quantity": 1},
            {"item_id": "bola", "quantity": 1},
        ]
        self.character.save()
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.assertEqual(
            [weapon["item_id"] for weapon in response.context["attack_weapons"]],
            ["saber"],
        )
        self.assertEqual(
            response.context["attack_gm_adjudicated_weapons"], ["Club", "Bola"]
        )
        self.assertContains(response, f"damage varies, the {GAME_MASTER} adjudicates")

    def test_no_footnote_when_every_weapon_is_resolvable(self):
        """The footnote is rendered hidden, so an equipment change can show it
        without a reload (issue #339, item 24)."""
        self.assertEqual(self.response.context["attack_gm_adjudicated_weapons"], [])
        self.assertContains(
            self.response,
            '<p class="attack-footnote" id="attack-gm-adjudicated" hidden>',
        )

    def test_the_footnote_shows_even_when_nothing_is_resolvable(self):
        """A character carrying only a club gets the explanation, not silence."""
        self.character.equipment = [{"item_id": "club", "quantity": 1}]
        self.character.save()
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.assertEqual(response.context["attack_weapons"], [])
        self.assertContains(response, "attack-no-weapons")
        self.assertContains(response, "attack-gm-adjudicated")

    def test_only_catalog_weapons_with_a_class_are_offered(self):
        """The select's options are server-rendered, so its values are trusted.

        A custom item and a non-weapon are both in this character's equipment;
        neither may appear, because the endpoint would refuse them.
        """
        self.character.equipment = [
            {"item_id": "saber", "quantity": 1},
            {"item_id": "backpack", "quantity": 1},
            {"item_id": "arrows_20", "quantity": 20},
            {"item_id": "improvised club", "quantity": 1, "category": "weapons"},
        ]
        self.character.save()
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        offered = response.context["attack_weapons"]
        self.assertEqual([weapon["item_id"] for weapon in offered], ["saber"])
        self.assertEqual(offered[0]["index"], 0)

    def test_each_choice_says_how_long_the_weapon_is_beside_its_damage(self):
        """Long, medium or short as the catalog has it, and nothing for a bow,
        which has none (#369)."""
        self.character.equipment = [
            {"item_id": item_id, "quantity": 1}
            for item_id in ("great_sword", "broadsword", "dagger", "longbow")
        ]
        self.character.save()
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        words = characters_refusal_words().attack
        offered = response.context["attack_weapons"]
        self.assertEqual(
            [weapon["length"] for weapon in offered],
            [
                *(
                    words.choice_length.format(length=length)
                    for length in ("long", "medium", "short")
                ),
                "",
            ],
        )
        for weapon in offered:
            with self.subTest(weapon=weapon["item_id"]):
                self.assertContains(
                    response, escape(f"{weapon['damage']}{weapon['length']})")
                )

    def test_the_option_value_is_the_equipment_index_not_a_position_in_the_list(self):
        """A weapon after a non-weapon still carries its own equipment index."""
        self.character.equipment = [
            {"item_id": "backpack", "quantity": 1},
            {"item_id": "saber", "quantity": 1},
        ]
        self.character.save()
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.assertEqual(response.context["attack_weapons"][0]["index"], 1)

    def test_the_panel_says_so_when_there_is_nothing_to_swing(self):
        """The form is still rendered, hidden, for a weapon added later to
        appear in without a reload (issue #339, item 24)."""
        self.character.equipment = [{"item_id": "backpack", "quantity": 1}]
        self.character.save()
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.assertEqual(response.context["attack_weapons"], [])
        self.assertContains(response, '<p class="no-weapons" id="attack-no-weapons">')
        self.assertContains(
            response, '<div class="attack-form" id="attack-form" hidden>'
        )
        self.assertNotContains(response, "reload the page")

    def test_with_a_weapon_the_note_is_hidden_and_the_form_shown(self):
        self.assertContains(self.response, '<div class="attack-form" id="attack-form">')
        self.assertContains(self.response, 'id="attack-no-weapons" hidden>')

    def test_the_combat_tiles_show_the_two_previously_export_only_numbers(self):
        """dex_modifier / dodge_modifier were computed and exported, never shown."""
        self.assertIn('id="dex-combat-mod"', self.html)
        self.assertIn('id="dodge-modifier"', self.html)


class SkillsListEmptyStateTest(BaseTestCase):
    """The page and character-edit.js say the same thing about no skills.

    They said different things (issue #338 item 3): the server-rendered page
    read "No skills yet. Roll experience years to gain skills." and the list
    character-edit.js rebuilt after a term read "No skills yet. Add an
    experience term to gain skills." Which sentence a reader met depended on
    whether they had reloaded since. The list is now rendered only by
    characters/_skills_list.html, for the page and for the add-years
    response, so the sentence lives there alone.
    """

    def test_the_sentence_lives_in_the_partial_and_nowhere_in_the_module(self):
        partial = (
            Path(settings.BASE_DIR)
            / "characters"
            / "templates"
            / "characters"
            / "_skills_list.html"
        ).read_text()
        module = (
            Path(settings.BASE_DIR) / "static" / "js" / "character-edit.js"
        ).read_text()

        match = re.search(r'<p class="no-skills">([^<]+)</p>', partial)
        assert match is not None, "_skills_list.html has no .no-skills paragraph"
        self.assertNotIn(match.group(1).strip(), module)
        self.assertNotIn("no-skills", module.replace(".no-skills", ""))


class EquipmentListEmptyStateTest(BaseTestCase):
    """The page and character-edit.js say the same thing about no equipment.

    The sentence was typed into both files (issue #338 item 20), then kept in
    the module's NO_EQUIPMENT_TEXT and checked against the template; now both
    read the one configured sentence (tarmar-studio #246) and neither types
    it.
    """

    def test_the_template_and_the_module_read_one_configured_sentence(self):
        template = (
            Path(settings.BASE_DIR)
            / "characters"
            / "templates"
            / "characters"
            / "character_edit.html"
        ).read_text()
        module = (
            Path(settings.BASE_DIR) / "static" / "js" / "character-edit.js"
        ).read_text()

        self.assertIn(
            '<p class="no-equipment">{{ character_pages_words.no_equipment }}</p>',
            template,
        )
        self.assertIn(
            "const NO_EQUIPMENT_TEXT = CHARACTER_EDIT_CONFIG.noEquipment;", module
        )
        sentence = characters_refusal_words().pages.no_equipment
        self.assertNotIn(sentence, template)
        self.assertNotIn(sentence, module)


class EditableChoiceCellsFollowTheModelTest(BaseTestCase):
    """The sheet's selects list the model's choices, not a copy of them.

    character_edit.html used to type the options out (issue #338 item 5), so
    a choice added to Character reached the page only when somebody
    remembered this template. These tests read the model and check the page
    against it, so they move when the model does.
    """

    CHOICE_FIELDS = ("provenance_class", "location", "wealth_level")

    def setUp(self):
        super().setUp()
        self.user = self.create_user("chooser")
        self.character = Character.objects.create(
            user=self.user, name="Choice Testwright", **CHARACTER_DEFAULTS
        )
        # A Game Master sees every select; a player's provenance and wealth
        # are read-only (issue #749).
        self.login_as(self.create_dm("chooser-gm"))
        self.html = self.client.get(
            f"/tarmar/characters/{self.character.pk}/"
        ).content.decode()

    def _options(self, field):
        block = re.search(
            rf'data-field="{field}">\s*<select[^>]*>(.*?)</select>',
            self.html,
            re.DOTALL,
        )
        self.assertIsNotNone(block, f"no select rendered for {field}")
        assert block is not None
        return re.findall(
            r'<option value="([^"]*)"[^>]*>([^<]*)</option>', block.group(1)
        )

    def test_every_choice_field_offers_exactly_the_canons_rows(self):
        """The select lists the loaded canon's rows, the one statement of a
        field's options (issue #66)."""
        for field in self.CHOICE_FIELDS:
            with self.subTest(field=field):
                options = character_field_options(field)
                self.assertIsNotNone(options, f"{field} has no options")
                assert options is not None
                self.assertEqual(self._options(field), list(options.items()))

    def test_the_characters_own_value_is_the_selected_option(self):
        for field in self.CHOICE_FIELDS:
            with self.subTest(field=field):
                value = getattr(self.character, field)
                self.assertIn(
                    f'<option value="{value}" selected>',
                    self.html,
                    f"{field} does not preselect {value!r}",
                )

    def test_a_reader_who_cannot_edit_sees_the_label_and_no_select(self):
        other = self.create_user("onlooker")
        self.logout()
        self.login_as(other)
        self.character.is_public = True
        self.character.save()
        html = self.client.get(
            f"/tarmar/characters/{self.character.pk}/"
        ).content.decode()

        self.assertNotIn('data-field="location"', html)
        self.assertIn(self.character.location, html)


class _NumberInputs(HTMLParser):
    """Each number input's ``min`` and ``max``, keyed by its id or name."""

    def __init__(self) -> None:
        super().__init__()
        self.bounds: dict[str, tuple[str | None, str | None]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "input" and attributes.get("type") == "number":
            key = attributes.get("id") or attributes.get("name") or ""
            self.bounds[key] = (attributes.get("min"), attributes.get("max"))


class NumberInputBoundsTest(BaseTestCase):
    """The sheet's number inputs stop at the server's bounds (issue #938).

    The limits are patched to numbers no template would carry by chance, so
    an input that shows them read them from ``number_limits`` rather than
    from a number typed into the template.
    """

    ODD = {
        "equipment_quantity": 997,
        "equipment_weight": 1003,
        "equipment_modifier": 11,
        "armor_stops": 12,
        "armor_dex_penalty": 13,
        "check_difficulty": 41,
        "check_total_minimum": 3,
        "check_total_maximum": 14,
        "mana_grant": 101,
        "defender_dodge_minimum": 2,
        "defender_dodge_maximum": 15,
        "situational": 21,
        "cast_total_minimum": 4,
        "cast_total_maximum": 17,
    }

    def test_every_bounded_input_reads_the_map(self):
        game_master = self.create_dm(username="bounds-gm")
        character = Character.objects.create(
            user=game_master,
            name="Bounds Testwright",
            skills={"sword": 3},
            equipment=[{"item_id": "dagger", "quantity": 1}],
            **CHARACTER_DEFAULTS,
        )
        self.login_as(game_master)
        with mock.patch(
            "characters.views.characters.character_number_limits",
            return_value=self.ODD,
        ):
            page = self.client.get(f"/tarmar/characters/{character.pk}/")
        parser = _NumberInputs()
        parser.feed(page.content.decode())
        odd = self.ODD
        expected = {
            "skill-check-difficulty": ("0", odd["check_difficulty"]),
            "total": (odd["check_total_minimum"], odd["check_total_maximum"]),
            "cast-spell-total": (odd["cast_total_minimum"], odd["cast_total_maximum"]),
            "amount": (-odd["mana_grant"], odd["mana_grant"]),
            "attack-stops": ("0", odd["armor_stops"]),
            "attack-dodge": (
                odd["defender_dodge_minimum"],
                odd["defender_dodge_maximum"],
            ),
            "attack-situational": (-odd["situational"], odd["situational"]),
            "custom-weight": ("0", odd["equipment_weight"]),
            "custom-stops": ("0", odd["armor_stops"]),
            "custom-dex-penalty": (-odd["armor_dex_penalty"], "0"),
        }
        for key, (minimum, maximum) in expected.items():
            with self.subTest(input=key):
                self.assertEqual(parser.bounds.get(key), (str(minimum), str(maximum)))
