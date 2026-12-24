"""What the character pages print for a signed modifier (#342).

Every one goes through ``common.signed_numbers.signed``: "+" before zero and a
positive number, the typographic minus before a negative one. Each test here
pins a page's output, so a page that formats a modifier its own way again
shows up as the line it changed.
"""

from unittest import mock

from character_export.export_utils import generate_character_markdown
from characters.constants import MAX_EQUIPMENT_MODIFIER
from characters.equipment_service import read_modifier
from characters.models import Character
from common.test_helpers import BaseTestCase, create_character, inner_markup_of

#: The sheet's modifiers, each set to a value of its own so a line that
#: printed the wrong one would show.
SHEET_MODIFIERS = {
    "dex_modifier": -1,
    "dodge_modifier": 0,
    "movement_modifier": -2,
    "movement_penalty": -3,
    "armor_dex_penalty": -4,
    "weapon_to_hit_mod": 2,
    "weapon_damage_mod": -5,
    "weapon_critical_mod": 0,
    "weapon_strength_damage_bonus": -6,
}


class SheetModifiersTest(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user = self.create_user("signed-sheet")
        self.login_as(self.user)
        self.character = create_character(self.user, name="Signed")
        for name, value in SHEET_MODIFIERS.items():
            self.enterContext(
                mock.patch.object(
                    Character, name, new_callable=mock.PropertyMock, return_value=value
                )
            )

    def test_the_sheet_tiles_sign_each_modifier(self) -> None:
        page = self.client.get(
            f"/tarmar/characters/{self.character.pk}/"
        ).content.decode()
        for element_id, printed in (
            ("dex-combat-mod", "−1"),
            ("dodge-modifier", "+0"),
            ("movement-modifier", "−2"),
            ("movement-penalty", "−3 movement"),
            ("armor-dex-penalty", "−4"),
            ("weapon-to-hit", "+2"),
            ("weapon-damage", "−5"),
            ("weapon-critical", "+0"),
            ("strength-damage-bonus", "−6"),
        ):
            with self.subTest(element=element_id):
                self.assertEqual(inner_markup_of(page, element_id).strip(), printed)

    def test_the_markdown_export_signs_each_modifier(self) -> None:
        markdown = generate_character_markdown(self.character)
        for line in (
            "- **Movement Modifier:** −2",
            "- **DEX Combat Mod (to-hit aim):** −1",
            "- **Dodge (added to attacker TN):** +0",
            "- **Armor DEX Penalty:** −4",
            "- **Weapon To-Hit Mod:** +2",
            "- **Weapon Damage Mod:** −5",
            "- **Weapon Critical Mod:** +0",
            "- **STR Damage Bonus (weapon in hand):** −6",
        ):
            with self.subTest(line=line):
                self.assertIn(line, markdown)


class EquipmentModifierRangeTest(BaseTestCase):
    def test_the_refusal_signs_both_ends_of_the_range(self) -> None:
        _value, refusal = read_modifier(
            {"hit": MAX_EQUIPMENT_MODIFIER + 1}, "hit", target={}
        )
        self.assertEqual(
            refusal,
            f"hit must be between −{MAX_EQUIPMENT_MODIFIER} and "
            f"+{MAX_EQUIPMENT_MODIFIER}",
        )
