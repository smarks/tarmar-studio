"""Tests for inline help icons on the character edit page (issue #7) and on
the creation page (tarmar-studio #199, #201)."""

from html.parser import HTMLParser

from django.test import TestCase
from django.urls import reverse
from django.utils.html import escape

from characters.constants import CORE_ATTRIBUTE_FIELDS
from characters.help_text import GOVERNS_KEY_SUFFIX, help_text
from characters.models import Character
from characters.refusal_words import refusal_words
from characters.rules import character_rules
from characters.skill_rules import skill_rules
from characters.templatetags.character_help import help_for
from characters.templatetags.dice_display import signed
from characters.tests.fixed_refusals import with_fixed_refusals
from common.number_words import number_in_words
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
        self.assertIn('<details class="help">', body)

    def test_a_header_or_heading_with_help_is_named_by_its_label_alone(self):
        """Named from its content, a header cell or heading took the
        disclosure's words into its accessible name, the whole help once
        opened; a screen reader announces a header's name with every cell
        under it, and a heading's as it is reached (#201)."""
        labelled = _HelpLabels()
        labelled.feed(self._get_page().content.decode())

        with_help = [element for element in labelled.found if element.has_help]
        for tag in ("th", "h2", "h3", "h4"):
            with self.subTest(tag=tag):
                self.assertTrue(any(element.tag == tag for element in with_help))
        for element in with_help:
            with self.subTest(tag=element.tag, label=element.label):
                self.assertEqual(element.aria_label, element.label)


#: The elements named from their content that a help disclosure sits in.
_NAMED_FROM_CONTENT = frozenset({"th", "h2", "h3", "h4"})


class _HelpLabel:
    """One header cell or heading: its tag, ``aria-label``, the words before
    any help, and whether a help disclosure sits inside it."""

    def __init__(self, tag: str, aria_label: str | None) -> None:
        self.tag = tag
        self.aria_label = aria_label
        self.label = ""
        self.has_help = False


class _HelpLabels(HTMLParser):
    """Every header cell and heading on a page, as :class:`_HelpLabel`."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[_HelpLabel] = []
        self._open: _HelpLabel | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _NAMED_FROM_CONTENT:
            self._open = _HelpLabel(tag, dict(attrs).get("aria-label"))
            self.found.append(self._open)
        elif tag == "details" and self._open is not None:
            self._open.has_help = True

    def handle_endtag(self, tag: str) -> None:
        if self._open is not None and tag == self._open.tag:
            self._open.label = self._open.label.strip()
            self._open = None

    def handle_data(self, data: str) -> None:
        if self._open is not None and not self._open.has_help:
            self._open.label += data


class AppearanceRulingTest(BaseTestCase):
    """A 1 or a 6 for Appearance sends the player to the GM (#685 item 4).

    attributes.md: "**Appearance** determines how attractive a character is.
    Roll 1d6: 1 is pretty, 6 is ugly. If you roll a 1 or 6, ask the GM to
    further qualify."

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
        self.assertIn("If you roll a 1 or 6, ask the GM to further qualify", page)

        self.assertIn("A 1 or 6 stands", help_text()["appearance"])
        self.assertIn("ask the GM to further qualify", help_text()["appearance"])

        self.login_as(self.user)
        response = self.client.get(f"/tarmar/characters/{self.character.pk}/")
        self.assertContains(response, "ask the GM to further qualify")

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
                self.assertContains(response, "ask the GM to further qualify")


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
        """The skill check's help ends with the very sentences the attributes'
        help uses, so the untrained rule is stated once (#201)."""
        words = refusal_words().help_text
        rules = skill_rules()
        self.assertTrue(
            help_text()["skill_check"].endswith(
                words.skill_modifier.format(
                    attribute=words.any_attribute, dice=rules.skill_check.dice
                )
                + " "
                + words.attribute_check.format(
                    attribute=words.any_attribute, dice=rules.attribute_check.dice
                )
            )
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
