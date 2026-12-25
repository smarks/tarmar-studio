"""Off-balance's cost has one source in the studio: the engine's (#266).

The engine charges it (``tarmar_engine.combat_math.OFF_BALANCE_PENALTY``, an
amount off the fumbler's next action); tarmar_rules carries the same number
negated and spells it out again in its fumble table's effect text. The
studio's fumble table, the attack panel's fumble and the Games Master's prompt
all write the effect with the engine's number, so these tests move that one
number and watch every reader follow it.
"""

import ast
from unittest import mock

from django.test import SimpleTestCase
from tarmar_engine import combat_math

from characters import combat
from characters.tests.test_attack_service import (
    AttackServiceTestBase,
    ScriptedRoller,
)
from common.signed_numbers import signed
from common.test_helpers import studio_modules
from reference.rules_file import forget_values_derived_from_rules

#: A penalty no rules page uses, so a reader that kept its own number shows.
MOVED_PENALTY = 7


def _off_balance_band(table: tuple[combat.FumbleBand, ...]) -> combat.FumbleBand:
    (band,) = [band for band in table if band[1] == combat.FUMBLE_OFF_BALANCE]
    return band


def _packages_words() -> str:
    """The package's off-balance effect after its own signed number."""
    _number, words = _off_balance_band(combat.FUMBLE_TABLE)[3].split(" ", 1)
    return words


def _the_effect_for(penalty: int) -> str:
    """The off-balance effect the studio should write for ``penalty``."""
    return f"{signed(-penalty)} {_packages_words()}"


def _built_effect() -> str:
    return _off_balance_band(combat.fumble_table())[3]


class OffBalanceEffectTest(SimpleTestCase):
    def test_the_studio_reads_the_engines_penalty(self) -> None:
        self.assertEqual(combat.OFF_BALANCE_PENALTY, combat_math.OFF_BALANCE_PENALTY)

    def test_the_effect_is_the_penalty_signed_as_a_cost(self) -> None:
        self.assertEqual(_built_effect(), _the_effect_for(combat.OFF_BALANCE_PENALTY))

    def test_the_table_and_the_lookup_follow_a_moved_penalty(self) -> None:
        with mock.patch.object(combat, "OFF_BALANCE_PENALTY", MOVED_PENALTY):
            self.assertEqual(_built_effect(), _the_effect_for(MOVED_PENALTY))
            top_face = _off_balance_band(combat.FUMBLE_TABLE)[0]
            for die in range(1, top_face + 1):
                with self.subTest(die=die):
                    self.assertEqual(
                        combat.fumble_result(die)["effect"],
                        _the_effect_for(MOVED_PENALTY),
                    )

    def test_every_other_band_keeps_the_packages_effect(self) -> None:
        for (threshold, key, label, effect), built in zip(
            combat.FUMBLE_TABLE, combat.fumble_table(), strict=True
        ):
            with self.subTest(key=key):
                self.assertEqual(built[:3], (threshold, key, label))
                if key != combat.FUMBLE_OFF_BALANCE:
                    self.assertEqual(built[3], effect)

    def test_a_package_effect_with_no_number_is_refused(self) -> None:
        threshold, key, label, _effect = _off_balance_band(combat.FUMBLE_TABLE)
        numberless = ((threshold, key, label, _packages_words()),)
        with mock.patch.object(combat, "FUMBLE_TABLE", numberless):
            with self.assertRaises(ValueError):
                combat.fumble_table()


class AttackPanelFumbleTest(AttackServiceTestBase):
    def test_an_off_balance_fumble_carries_the_built_effect(self) -> None:
        off_balance_face = 1
        with mock.patch.object(combat, "OFF_BALANCE_PENALTY", MOVED_PENALTY):
            result = self.resolve(ScriptedRoller(d20s=[1], d6s=[off_balance_face]))
        self.assertEqual(result["fumble"]["key"], combat.FUMBLE_OFF_BALANCE)
        self.assertEqual(result["fumble"]["effect"], _the_effect_for(MOVED_PENALTY))


class GamesMasterPromptFumbleTest(SimpleTestCase):
    def test_the_prompt_says_a_moved_penalty(self) -> None:
        from gm.engine import system_prompt

        # The prompt is built once and held for the process (#70), so one
        # built before this test would never see the moved penalty, and one
        # built under it would be served to every later test (#481): forget
        # it before the patch and again after.
        forget_values_derived_from_rules()
        self.addCleanup(forget_values_derived_from_rules)
        with mock.patch.object(combat, "OFF_BALANCE_PENALTY", MOVED_PENALTY):
            prompt = system_prompt()
        self.assertIn(_the_effect_for(MOVED_PENALTY).lower(), prompt)


#: The package whose copy of the penalty no studio module may read.
RULES_PACKAGE = "tarmar_rules"
#: The name it keeps that copy under.
PENALTY_NAME = "OFF_BALANCE_PENALTY"


def _rules_package_names(tree: ast.Module) -> set[str]:
    """The names a module binds to ``tarmar_rules`` or one of its modules:
    ``import tarmar_rules``, ``import tarmar_rules.combat as rules`` and
    ``from tarmar_rules import combat`` alike."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == RULES_PACKAGE:
                    names.add(alias.asname or alias.name.split(".")[0])
        elif (
            isinstance(node, ast.ImportFrom)
            and (node.module or "").split(".")[0] == RULES_PACKAGE
        ):
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def _root_name(node: ast.expr) -> str | None:
    """The name an attribute chain starts from: ``tarmar_rules`` for
    ``tarmar_rules.combat.OFF_BALANCE_PENALTY``."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def penalty_reads(tree: ast.Module) -> list[int]:
    """The lines of a module that read tarmar_rules' penalty, imported by
    name or reached as an attribute of the package or one of its modules."""
    package_names = _rules_package_names(tree)
    lines = []
    for node in ast.walk(tree):
        imported = (
            isinstance(node, ast.ImportFrom)
            and (node.module or "").split(".")[0] == RULES_PACKAGE
            and any(alias.name == PENALTY_NAME for alias in node.names)
        )
        reached = (
            isinstance(node, ast.Attribute)
            and node.attr == PENALTY_NAME
            and _root_name(node.value) in package_names
        )
        if imported or reached:
            lines.append(node.lineno)
    return lines


class NoSecondSourceTest(SimpleTestCase):
    """No studio module reads tarmar_rules' copy of the penalty."""

    def test_no_module_reads_the_packages_penalty(self) -> None:
        readers = sorted(
            f"{relative}:{line}"
            for relative, tree in studio_modules()
            for line in penalty_reads(tree)
        )
        self.assertEqual(readers, [])

    def test_every_way_of_reaching_it_is_seen(self) -> None:
        for source in (
            "from tarmar_rules import OFF_BALANCE_PENALTY",
            "from tarmar_rules.combat import OFF_BALANCE_PENALTY as cost",
            "import tarmar_rules\nx = tarmar_rules.combat.OFF_BALANCE_PENALTY",
            "import tarmar_rules.combat as rules\nx = rules.OFF_BALANCE_PENALTY",
            "from tarmar_rules import combat\nx = combat.OFF_BALANCE_PENALTY",
        ):
            with self.subTest(source=source):
                self.assertTrue(penalty_reads(ast.parse(source)))

    def test_the_engines_own_is_not_counted(self) -> None:
        source = (
            "from tarmar_engine import combat_math\nx = combat_math.OFF_BALANCE_PENALTY"
        )
        self.assertEqual(penalty_reads(ast.parse(source)), [])
