"""The sheet's sentences state the loaded canon's rules numbers (issue #68).

Every sentence of the sheet, its help and its refusals that states a number a
canon rules file holds is built from the loaded rules. Under the default canon
each is pinned to the words it had before; seated under invented rules (every
number unlike the pages'), each follows them, so a number left typed into a
sentence fails here rather than agreeing with the default canon by chance.
"""

import json
import re
from dataclasses import replace
from unittest.mock import patch

from django.test import SimpleTestCase

from characters import services
from characters.help_text import help_text
from characters.rules import character_rules
from characters.skill_rules import SkillCostRules
from characters.skills import aging_escalation_note
from characters.tests.fixed_refusals import FIXED_REFUSALS, with_fixed_refusals
from characters.tests.rules_fixtures import (
    DEFAULT_CHARACTER_RULES,
    DEFAULT_SKILL_RULES,
    seated_character_rules,
    seated_equipment_rules,
    seated_skill_rules,
)
from characters.tests.test_equipment_rules import INVENTED_EQUIPMENT_RULES
from characters.tests.test_rules import INVENTED_CHARACTER_RULES
from characters.tests.test_skill_rules import INVENTED_SKILL_RULES
from characters.views.characters import (
    aging_preview_horizon_age,
    survival_naturals_note,
)
from common.roles import AI_GAME_MASTER, DM, GAME_MASTER
from common.test_helpers import BaseTestCase, create_character, main_of
from gm.character_schema import character_fields
from gm.ledger import DraftLedger, draft_defaults

FIXED_HELP_WORDS = FIXED_REFUSALS.help_text


def fixed_help(key: str, **values: str) -> str:
    """``[help_text]``'s ``key`` under the fixed words, filled as the help
    fills it: with the role names and ``values``.

    Args:
        key: The sentence's key.
        **values: What fills the sentence's other names.
    """
    # An independent oracle: the role names are filled here by hand, not
    # through common.roles.with_role_names, which the help itself uses, so a
    # mistake in that filling shows as a difference rather than cancelling out.
    return getattr(FIXED_HELP_WORDS, key).format(
        ai_game_master=AI_GAME_MASTER, dm=DM, game_master=GAME_MASTER, **values
    )


def fixed_level(level: str, bound: str) -> str:
    """One encumbrance level as the help lists it, under the fixed words."""
    return fixed_help("encumbrance_level", level=level, bound=bound)


def fixed_distance(gait: str, distance: int) -> str:
    """One gait's base distance as the movement help lists it."""
    return fixed_help("movement_distance", gait=gait, distance=str(distance))


#: The fixed words' "how an attribute counts in checks", for ``any_attribute``.
FIXED_ANY_ATTRIBUTE_CHECKS = (
    "help_text.skill_modifier help_text.any_attribute 2d6 "
    "help_text.attribute_check help_text.any_attribute 3d6"
)

