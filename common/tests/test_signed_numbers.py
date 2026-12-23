"""``common.signed_numbers.signed``: the site's one modifier formatter
(#342), shared by the Games Master's prompt, the battle pages, the character
sheet and its dice logs."""

import ast
import re
import string
import tomllib
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from common.signed_numbers import MINUS_SIGN, signed
from common.test_helpers import studio_modules
from common.tests.test_role_names import _string_values


class SignedTest(SimpleTestCase):
    def test_a_positive_number_gains_a_plus(self) -> None:
        self.assertEqual(signed(2), "+2")

    def test_zero_takes_the_plus_as_the_rules_write_it(self) -> None:
        """The rules pages' worked fight writes "DEX +0" and "STR +0"."""
        self.assertEqual(signed(0), "+0")

    def test_a_negative_number_takes_the_typographic_minus(self) -> None:
        self.assertEqual(signed(-3), "−3")
        self.assertNotIn("-", signed(-3))


class BrowserTwinTest(SimpleTestCase):
    """api.js's ``formatSigned`` repaints what the server's ``signed`` drew,
    so the two must write the same minus (#342)."""

    def test_api_js_writes_the_same_minus_sign(self) -> None:
        api_js = (settings.BASE_DIR / "static" / "js" / "api.js").read_text()
        declared = re.search(r"const MINUS_SIGN = '\\u([0-9a-fA-F]{4})';", api_js)
        if declared is None:
            raise AssertionError("api.js no longer declares MINUS_SIGN")
        self.assertEqual(chr(int(declared.group(1), 16)), MINUS_SIGN)


#: The one module allowed a ``:+d`` format: a dice specification keeps the
#: ASCII sign, because it is data that is parsed back
#: (``common.rolling.dice_expression``).
HAND_SIGNED_ALLOWED = frozenset({"common/rolling.py"})


#: A printf-style conversion that signs its number: ``%+d``, ``%+3i``.
_SIGNING_PERCENT = re.compile(r"%[-#0 ]*\+[-#0 +]*\d*[di]")


def _signs_in_format_spec(node: ast.FormattedValue) -> bool:
    """``f"{n:+d}"``: an f-string field whose spec begins with a sign."""
    return isinstance(node.format_spec, ast.JoinedStr) and any(
        isinstance(part, ast.Constant) and "+" in str(part.value)
        for part in node.format_spec.values
    )


def _signs_in_format_string(text: str) -> bool:
    """``"{:+d}"``: a ``str.format`` template with a field whose spec signs
    its number. A template that does not parse is not a format string."""
    try:
        fields = list(string.Formatter().parse(text))
    except ValueError:
        return False
    return any(spec and "+" in spec for _literal, _name, spec, _conv in fields)


def _constant_text(node: ast.expr) -> str:
    return (
        node.value
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        else ""
    )


def hand_signed_lines(tree: ast.Module) -> list[int]:
    """The lines of a module that sign a number by a format spec rather than
    through ``signed``: an f-string's ``{n:+d}``, a ``"{:+d}".format(n)``
    and a ``"%+d" % n``."""
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FormattedValue) and _signs_in_format_spec(node):
            lines.append(node.lineno)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
            and _signs_in_format_string(_constant_text(node.func.value))
        ):
            lines.append(node.lineno)
        elif (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Mod)
            and _SIGNING_PERCENT.search(_constant_text(node.left))
        ):
            lines.append(node.lineno)
    return lines


class NoHandSignedNumberTest(SimpleTestCase):
    """Every signed modifier goes through ``signed`` (#342): four helpers and
    a dozen ``f"{n:+d}"`` lines each wrote the hyphen minus, and two wrote
    zero bare, so one page said −2 where the next said -2."""

    def test_no_module_signs_a_number_with_a_format_spec(self) -> None:
        hand_signed = sorted(
            f"{relative}:{line}"
            for relative, tree in studio_modules()
            if relative not in HAND_SIGNED_ALLOWED
            for line in hand_signed_lines(tree)
        )
        self.assertEqual(hand_signed, [])

    def test_every_way_of_signing_by_hand_is_seen(self) -> None:
        for source in (
            'f"{n:+d}"',
            'f"{n:+}"',
            '"{:+d}".format(n)',
            '"DEX {dex:+d}".format(dex=n)',
            '"%+d" % n',
            '"STR %+3d" % (n,)',
        ):
            with self.subTest(source=source):
                self.assertTrue(hand_signed_lines(ast.parse(source)))

    def test_unsigned_formats_are_not_counted(self) -> None:
        for source in (
            'f"{n:d}"',
            'f"{n:>3}"',
            '"{:d} + {:d}".format(a, b)',
            '"%d%%" % n',
            '"a + b".format()',
        ):
            with self.subTest(source=source):
                self.assertEqual(hand_signed_lines(ast.parse(source)), [])


