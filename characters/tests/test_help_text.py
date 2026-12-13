"""Tests for inline help icons on the character edit page (issue #7) and on
the creation page (tarmar-studio #199, #201)."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import fields
from html.parser import HTMLParser
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from battle.tests.rulings_words import with_fixed_words
from characters.constants import CORE_ATTRIBUTE_FIELDS
from characters.help_text import (
    GOVERNS_KEY_SUFFIX,
    WRITTEN_KEY_SUFFIX,
    _written_help,
    help_text,
)
from characters.models import Character
from characters.refusal_words import (
    CASTING_DICE_NAME,
    SURVIVAL_SAVE_DICE_NAME,
    HelpTextWords,
    refusal_words,
)
from characters.rules import character_rules
from characters.skill_rules import skill_rules
from characters.templatetags.character_help import help_for
from characters.templatetags.dice_display import signed
from characters.tests.fixed_refusals import FIXED_REFUSALS, with_fixed_refusals
from common.number_words import number_in_words
from common.role_names import ROLE_PLACEHOLDERS
from common.roles import AI_GAME_MASTER, DM, GAME_MASTER
from common.rolling import parse_dice_specification
from common.test_helpers import BaseTestCase

CREATE_URL = "/tarmar/characters/create/"


class HelpForTagTest(TestCase):
    def test_returns_empty_string_for_unknown_key(self):
        self.assertEqual(help_for("nonexistent-key"), "")

    def test_renders_disclosure_for_known_key(self):
        html = str(help_for("strength"))
        self.assertIn("<details", html)
        self.assertIn('class="help"', html)
        self.assertIn("<summary", html)
        self.assertIn(help_text()["strength"], html)

    def test_aria_label_is_humanized(self):
        html = str(help_for("armor_dex_penalty"))
        self.assertIn('aria-label="Help for armor dex penalty"', html)

    def test_the_button_is_named_for_the_label_on_screen_when_given(self):
        html = str(help_for("armor_dex_penalty", "Armor DEX Penalty"))
        self.assertIn('aria-label="Help for Armor DEX Penalty"', html)

    def test_the_disclosure_carries_its_key(self):
        html = str(help_for("armor_dex_penalty", "Armor DEX Penalty"))
        self.assertIn('data-help="armor_dex_penalty"', html)


class CharacterEditHelpIconsTest(BaseTestCase):
    """Help icons appear next to each game-specific label."""

    def setUp(self):
        super().setUp()
        self.user = self.create_user("help-user")
        self.character = Character.objects.create(
            user=self.user,
            name="Help Test",
            strength=10,
            dexterity=10,
            intelligence=10,
            wisdom=10,
            constitution=10,
            charisma=10,
            appearance_roll="3",
            height_roll="3",
            weight_roll="3",
            fatigue_roll=7,
        )

    def _get_page(self):
        self.login_as(self.user)
        return self.client.get(f"/tarmar/characters/{self.character.pk}/")

    def test_core_attribute_headers_have_help(self):
        body = self._get_page().content.decode()
        # Each attribute label is followed by its help disclosure body text.
        for key in (
            "strength",
            "dexterity",
            "intelligence",
            "wisdom",
            "constitution",
            "charisma",
        ):
            self.assertIn(help_text()[key], body, msg=f"missing help body for {key}")

    def test_derived_attributes_have_help(self):
        body = self._get_page().content.decode()
        self.assertIn(help_text()["fatigue"], body)
        self.assertIn(help_text()["body"], body)

    def test_injury_thresholds_have_help(self):
        body = self._get_page().content.decode()
        self.assertIn(help_text()["injury_thresholds"], body)
        self.assertIn(help_text()["survival_save"], body)

    def test_body_help_matches_the_injury_rules(self):
        """Zero Body is unconscious; dying starts at minus half (issue #130)."""
        body_help = help_text()["body"]
        self.assertIn("unconscious", body_help)
        self.assertNotIn("start dying", body_help)

    def test_provenance_class_help_makes_no_mechanical_claims(self):
        """Provenance stores social class/title only — nothing in the app
        wires it to starting equipment, coin, or roll modifiers (issue #145;
        wealth/coin come from the separate Wealth Level roll instead)."""
        provenance_help = help_text()["provenance_class"]
        self.assertNotIn("Affects starting equipment", provenance_help)
        self.assertNotIn("social-roll modifiers", provenance_help)
        self.assertIn("no starting equipment", provenance_help)

    def test_wealth_level_help_does_not_conflate_provenance(self):
        """Commoner is a Provenance class, not a Wealth level (issue #145)."""
        wealth_help = help_text()["wealth_level"]
        self.assertNotIn("Commoner", wealth_help)
        for tier in ("Subsistence", "Moderate", "Merchant", "Rich"):
            self.assertIn(tier, wealth_help)

    def test_armor_stops_help_matches_unconditional_shield_stacking(self):
        """Shields always count toward stops; there is no "actively blocking"
        state (issue #145, characters/models.py `_sum_armor_field`)."""
        armor_stops_help = help_text()["armor_stops"]
        self.assertNotIn("actively blocking", armor_stops_help)
        self.assertIn("shield", armor_stops_help.lower())

    def test_armor_dex_penalty_help_mentions_shields(self):
        """Shields contribute to the DEX penalty sum too, not just armor
        (issue #145, characters/models.py `_sum_armor_field`)."""
        self.assertIn("shield", help_text()["armor_dex_penalty"].lower())

    def test_weapon_to_hit_help_names_the_weapon_in_hand(self):
        """The tile reads the weapon in hand (issue #846).

        This used to assert the help said "every weapon" counted, which was
        #846 itself: the tile added up every weapon carried, a figure no
        swing gets. It still must not claim an "equipped weapon", a flag the
        sheet does not show under that name.
        """
        weapon_help = help_text()["weapon_to_hit"]
        self.assertNotIn("equipped weapon", weapon_help)
        self.assertNotIn("every weapon", weapon_help)
        self.assertIn("weapon in hand", weapon_help)

    def test_appearance_has_help(self):
        body = self._get_page().content.decode()
        self.assertIn(help_text()["appearance"], body)

    def test_skills_section_has_help(self):
        body = self._get_page().content.decode()
        self.assertIn(help_text()["experience_term"], body)
        self.assertIn(help_text()["free_skill_points"], body)
        self.assertIn(help_text()["total_xp"], body)

    def test_combat_stats_have_help(self):
        body = self._get_page().content.decode()
        self.assertIn(help_text()["armor_stops"], body)
        self.assertIn(help_text()["armor_dex_penalty"], body)
        self.assertIn(help_text()["weapon_to_hit"], body)
        self.assertIn(help_text()["encumbrance"], body)

    def test_help_uses_details_element_for_persistent_disclosure(self):
        body = self._get_page().content.decode()
        # Tooltip-style elements would be `<span title=...>`. The issue calls
        # for a click target with displayed help, hence <details>.
        self.assertIn('<details class="help"', body)

    def test_a_header_cell_with_help_is_named_by_its_label_alone(self):
        """Named from its content, a header cell took the disclosure's words
        into its accessible name, the whole help once opened, and a screen
        reader announces a header's name with every cell under it (#201). A
        cell can hold nothing beside it, so it names itself by its label; its
        button is named for that label too."""
        page = _HelpPlacement()
        page.feed(self._get_page().content.decode())

        self.assertGreaterEqual(len(page.cells), len(CORE_ATTRIBUTE_FIELDS))
        for cell in page.cells:
            with self.subTest(label=cell.label):
                self.assertEqual(cell.aria_label, cell.label)
                self.assertEqual(cell.button, f"Help for {cell.label}")

    def test_a_headings_help_follows_it_rather_than_sitting_in_it(self):
        """A heading named by an aria-label may be read by its label in
        place of its contents, skipping the "?" and an opened help, so the
        help stands just after the heading instead (#201), its button named
        for the heading's words."""
        page = _HelpPlacement()
        page.feed(self._get_page().content.decode())

        self.assertEqual(page.headings_holding_help, [])
        for tag in ("h2", "h3", "h4"):
            with self.subTest(tag=tag):
                self.assertTrue(any(pair.tag == tag for pair in page.pairs))
        for pair in page.pairs:
            with self.subTest(tag=pair.tag, label=pair.label):
                self.assertIsNone(pair.aria_label)
                self.assertEqual(pair.button, f"Help for {pair.label}")


#: The headings a help disclosure may stand beside.
_HEADINGS = frozenset({"h2", "h3", "h4"})
#: The class of the wrapper that holds a heading and its help.
_HELP_HEADING_CLASS = "help-heading"


class _Labelled:
    """A header cell, or a heading beside its help: its tag, its
    ``aria-label``, its words, and the name of the help's button."""

    def __init__(self, tag: str, aria_label: str | None) -> None:
        self.tag = tag
        self.aria_label = aria_label
        self.label = ""
        self.button: str | None = None


class _HelpPlacement(HTMLParser):
    """Where a page's help disclosures stand beside header cells and
    headings.

    Attributes:
        cells: Each ``th`` holding a help disclosure.
        pairs: Each heading in a help-heading wrapper, with the button of
            the help that follows it.
        headings_holding_help: The words of each heading with a help
            disclosure inside it.
    """

    def __init__(self) -> None:
        super().__init__()
        self.cells: list[_Labelled] = []
        self.pairs: list[_Labelled] = []
        self.headings_holding_help: list[str] = []
        self._cell: _Labelled | None = None
        self._heading: _Labelled | None = None
        self._heading_holds_help = False
        self._pair: _Labelled | None = None
        self._pair_divs = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "div" and self._pair is not None:
            self._pair_divs += 1
        elif tag == "div" and _HELP_HEADING_CLASS in (attributes.get("class") or ""):
            self._pair = _Labelled("", None)
            self._pair_divs = 0
        elif tag == "th":
            self._cell = _Labelled(tag, attributes.get("aria-label"))
        elif tag in _HEADINGS:
            self._heading = _Labelled(tag, attributes.get("aria-label"))
            self._heading_holds_help = False
        elif tag == "details" and self._heading is not None:
            self._heading_holds_help = True
        elif tag == "summary":
            button = attributes.get("aria-label")
            for holder in (self._cell, self._pair):
                if holder is not None:
                    holder.button = button

    def handle_endtag(self, tag: str) -> None:
        if tag == "th" and self._cell is not None:
            if self._cell.button is not None:
                self._cell.label = self._cell.label.strip()
                self.cells.append(self._cell)
            self._cell = None
        elif tag in _HEADINGS and self._heading is not None:
            label = self._heading.label.strip()
            if self._heading_holds_help:
                self.headings_holding_help.append(label)
            if self._pair is not None:
                self._pair.tag = tag
                self._pair.aria_label = self._heading.aria_label
                self._pair.label = label
            self._heading = None
        elif tag == "div" and self._pair is not None:
            if self._pair_divs:
                self._pair_divs -= 1
            else:
                self.pairs.append(self._pair)
                self._pair = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None and self._cell.button is None:
            self._cell.label += data
        if self._heading is not None and not self._heading_holds_help:
            self._heading.label += data


class AppearanceRulingTest(BaseTestCase):
    """A 1 or a 6 for Appearance sends the player to the Game Master (#685 item 4).

    attributes.md: "**Appearance** determines how attractive a character is.
    Roll 1d6: 1 is pretty, 6 is ugly. If you roll a 1 or 6, ask the Game Master
    to further qualify."

    The instruction was in help_text.py and nowhere else: nothing asserted it
    was there, nothing tied it back to attributes.md, and nothing checked the
    sheet shows it. test_dice.py covers the die, not the ruling.
    """

    def setUp(self):
        super().setUp()
        self.user = self.create_user("appearance-ruling")
        self.character = Character.objects.create(
            user=self.user,
            name="Pretty",
            strength=10,
            dexterity=10,
            intelligence=10,
            wisdom=10,
            constitution=10,
            charisma=10,
            appearance_roll="1",
            height_roll="3",
            weight_roll="3",
            fatigue_roll=7,
        )

    def test_an_appearance_roll_of_one_or_six_tells_the_player_to_ask_the_gm(self):
        """The rules page, the help text and the sheet all carry the ruling."""
        from pathlib import Path

        page = Path(
            "reference/content/public-rules/characters/attributes.md"
        ).read_text()
        self.assertIn(
            f"If you roll a 1 or 6, ask the {GAME_MASTER} to further qualify", page
        )

        self.assertIn("A 1 or 6 stands", help_text()["appearance"])
        self.assertIn(
            f"ask the {GAME_MASTER} to further qualify", help_text()["appearance"]
        )

        self.login_as(self.user)
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.assertContains(response, f"ask the {GAME_MASTER} to further qualify")

    def test_the_ruling_is_shown_whatever_the_roll(self):
        """It is field help, not a banner: the sheet states it from the start.

        A player who has not rolled yet needs to know what a 1 or a 6 will
        mean, and one who rolled a 3 needs to know why theirs stands. State,
        not an event (the no-transient-UI rule).
        """
        self.login_as(self.user)
        for roll in ("", "3", "6"):
            with self.subTest(appearance_roll=roll):
                self.character.appearance_roll = roll
                self.character.save()
                response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
                self.assertContains(
                    response, f"ask the {GAME_MASTER} to further qualify"
                )


class CharacterCreateGuidanceTest(BaseTestCase):
    """A newcomer on the creation page learns what the six attributes are,
    how the two methods differ, and which character each visibility question
    covers (tarmar-studio #199, #201)."""

    def setUp(self):
        super().setUp()
        self.login_as(self.create_user("newcomer"))

    def _page(self) -> str:
        """The creation page as a player first sees it."""
        return self.client.get(CREATE_URL).content.decode()

    def test_each_point_buy_attribute_carries_the_sheets_help(self):
        """The sheet's own help sits beside each attribute's input: one
        source of help, so the two pages cannot drift apart."""
        page = self._page()
        for field_name, _label in CORE_ATTRIBUTE_FIELDS:
            with self.subTest(attribute=field_name):
                self.assertIn(str(help_for(field_name)), page)
                # Beside the input, not elsewhere on the page: the help is
                # rendered after the attribute's label and before its input.
                label_at = page.index(f'for="point-buy-{field_name}"')
                help_at = page.index(f'aria-label="Help for {field_name}"')
                input_at = page.index(f'id="point-buy-{field_name}"')
                self.assertLess(label_at, help_at)
                self.assertLess(help_at, input_at)

    @with_fixed_refusals
    def test_the_page_explains_the_attributes_and_the_two_methods(self):
        """The configured guidance is shown under the introduction, with a
        link to the Attributes rules page, above both forms."""
        words = refusal_words().create_page
        page = self._page()
        attributes_at = page.index(escape(words.attributes_intro))
        methods_at = page.index(escape(words.methods_intro))
        rules_href = reverse(
            "reference:view", args=["public-rules/characters/attributes"]
        )
        link = f'<a href="{rules_href}">{escape(words.attributes_rules_link)}</a>'
        self.assertIn(link, page)
        first_form_at = page.index('<form method="post"')
        self.assertLess(attributes_at, first_form_at)
        self.assertLess(methods_at, first_form_at)

    def test_the_rules_link_reaches_the_attributes_page(self):
        """The link a newcomer follows opens the rules page, not a 404."""
        response = self.client.get(
            reverse("reference:view", args=["public-rules/characters/attributes"])
        )
        self.assertContains(response, "Determining Core Attributes")

    @with_fixed_refusals
    def test_the_roll_card_explains_its_dice(self):
        """The attribute dice in plain words, filled from the canon's roll."""
        roll = character_rules().attribute_roll
        count, sides, _modifier = parse_dice_specification(roll.dice)
        expected = (
            "create_page.roll_dice_explained "
            f"{number_in_words(count)} {roll.dice} {roll.maximum} {roll.minimum} "
            f"{sides}"
        )
        page = self._page()
        self.assertIn(f'<span id="roll-dice-explained">{expected}</span>', page)
        self.assertLess(page.index(expected), page.index('id="point-buy-form"'))

    @with_fixed_refusals
    def test_the_points_card_says_what_makes_a_good_score(self):
        """Higher is better, and only scores outside the average band earn a
        modifier, from the canon's modifier table."""
        table = skill_rules().attribute_modifier
        average_low, average_high = table.average_scores
        # The fixed words list the placeholders in alphabetical order.
        expected = (
            f"create_page.score_guide {average_high} {average_low} "
            f"{signed(table.modifiers[-1])} {table.highest_score} "
            f"{signed(table.modifiers[0])} {table.lowest_score}"
        )
        self.assertIn(f'<p id="point-buy-score-guide">{expected}</p>', self._page())

    @with_fixed_refusals
    def test_each_form_says_which_character_its_visibility_answer_covers(self):
        """The roll form's note speaks of the rolled character and the
        point-buy form's of the bought one (#199), each inside its own form."""
        words = refusal_words().create_page
        page = self._page()
        roll_note_at = page.index(escape(words.visibility_note_roll))
        point_buy_form_at = page.index('id="point-buy-form"')
        point_buy_note_at = page.index(escape(words.visibility_note_point_buy))
        self.assertLess(roll_note_at, point_buy_form_at)
        self.assertLess(point_buy_form_at, point_buy_note_at)
        self.assertEqual(page.count(escape(words.visibility_note_roll)), 1)
        self.assertEqual(page.count(escape(words.visibility_note_point_buy)), 1)

    def test_the_old_note_is_gone(self):
        """The note #199 found unreadable is not on the page."""
        self.assertNotIn("belongs to this method only", self._page())


class CoreAttributeHelpFollowsTheRulesTest(TestCase):
    """Each core attribute's help says what the public rules pages say of it,
    and no more (tarmar-studio #201).

    The help read before #201 promised poison resistance from CON, spell
    capacity and craft thresholds from INT, notice rolls and willpower from
    WIS, and reaction-table modifiers from CHR, none of which any rules page
    states; those stay out. What the pages do state stays in, built from the
    loaded rules: each attribute's part in Fatigue, how it is rolled in
    checks (the Skills Glossary), and INT's literacy check at creation
    (Location). A newcomer reads this help while choosing scores, and a
    player reads it on the sheet, so an omission misleads as surely as a
    promise.
    """

    def test_no_attribute_help_promises_what_the_rules_do_not(self):
        unstated = (
            "poison",
            "spell capacity",
            "craft",
            "notice rolls",
            "willpower",
            "reaction-table",
            "ranged to-hit",
        )
        for field_name, _label in CORE_ATTRIBUTE_FIELDS:
            for claim in unstated:
                with self.subTest(attribute=field_name, claim=claim):
                    self.assertNotIn(claim, help_text()[field_name].lower())

    @with_fixed_refusals
    def test_each_attribute_starts_with_what_it_governs(self):
        words = refusal_words().help_text
        for field_name, _short_name in CORE_ATTRIBUTE_FIELDS:
            with self.subTest(attribute=field_name):
                self.assertTrue(
                    help_text()[field_name].startswith(
                        getattr(words, f"{field_name}{GOVERNS_KEY_SUFFIX}")
                    )
                )

    @with_fixed_refusals
    def test_each_attribute_says_whether_it_is_part_of_fatigue(self):
        words = refusal_words().help_text
        fatigue = character_rules().fatigue_roll
        best_of = words.fatigue_counts_best_of.format(
            attributes=" and ".join(fatigue.best_of)
        )
        for field_name, short_name in CORE_ATTRIBUTE_FIELDS:
            entry = help_text()[field_name]
            with self.subTest(attribute=field_name):
                # Spaced, since under the fixed words the plain sentence's
                # key starts the best-of sentence's.
                self.assertEqual(
                    f" {words.fatigue_counts} " in entry,
                    short_name in fatigue.attributes,
                )
                self.assertEqual(best_of in entry, short_name in fatigue.best_of)

    @with_fixed_refusals
    def test_each_attribute_says_how_it_counts_in_checks(self):
        """A skill that uses the attribute adds its modifier, trained or not;
        the attribute's own check is the attribute check dice under it."""
        words = refusal_words().help_text
        rules = skill_rules()
        governed = {
            *rules.skill_check.governing_attributes.values(),
            *rules.skill_check.implied_governing_attributes.values(),
        }
        for field_name, short_name in CORE_ATTRIBUTE_FIELDS:
            entry = help_text()[field_name]
            with self.subTest(attribute=field_name):
                self.assertIn(
                    words.attribute_check.format(
                        attribute=short_name, dice=rules.attribute_check.dice
                    ),
                    entry,
                )
                self.assertEqual(
                    words.skill_modifier.format(
                        attribute=short_name, dice=rules.skill_check.dice
                    )
                    in entry,
                    field_name in governed,
                )

    @with_fixed_refusals
    def test_the_skill_check_help_states_the_same_rule(self):
        """The skill check's help carries the very sentences the attributes'
        help uses, so the untrained rule is stated once (#201)."""
        words = refusal_words().help_text
        rules = skill_rules()
        self.assertIn(
            words.skill_modifier.format(
                attribute=words.any_attribute, dice=rules.skill_check.dice
            )
            + " "
            + words.attribute_check.format(
                attribute=words.any_attribute, dice=rules.attribute_check.dice
            ),
            help_text()["skill_check"],
        )

    @with_fixed_refusals
    def test_intelligence_names_the_literacy_check(self):
        check = character_rules().literacy_roll.check_text(0)
        self.assertIn(
            refusal_words().help_text.literacy_check.format(check=check),
            help_text()["intelligence"],
        )
        for field_name, _short_name in CORE_ATTRIBUTE_FIELDS:
            if field_name != "intelligence":
                with self.subTest(attribute=field_name):
                    self.assertNotIn(check, help_text()[field_name])


#: The entries that state no number a rules file holds: each is one configured
#: sentence, under the key ``<entry>_help`` (tarmar-studio #230).
WRITTEN_HELP_KEYS = frozenset(
    {
        "body",
        "injury_thresholds",
        "survival_save",
        "physical",
        "mental",
        "appearance",
        "provenance_class",
        "free_spell_points",
        "experience_term",
        "total_xp",
        "armor_stops",
        "armor_dex_penalty",
        "weapon_to_hit",
        "strength_damage",
        "dex_combat_mod",
        "dodge_modifier",
        "attack_resolution",
    }
)

#: The entries built from the loaded rules: the six core attributes and these.
BUILT_HELP_KEYS = frozenset(
    {
        "fatigue",
        "fatigue_roll",
        "wealth_level",
        "location",
        "free_skill_points",
        "skill_check",
        "encumbrance",
        "movement",
    }
    | {field_name for field_name, _label in CORE_ATTRIBUTE_FIELDS}
)

#: The engine's dice each written entry may name, by its configured key (#168).
WRITTEN_ENTRY_DICE = {
    "injury_thresholds_help": frozenset({SURVIVAL_SAVE_DICE_NAME}),
    "survival_save_help": frozenset({SURVIVAL_SAVE_DICE_NAME}),
    "free_spell_points_help": frozenset({CASTING_DICE_NAME}),
}


@contextmanager
def engine_dice_patched() -> Iterator[None]:
    """The engine's survival save dice as 2d6 and casting dice as 4d6 in
    ``characters.help_text``, so an entry that names them shows it read them
    (#168)."""
    with (
        patch("characters.help_text.SURVIVAL_SAVE_DICE", "2d6"),
        patch("characters.help_text.CASTING_DICE", "4d6"),
    ):
        yield


#: Every entry the sheet's help has, by key.
HELP_KEYS = WRITTEN_HELP_KEYS | BUILT_HELP_KEYS


class HelpIsConfiguredWordsTest(TestCase):
    """Every sentence of the sheet's help is in
    ``config/characters-refusals.toml``, and code only fills it (#230)."""

    def test_the_sheet_has_every_entry_it_had(self):
        self.assertEqual(frozenset(help_text()), HELP_KEYS)

    def test_no_entry_is_left_with_a_name_unfilled(self):
        for key, text in help_text().items():
            with self.subTest(key=key):
                self.assertNotIn("{", text)
                self.assertNotIn("}", text)

    def test_each_written_entry_may_name_the_roles_and_its_dice_and_nothing_else(
        self,
    ):
        written = [
            word_field
            for word_field in fields(HelpTextWords)
            if word_field.name.endswith(WRITTEN_KEY_SUFFIX)
        ]
        self.assertEqual(
            {
                word_field.name.removesuffix(WRITTEN_KEY_SUFFIX)
                for word_field in written
            },
            WRITTEN_HELP_KEYS,
        )
        for word_field in written:
            with self.subTest(entry=word_field.name):
                self.assertEqual(
                    word_field.metadata["placeholders"],
                    frozenset(ROLE_PLACEHOLDERS)
                    | WRITTEN_ENTRY_DICE.get(word_field.name, frozenset()),
                )

    @with_fixed_refusals
    def test_a_written_entry_names_the_engines_dice(self):
        """The survival save's and the casting roll's dice are filled from
        the engine's constants (#168)."""
        words = FIXED_REFUSALS.help_text
        with engine_dice_patched():
            written = _written_help(words)
        # The fixed words carry their {names} in sorted order (fixed_sentence),
        # so each entry is written out here, not filled by the code under test.
        roles = f"{AI_GAME_MASTER} {DM} {GAME_MASTER}"
        for key, expected in (
            ("injury_thresholds", f"help_text.injury_thresholds_help {roles} 2d6"),
            ("survival_save", f"help_text.survival_save_help {roles} 2d6"),
            (
                "free_spell_points",
                f"help_text.free_spell_points_help {AI_GAME_MASTER} 4d6 {DM} "
                f"{GAME_MASTER}",
            ),
        ):
            with self.subTest(entry=key):
                self.assertEqual(written[key], expected)
                self.assertNotIn("{", written[key])

    def test_the_shipped_entries_say_the_dice_through_the_engine(self):
        """The shipped words name the dice by their names, not as typed
        dice, so the help follows the engine's constants (#168)."""
        with engine_dice_patched():
            written = _written_help(refusal_words().help_text)
        for key, rolled in (
            ("injury_thresholds", "2d6"),
            ("survival_save", "2d6"),
            ("free_spell_points", "4d6"),
        ):
            with self.subTest(entry=key):
                self.assertIn(rolled, written[key])
                self.assertNotIn("3d6", written[key])

    @with_fixed_refusals
    def test_a_written_entry_is_filled_with_the_roles(self):
        """An entry's role placeholders become the configured role names."""
        written = help_text()["appearance"]
        self.assertEqual(
            written,
            f"help_text.appearance_help {AI_GAME_MASTER} {DM} {GAME_MASTER}",
        )
        self.assertNotIn("{", written)

    @with_fixed_refusals
    @with_fixed_words
    def test_a_list_in_the_help_is_joined_by_the_battle_pages_words(self):
        """The "and" before the last attribute of Fatigue's best-of list and
        the "or" between an origin's skills are the configured words that the
        battle page's lists use, not words written here (#230)."""
        self.assertIn(
            "help_text.fatigue_counts_best_of DEX common.and_word STR",
            help_text()["strength"],
        )
        self.assertIn("Street Smarts common.or_word Survival", help_text()["location"])