#: Each built help entry under the default canon and the fixed words
#: (``characters/tests/fixed_refusals.py``), as it read before #68 but for
#: the Fatigue formula's one space, the sum's one rendering (the
#: coordinator's ruling on the slice B review). The six core attributes and
#: the end of the skill check are configured sentences since tarmar-studio
#: #201, so here they show which sentence was chosen and what filled it.
DEFAULT_HELP = {
    "strength": (
        "help_text.strength_governs help_text.fatigue_counts_best_of DEX and STR "
        "help_text.skill_modifier STR 2d6 help_text.attribute_check STR 3d6"
    ),
    "dexterity": (
        "help_text.dexterity_governs help_text.fatigue_counts_best_of DEX and STR "
        "help_text.skill_modifier DEX 2d6 help_text.attribute_check DEX 3d6"
    ),
    "intelligence": (
        "help_text.intelligence_governs help_text.literacy_check 3d6 ≤ INT "
        "help_text.fatigue_counts help_text.skill_modifier INT 2d6 "
        "help_text.attribute_check INT 3d6"
    ),
    "wisdom": (
        "help_text.wisdom_governs help_text.fatigue_counts "
        "help_text.skill_modifier WIS 2d6 help_text.attribute_check WIS 3d6"
    ),
    # No skill rides on CON, so its help has no skill sentence.
    "constitution": (
        "help_text.constitution_governs help_text.fatigue_counts "
        "help_text.attribute_check CON 3d6"
    ),
    # CHR is not in the Fatigue sum.
    "charisma": (
        "help_text.charisma_governs help_text.skill_modifier CHR 2d6 "
        "help_text.attribute_check CHR 3d6"
    ),
    "fatigue": fixed_help(
        "fatigue",
        formula="CON + WIS + INT + max(DEX, STR) + help_text.fatigue_roll_term",
    ),
    "fatigue_roll": fixed_help("fatigue_roll", dice="2d6"),
    "wealth_level": fixed_help(
        "wealth_level",
        coins=f"Subsistence 10, Moderate 100, Merchant 100 + d100, Rich by {DM}",
    ),
    "free_skill_points": (
        fixed_help(
            "free_skill_points",
            arcane_cost=fixed_help(
                "arcane_cost", skill="Arcane", multiple="help_text.cost_double"
            ),
        )
        # The configured sentence for the skills only a Game Master starts
        # (tarmar-studio #208), under the fixed words, with the canon's skill.
        + " help_text.game_master_started_skills Arcane"
    ),
    "skill_check": fixed_help(
        "skill_check",
        dice="2d6",
        success="12",
        failure="2",
        checks=FIXED_ANY_ATTRIBUTE_CHECKS,
    ),
    "encumbrance": fixed_help(
        "encumbrance",
        levels=", ".join(
            [
                fixed_level("Unencumbered", "help_text.load_bound_strength"),
                fixed_level(
                    "light", fixed_help("load_bound_multiple", multiplier="1.5")
                ),
                fixed_level(
                    "medium", fixed_help("load_bound_multiple", multiplier="2")
                ),
                fixed_level(
                    "heavy", fixed_help("load_bound_multiple", multiplier="2.5")
                ),
                fixed_level("overloaded", "help_text.load_bound_above"),
            ]
        ),
    ),
    "movement": fixed_help(
        "movement",
        distances=", ".join(
            [
                fixed_distance("Sprint", 18),
                fixed_distance("Run", 12),
                fixed_distance("Jog", 7),
                fixed_distance("Walk", 4),
            ]
        ),
        caps="; "
        + fixed_help("movement_cap", level="Overloaded", gait="Walk", hexes="1"),
    ),
    # The origin's sentences in order, each under the fixed words, with the
    # canon's origins and their grants.
    "location": " ".join(
        [
            "help_text.location_intro",
            fixed_help(
                "origin_grants",
                grants="; ".join(
                    [
                        fixed_help(
                            "origin_grant", origin="City", skills="Street Smarts"
                        ),
                        fixed_help(
                            "origin_grant_choice",
                            grant=fixed_help(
                                "origin_grant",
                                origin="Village",
                                skills="Street Smarts or Survival",
                            ),
                        ),
                        fixed_help("origin_grant", origin="Rural", skills="Survival"),
                    ]
                ),
            ),
            fixed_help(
                "location_rules",
                moves="help_text.grant_moves_one",
                dice="3d6",
                hardest_origin=fixed_help("hardest_origin", origin="Rural"),
            ),
            fixed_help("game_master_origin", origins="Consult DM"),
        ]
    ),
}

#: The origin entry's clauses built from the canon, under the fixed words, for
#: the tests that change one number of it: the grant's one point, and the
#: dice the origin's penalty is added to.
DEFAULT_LOCATION_CLAUSES = (
    "help_text.grant_moves_one",
    "help_text.location_rules AI-Game Master 3d6",
)

#: Each refusal and reason built from the rules, under the default canon.
#: The default canon's dice in each field's reason, under the fixed words
#: (``characters/tests/fixed_refusals.py``): the sentence is configuration
#: (``config/characters-refusals.toml``, issue #85), the numbers the canon's.
DEFAULT_REASONS = {
    "strength": "services.field_attribute 3d6 65",
    "fatigue_roll": "services.field_fatigue_roll 2d6",
    "literacy_roll": "services.field_literacy_roll 3d6",
}


def starting_coin_description() -> str:
    """The extraction schema's description of the starting coin."""
    return next(
        field.description
        for field in character_fields()
        if field.name == "starting_coin"
    )