#: A minus typed before a field of an f-string: the typographic one, or a
#: hyphen spaced as an operator ("INT - {n}") or set as a sign after a space,
#: an opening bracket, an equals sign or a colon ("from -{limit}", "(-{n})",
#: "[-{n}]", "DEX=-{n}", "DEX:-{n}"). A hyphen joining two words or two
#: numbers ("0-{top}",
#: "load-{n}", "{low}-{high}") is no minus, nor is a list's "- {line}". A
#: hyphen that opens the string is left out too: it is how Django names a
#: descending order ("-{field}"), as often as it is a sign.
_MINUS_BEFORE_A_FIELD = re.compile(rf"({MINUS_SIGN}\s?|\S - |[\s(\[=:]-)$")


def hand_typed_minus_lines(tree: ast.Module) -> list[int]:
    """The lines of a module that type a minus before an interpolated
    value, rather than taking the sign from ``signed`` or ``signed_term`` (or
    the operator from ``MINUS_SIGN``)."""
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.JoinedStr)
        for before, after in zip(node.values, node.values[1:])
        if isinstance(before, ast.Constant)
        and isinstance(after, ast.FormattedValue)
        and _MINUS_BEFORE_A_FIELD.search(str(before.value))
    ]


class NoHandTypedMinusTest(SimpleTestCase):
    """A minus before a number is written by the one writer (#342 review):
    the literacy log typed a hyphen ("INT - 2") where the sheet typed U+2212,
    and the range refusals a hyphen before their lower bound.

    What this cannot see is a negative number printed with ``str``, as the
    survival save's penalty was ("CON 15 -5"): whether a value can be
    negative is not in the source, and a guard on names (``penalty``,
    ``modifier``, ``bonus``) flags magnitudes and labels as often as signed
    numbers."""

    def test_no_module_types_a_minus_before_a_field(self) -> None:
        typed = sorted(
            f"{relative}:{line}"
            for relative, tree in studio_modules()
            for line in hand_typed_minus_lines(tree)
        )
        self.assertEqual(typed, [])

    def test_every_typed_minus_is_seen(self) -> None:
        for source in (
            'f"INT - {n}"',
            f'f"INT {MINUS_SIGN} {{n}}"',
            f'f"{MINUS_SIGN}{{n}} to hit"',
            'f"from -{limit} to {limit}"',
            'f"STR (-{n})"',
            'f"rolls [-{n}]"',
            'f"DEX=-{n}"',
            'f"DEX:-{n}"',
        ):
            with self.subTest(source=source):
                self.assertTrue(hand_typed_minus_lines(ast.parse(source)))

    def test_a_hyphen_that_is_no_minus_is_not_counted(self) -> None:
        for source in (
            'f"0-{top} lbs"',
            'f"{low}-{high}"',
            'f"load-{n}"',
            'f"-{field}"',
            'f"- {line}"',
            'f"  - {reason}"',
            'f"INT {MINUS_SIGN} {n}"',
        ):
            with self.subTest(source=source):
                self.assertEqual(hand_typed_minus_lines(ast.parse(source)), [])


#: A hyphen set as a sign before a number in the wording ("at -35", "-1 to
#: most rolls"), or before the placeholder a number fills ("at -{penalty}"),
#: where a hyphen joining two numbers ("0-2", "1d6-1", "{low}-{high}") is none.
_HYPHEN_BEFORE_A_NUMBER = re.compile(r"(^|[\s(])-[\d{]")


class NoHandTypedMinusInTheWordingTest(SimpleTestCase):
    """The wording files type a modifier's minus as the site's one, U+2212,
    as ``signed`` writes it: the survival save's help said "CON - 5" beside
    a sheet that wrote "CON 15 − 5" (#342 review).

    Python source is not swept for a literal so: there a hyphen before a
    number is as often an argument ("-1" to git), an SVG transform or JSON
    shown to the AI-Game Master, which must stay ASCII."""

    def test_no_wording_types_a_hyphen_for_a_minus(self) -> None:
        typed = [
            f"{path.name}: {value!r}"
            for path in sorted((Path(settings.BASE_DIR) / "config").glob("*.toml"))
            for value in _string_values(tomllib.loads(path.read_text(encoding="utf-8")))
            if _HYPHEN_BEFORE_A_NUMBER.search(value)
        ]
        self.assertEqual(typed, [], "\n".join(typed))

    def test_the_pattern_tells_a_minus_from_a_range(self) -> None:
        for text, typed in (
            ("at -35 with", True),
            ("-1 to most rolls", True),
            ("(-2 injured)", True),
            ("at -{penalty} to hit", True),
            ("(-{modifier})", True),
            ("{low}-{high}", False),
            ("0-2 megahexes", False),
            ("1d6-1", False),
            (f"at {MINUS_SIGN}35", False),
        ):
            with self.subTest(text=text):
                self.assertEqual(bool(_HYPHEN_BEFORE_A_NUMBER.search(text)), typed)