class DefaultCanonTextTest(SimpleTestCase):
    """The default canon's rules give the words the sheet had, whichever
    canon is loaded."""

    def setUp(self) -> None:
        self.enterContext(seated_character_rules())
        self.enterContext(seated_skill_rules())
        self.enterContext(seated_equipment_rules())

    @with_fixed_refusals
    def test_each_built_help_entry_is_the_pinned_text(self) -> None:
        for key, expected in DEFAULT_HELP.items():
            with self.subTest(key=key):
                self.assertEqual(help_text()[key], expected)
        for clause in DEFAULT_LOCATION_CLAUSES:
            with self.subTest(clause=clause):
                self.assertIn(clause, help_text()["location"])

    def test_help_built_with_other_words_is_not_served_for_these(self) -> None:
        # The help is cached with the rules it was built from; the configured
        # sentence is a setting, so help built with one wording must not
        # answer for another while the same rules stay seated.
        configured = help_text()["free_skill_points"]
        with with_fixed_refusals:
            fixed = help_text()["free_skill_points"]
        self.assertEqual(fixed, DEFAULT_HELP["free_skill_points"])
        self.assertNotEqual(configured, fixed)
        self.assertEqual(help_text()["free_skill_points"], configured)

    @with_fixed_refusals
    def test_each_reason_is_the_pinned_text(self) -> None:
        for field_name, expected in DEFAULT_REASONS.items():
            with self.subTest(field=field_name):
                self.assertEqual(services.field_refusal(field_name), expected)
        self.assertEqual(
            services.bought_not_rolled_reason(),
            "Typed scores committed this character to the 65-point buy; type "
            "the rest (the six must total 65), or ask a Game Master",
        )
        self.assertEqual(
            services.player_chosen_face_reasons()["weight_roll"],
            "A player chooses one base-weight face, 1 to 6 (8 to 13 stones).",
        )

    def test_the_aging_note_schema_and_ledger_are_the_pinned_text(self) -> None:
        self.assertEqual(
            aging_escalation_note(aging_preview_horizon_age()),
            "Continues to escalate past age 96 (roughly -1 to STR/DEX/CON every "
            "four years, plus -1 to INT/WIS every eight).",
        )
        self.assertEqual(
            starting_coin_description(),
            "Coin the character starts with (100 for Moderate if unrolled)",
        )
        self.assertEqual(
            character_rules().fatigue_roll.formula("roll"),
            "CON + WIS + INT + max(DEX, STR) + roll",
        )
        self.assertEqual(
            survival_naturals_note(),
            "Triple ones always kill; triple sixes always survive.",
        )
        self.assertEqual(
            draft_defaults()["starting_coin"], character_rules().default_starting_coin
        )

    def test_a_survival_total_off_the_dices_ends_is_said_as_its_number(self) -> None:
        off_end = replace(
            DEFAULT_SKILL_RULES,
            survival_roll=replace(
                DEFAULT_SKILL_RULES.survival_roll, automatic_death_total=4
            ),
        )
        with seated_skill_rules(off_end):
            self.assertEqual(
                survival_naturals_note(),
                "A natural 4 always kills; triple sixes always survive.",
            )

    def test_one_best_of_attribute_is_added_plainly(self) -> None:
        one_best = replace(
            DEFAULT_CHARACTER_RULES,
            fatigue_roll=replace(
                DEFAULT_CHARACTER_RULES.fatigue_roll,
                attributes=("CON",),
                best_of=("DEX",),
            ),
        )
        self.assertEqual(one_best.fatigue_roll.formula("roll"), "CON + DEX + roll")

    @with_fixed_refusals
    def test_the_attribute_help_reads_any_best_of_in_prose(self) -> None:
        """One best_of attribute is plainly part of Fatigue; three are listed
        as a series (tarmar-studio #201)."""
        cases = (
            (
                ("DEX",),
                "dexterity",
                "help_text.dexterity_governs help_text.fatigue_counts help_text.",
            ),
            (
                ("DEX", "STR", "CHR"),
                "charisma",
                "help_text.fatigue_counts_best_of DEX, STR and CHR",
            ),
        )
        for best_of, field_name, expected in cases:
            rules = replace(
                DEFAULT_CHARACTER_RULES,
                fatigue_roll=replace(
                    DEFAULT_CHARACTER_RULES.fatigue_roll,
                    attributes=("CON",),
                    best_of=best_of,
                ),
            )
            with self.subTest(best_of=best_of), seated_character_rules(rules):
                self.assertIn(expected, help_text()[field_name])


class InventedRulesTest(SimpleTestCase):
    """Each sentence follows invented rules seated in every rules file."""

    def setUp(self) -> None:
        self.enterContext(seated_character_rules(INVENTED_CHARACTER_RULES))
        self.enterContext(seated_skill_rules(INVENTED_SKILL_RULES))
        self.enterContext(seated_equipment_rules(INVENTED_EQUIPMENT_RULES))

    @with_fixed_refusals
    def test_the_help_follows_the_rules(self) -> None:
        expected = {
            "strength": "help_text.strength_governs help_text.skill_modifier STR "
            "3d4 help_text.attribute_check STR 2d8",
            "dexterity": "help_text.dexterity_governs help_text.skill_modifier "
            "DEX 3d4 help_text.attribute_check DEX 2d8",
            # INT governs no invented skill and is not in the invented sum.
            "intelligence": "help_text.intelligence_governs "
            "help_text.literacy_check 2d10 ≤ INT help_text.attribute_check INT 2d8",
            "constitution": "help_text.constitution_governs "
            "help_text.fatigue_counts help_text.attribute_check CON 2d8",
            "fatigue": fixed_help(
                "fatigue", formula="CON + help_text.fatigue_roll_term"
            ),
            "fatigue_roll": fixed_help("fatigue_roll", dice="1d8+1"),
            "wealth_level": fixed_help(
                "wealth_level", coins=f"Poor 5, Comfortable 50 + 2d6, Wealthy by {DM}"
            ),
            "location": fixed_help("grant_moves_many", points="two"),
            "skill_check": fixed_help(
                "skill_check",
                dice="3d4",
                success="11",
                failure="3",
                checks=(
                    "help_text.skill_modifier help_text.any_attribute 3d4 "
                    "help_text.attribute_check help_text.any_attribute 2d8"
                ),
            ),
            "encumbrance": fixed_help(
                "encumbrance",
                levels=", ".join(
                    [
                        fixed_level("Free", "help_text.load_bound_strength"),
                        fixed_level(
                            "laden",
                            fixed_help("load_bound_multiple", multiplier="3.5"),
                        ),
                        fixed_level("crushed", "help_text.load_bound_above"),
                    ]
                ),
            ),
            "movement": fixed_help(
                "movement",
                distances=", ".join(
                    [
                        fixed_distance("Dash", 9),
                        fixed_distance("Trot", 5),
                        fixed_distance("Amble", 0),
                    ]
                ),
                caps="; "
                + fixed_help("movement_cap", level="Crushed", gait="Amble", hexes="2"),
            ),
        }
        for key, sentence in expected.items():
            with self.subTest(key=key):
                self.assertIn(sentence, help_text()[key])
        # Only CON is in the invented Fatigue sum.
        for key in ("strength", "dexterity", "intelligence", "wisdom", "charisma"):
            with self.subTest(key=key):
                self.assertNotIn("help_text.fatigue_counts", help_text()[key])
        self.assertIn(
            "help_text.location_rules AI-Game Master 2d10", help_text()["location"]
        )
        # The invented skill rules charge Sorcery, not Arcane, a multiple.
        self.assertNotIn("help_text.arcane_cost", help_text()["free_skill_points"])
        self.assertNotIn("Arcane", help_text()["free_skill_points"])

    @with_fixed_refusals
    def test_the_help_names_the_skills_only_a_game_master_starts(self) -> None:
        # tarmar-studio #208: the canon's list, in the configured sentence.
        self.assertEqual(
            help_text()["free_skill_points"],
            fixed_help("free_skill_points", arcane_cost="")
            + " help_text.game_master_started_skills Sorcery, Fate",
        )

    @with_fixed_refusals
    def test_a_canon_that_leaves_no_skill_to_a_game_master_says_nothing(self) -> None:
        nobody_invited = replace(INVENTED_SKILL_RULES, game_master_started=())
        with seated_skill_rules(nobody_invited):
            self.assertEqual(
                help_text()["free_skill_points"],
                fixed_help("free_skill_points", arcane_cost=""),
            )

    @with_fixed_refusals
    def test_an_arcane_multiple_is_named(self) -> None:
        # The default rules, the ones that govern Arcane, at other multiples.
        tripled = replace(
            DEFAULT_SKILL_RULES, skill_cost=SkillCostRules(multipliers={"arcane": 3})
        )
        with seated_skill_rules(tripled):
            self.assertIn(
                fixed_help(
                    "arcane_cost", skill="Arcane", multiple="help_text.cost_triple"
                ),
                help_text()["free_skill_points"],
            )
        times_five = replace(
            DEFAULT_SKILL_RULES, skill_cost=SkillCostRules(multipliers={"arcane": 5})
        )
        with seated_skill_rules(times_five):
            self.assertIn(
                fixed_help(
                    "arcane_cost",
                    skill="Arcane",
                    multiple=fixed_help("cost_times", multiplier="5"),
                ),
                help_text()["free_skill_points"],
            )

    @with_fixed_refusals
    def test_one_grant_point_reads_in_the_singular(self) -> None:
        one_point = replace(
            INVENTED_CHARACTER_RULES,
            location=replace(INVENTED_CHARACTER_RULES.location, skill_points=1),
        )
        with seated_character_rules(one_point):
            self.assertIn(DEFAULT_LOCATION_CLAUSES[0], help_text()["location"])

    @with_fixed_refusals
    def test_the_refusals_follow_the_rules(self) -> None:
        self.assertEqual(
            services.field_refusal("charisma"),
            "services.field_attribute 4d4 50",
        )
        self.assertEqual(
            services.field_refusal("fatigue_roll"),
            "services.field_fatigue_roll 1d8+1",
        )
        self.assertEqual(
            services.field_refusal("literacy_roll"),
            "services.field_literacy_roll 2d10",
        )
        self.assertEqual(
            services.bought_not_rolled_reason(),
            "Typed scores committed this character to the 50-point buy; type "
            "the rest (the six must total 50), or ask a Game Master",
        )
        self.assertIn(
            "(7 to 12 stones)", services.player_chosen_face_reasons()["weight_roll"]
        )

    def test_the_aging_note_follows_the_rules(self) -> None:
        self.assertEqual(
            aging_escalation_note(aging_preview_horizon_age()),
            "Continues to escalate past age 114 (roughly -1 to STR/DEX/CON every "
            "five years, plus -1 to INT/WIS every 15).",
        )

    def test_the_schema_names_the_canons_default_wealth_row(self) -> None:
        """The coin the schema names is the default wealth row's, by its own
        label (issues #68, #66)."""
        self.assertEqual(
            starting_coin_description(),
            "Coin the character starts with (5 for Poor if unrolled)",
        )
        with_rolled_default = replace(
            INVENTED_CHARACTER_RULES,
            defaults=replace(INVENTED_CHARACTER_RULES.defaults, wealth="Comfortable"),
        )
        with seated_character_rules(with_rolled_default):
            self.assertEqual(
                starting_coin_description(),
                "Coin the character starts with (50 + 2d6 for Comfortable if unrolled)",
            )

    def test_the_ledger_names_the_fatigue_dice(self) -> None:
        ledger = DraftLedger.from_draft({})
        self.assertIn("the 1d8+1 Fatigue roll", ledger.pools_pending)

    def test_the_survival_naturals_follow_the_rules(self) -> None:
        """2d10 has no name for its ends, so each total is said as a number."""
        self.assertEqual(
            survival_naturals_note(),
            "A natural 2 always kills; a natural 20 always survives.",
        )

    def test_a_drafts_coin_is_the_default_levels_fixed_coin(self) -> None:
        """The default wealth row's fixed coin; none when its coin is rolled or
        the Game Master's (issues #68, #66)."""
        self.assertEqual(draft_defaults()["starting_coin"], 5)
        for level, expected in (("Comfortable", None), ("Wealthy", None)):
            rules = replace(
                INVENTED_CHARACTER_RULES,
                defaults=replace(INVENTED_CHARACTER_RULES.defaults, wealth=level),
            )
            with self.subTest(level=level), seated_character_rules(rules):
                self.assertEqual(draft_defaults()["wealth_level"], level)
                self.assertEqual(draft_defaults()["starting_coin"], expected)


# A commit id the footer prints with a dice expression in it, as 3d6713c1 had.
DICE_IN_A_COMMIT_ID = "3d6713c1" + "0" * 32


class SheetPagesTest(BaseTestCase):
    """The creation page and the sheet print the seated rules' numbers."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(seated_character_rules(INVENTED_CHARACTER_RULES))
        self.player = self.create_user("prose-player")
        self.login_as(self.player)

    def test_the_sheets_origin_select_lists_the_canons_rows(self) -> None:
        """The Origin select offers the loaded canon's rows, the character's
        default origin selected (issue #66)."""
        character = create_character(self.player)
        self.assertEqual(character.location, "Port")
        body = self.client.get(f"/tarmar/characters/{character.pk}/").content.decode()
        self.assertIn(
            '<option value="Port" selected>Port</option>'
            '<option value="Ask the GM">Ask the GM</option>',
            body,
        )
        self.assertNotIn('<option value="Village"', body)

    @with_fixed_refusals
    def test_the_creation_page_rolls_the_canons_dice(self) -> None:
        # The skill rules are seated too: the attributes' help states their
        # check dice (tarmar-studio #201), so a default 3d6 left anywhere on
        # the page would be a number typed into a sentence. The running
        # commit's id is one holding 3d6, which the footer prints: the search
        # reads the page's content, not its footer (#302).
        with (
            seated_skill_rules(INVENTED_SKILL_RULES),
            patch(
                "common.context_processors._get_git_info",
                return_value={"sha": DICE_IN_A_COMMIT_ID, "date": "2026-12-07"},
            ),
        ):
            body = self.client.get("/tarmar/characters/create/").content.decode()
        self.assertIn(f"Version: {DICE_IN_A_COMMIT_ID[:7]}", body)
        content = main_of(body)
        self.assertIn("<h2>Roll 4d4</h2>", content)
        self.assertIn("<p>Roll 4d4 for each of the six core attributes", content)
        self.assertNotIn("3d6", content)
        # The dice in plain words, and what makes a good score, from the
        # invented attribute roll and modifier table (#201).
        self.assertIn("create_page.roll_dice_explained four 4d4 16 4 4", content)
        self.assertIn("create_page.score_guide 4 4 +2 6 -2 2", content)

    def test_the_sheet_states_the_canons_numbers(self) -> None:
        character = create_character(
            self.player,
            strength=None,
            dexterity=None,
            intelligence=None,
            wisdom=None,
            constitution=None,
            charisma=None,
            fatigue_roll=None,
            literacy_roll=None,
        )
        body = self.client.get(f"/tarmar/characters/{character.pk}/").content.decode()
        for sentence in (
            "Type a missing score from 4 to 15: typed scores are a 50-point buy, "
            "so the six must total 50. Or roll the missing ones, 4d4 each.",
            ">Roll attributes (4d4 each)</button>",
            ">Roll Fatigue (1d8+1)</button>",
            '<td class="formula">1d8+1, rolled once</td>',
            '<td class="formula">CON + roll</td>',
            ">Roll literacy (2d10)</button>",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, body)
        match = re.search(
            r'<script id="character-edit-config" type="application/json">'
            r"(.*?)</script>",
            body,
            re.DOTALL,
        )
        assert match is not None, "the page has no #character-edit-config block"
        config = json.loads(match.group(1))
        self.assertEqual(
            config["agingEscalationNote"],
            aging_escalation_note(aging_preview_horizon_age()),
        )
        self.assertIn("every five years", config["agingEscalationNote"])

    def test_a_character_past_the_horizon_reads_the_note(self) -> None:
        character = create_character(self.player, age=aging_preview_horizon_age())
        body = self.client.get(f"/tarmar/characters/{character.pk}/").content.decode()
        self.assertIn(
            '<dd id="workbench-aging-preview">'
            f"{aging_escalation_note(aging_preview_horizon_age())}</dd>",
            body,
        )
