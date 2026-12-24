"""The refusal scan finds every way a refusal's words can be fixed in code (#97)."""

import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from common.tests.refusal_scan import (
    MODULE_LEVEL,
    imported_words,
    literal_refusals,
    literal_returns,
    literal_words,
    misplaced_joiners,
    writers,
)

SOURCE = """
WORDS = "a sentence written in code"
NOT_WORDS = 3


def refuse(said, name, status):
    raise Refusal("a literal")
    raise Refusal(f"an f-string for {name}")
    raise Refusal(WORDS)
    raise Refusal(message=WORDS)
    raise Refusal(WORDS.format(name=name))
    raise Refusal("{name} refused".format(name=name))
    raise Refusal(WORDS + name)
    raise Refusal("refused: %s" % name)
    raise Refusal(said.refused)
    raise Refusal(said.refused.format(name=name))
    raise Refusal(said.refused, field="name")
    raise Refusal(NOT_WORDS, status=status)
"""


def scanned(source: str, scan, *arguments, name: str = "scanned.py", **options):
    """Run ``scan`` over ``source`` written to a scratch module."""
    with tempfile.TemporaryDirectory() as scratch:
        module = Path(scratch) / name
        module.write_text(source, encoding="utf-8")
        return scan(module, *arguments, **options)


#: Each way a refusal's words could be fixed that the scan once missed
#: (#261), lines 17 to 30, then the shapes that are not fixed words.
HIDDEN = """from common.tests.refusal_scan_fixture import REASON_CODE, SENTENCE
import common.tests.refusal_scan_fixture as kept

PAIR, OTHER = "first words", said_elsewhere
BUILT = "built " + "words"
REASONS = {"dead": "is dead"}
CHOICES = ("one way", "another way")


class Refuser:
    REASON = "a class attribute"

    def refuse(self, said, name, key):
        message = "a local sentence"
        longer = message + name
        for reason in CHOICES:
            raise Refusal(reason)
        raise Refusal(message)
        raise Refusal(longer)
        raise Refusal(said.reason or "a fallback")
        raise Refusal(" ".join(["joined", name]))
        raise Refusal(", ".join(CHOICES))
        raise Refusal(REASONS[key])
        raise Refusal(PAIR)
        raise Refusal(BUILT)
        raise Refusal("shouted".upper())
        raise Refusal(self.REASON)
        raise Refusal(SENTENCE)
        raise Refusal(kept.SENTENCE)
        raise Refusal(*CHOICES)
        raise Refusal(said.reason or said.other)
        raise Refusal(OTHER)
        raise Refusal(REASON_CODE)
        raise Refusal(said.reason, {"seat": "taken"})
        raise Refusal(", ".join(said.names))
"""


class LiteralRefusalsTest(SimpleTestCase):
    def test_each_fixed_shape_is_found_and_configured_words_are_not(self):
        found = scanned(
            SOURCE,
            literal_refusals,
            {"Refusal"},
            structure_keywords=frozenset({"field"}),
        )
        self.assertEqual(found, [f"scanned.py:{line}" for line in range(7, 15)])

    def test_words_bound_joined_read_by_key_or_imported_are_found(self):
        """A sentence kept in a local, a tuple, a built constant, a class
        attribute, a container or another module, or behind an ``or`` or a
        method, was handed to a refusal without the scan seeing it (#261).
        A container literal of data and an imported reason code are not
        words."""
        found = scanned(HIDDEN, literal_refusals, {"Refusal"})
        self.assertEqual(found, [f"scanned.py:{line}" for line in range(17, 31)])

    def test_a_string_method_called_through_the_type_reads_its_first_argument(
        self,
    ):
        """``str.format("…", name=name)`` is ``"…".format(name=name)``, and
        ``str.join(", ", words)`` a join of them: both were unread (the
        refusal-scan review of tarmar-studio #246). Called through the type
        on configured words, or joining them, they are not fixed."""
        source = (
            "WORDS = ('one way', 'another way')\n"
            "def refuse(said, name):\n"
            "    raise Refusal(str.format('{name} refused', name=name))\n"
            "    raise Refusal(str.upper('shouted'))\n"
            "    raise Refusal(str.join(', ', WORDS))\n"
            "    raise Refusal(str.join(', ', ['joined', name]))\n"
            "    raise Refusal(str.format(said.refused, name=name))\n"
            "    raise Refusal(str.join(', ', said.names))\n"
            "    raise Refusal(str.format(said.refused, said.other))\n"
            "    raise Refusal(str(said.refused))\n"
        )
        self.assertEqual(
            scanned(source, literal_refusals, {"Refusal"}),
            [f"scanned.py:{line}" for line in range(3, 7)],
        )

    def test_words_returned_behind_an_or_are_found(self):
        found = scanned(
            "def guest(holder):\n    return holder.name or 'guest'\n",
            literal_returns,
            {"guest"},
        )
        self.assertEqual(found, ["scanned.py:2"])

    def test_words_returned_by_a_helper_are_found_where_it_is_called(self):
        """``refuse(_message())`` with a helper that returns a literal was
        unread, and so was a helper returning another's (#261); a helper that
        returns configured words is not fixed."""
        source = (
            "def _message():\n"
            "    return 'a sentence in a helper'\n"
            "def _relayed():\n"
            "    return _message()\n"
            "def _configured(words):\n"
            "    return words.refused\n"
            "class Sheet:\n"
            "    def _reason(self):\n"
            "        return 'a method sentence'\n"
            "    def refuse(self, words):\n"
            "        raise Refusal(self._reason())\n"
            "def refuse(words):\n"
            "    raise Refusal(_message())\n"
            "    raise Refusal(_relayed())\n"
            "    raise Refusal(_configured(words))\n"
        )
        self.assertEqual(
            scanned(source, literal_refusals, {"Refusal"}),
            ["scanned.py:11", "scanned.py:13", "scanned.py:14"],
        )


#: A module whose returned lines are fixed in three ways and configured in two.
RETURNING = """
def guest(holder, words):
    return holder.username if holder else "guest"

def purse(held, words):
    return words.consult if held else f"{held} gp"

def closed(note):
    return note + "."

def configured(words, many):
    return words.many if many else words.one
"""


class LiteralReturnsTest(SimpleTestCase):
    def test_a_conditional_expression_is_read_on_both_branches(self):
        """``a if c else "words"`` hides a literal from a scan that reads only
        the whole expression (#136): ``control.py``'s guest and ``purse.py``'s
        Consult DM were missed that way."""
        with tempfile.TemporaryDirectory() as scratch:
            module = Path(scratch) / "returning.py"
            module.write_text(RETURNING)
            found = literal_returns(module, {"guest", "purse", "closed", "configured"})
        self.assertEqual(found, ["returning.py:3", "returning.py:6"])


#: A module that writes words in two places (a sentence and the "and" inside an
#: f-string) and none in the places that are not words: its docstring, a dict
#: key, a subscript, an annotation, a format spec, a joiner of punctuation and
#: the structure it is told to skip.
WORDY = """\"\"\"A docstring is not a sentence.\"\"\"

SUFFIX = "_help"


def help_for(words: "Words") -> dict[str, str]:
    \"\"\"Also a docstring.\"\"\"
    plain = "; ".join([words.a, words.b])
    spaced = f"{words.count:g}"
    entries = {"key": words.entry}
    entries["more"] = "a sentence"
    return {**entries, "joined": f"{plain} and {spaced}"}
"""


class LiteralWordsTest(SimpleTestCase):
    def test_every_literal_with_a_letter_is_found_outside_what_is_not_words(self):
        with tempfile.TemporaryDirectory() as scratch:
            module = Path(scratch) / "wordy.py"
            module.write_text(WORDY)
            found = literal_words(module, structure=frozenset({"_help"}))
        # "a sentence" on line 11 and the " and " inside the f-string on line 12.
        self.assertEqual(found, ["wordy.py:11", "wordy.py:12"])

    def test_only_the_named_functions_are_read(self):
        with tempfile.TemporaryDirectory() as scratch:
            module = Path(scratch) / "wordy.py"
            module.write_text(WORDY)
            self.assertEqual(
                literal_words(module, functions=frozenset({"help_for"})),
                ["wordy.py:11", "wordy.py:12"],
            )
            self.assertEqual(
                literal_words(module, functions=frozenset({"elsewhere"})), []
            )


#: Words outside every function (lines 1 and 4), in an async function
#: (line 8), and a key suffix written twice (lines 2 and 5).
PLACES = """NOTE = "a module-level sentence"
SUFFIX = "_help"

class Sheet:
    label = "a class body sentence"
    other_suffix = "_help"

async def fetch(words):
    return "an async sentence"

def configured(words):
    return words.line
"""


class LiteralWordsPlacesTest(SimpleTestCase):
    def test_code_outside_every_function_is_read_by_its_own_name(self):
        """Module statements and class bodies were read only when the whole
        module was (#261)."""
        self.assertEqual(
            scanned(PLACES, literal_words, functions=frozenset({MODULE_LEVEL})),
            ["scanned.py:1", "scanned.py:2", "scanned.py:5", "scanned.py:6"],
        )

    def test_an_async_function_is_read_by_name(self):
        self.assertEqual(
            scanned(PLACES, literal_words, functions=frozenset({"fetch"})),
            ["scanned.py:9"],
        )

    def test_a_structure_value_is_allowed_once(self):
        """A second copy of a structure value is a DRY gap the scan let
        through (#261)."""
        self.assertEqual(
            scanned(
                PLACES,
                literal_words,
                structure=frozenset({"_help"}),
                functions=frozenset({MODULE_LEVEL}),
            ),
            ["scanned.py:1", "scanned.py:5", "scanned.py:6"],
        )


#: Places of each kind, for :func:`writers`: a module constant, class
#: attributes, methods of two classes with one name, a nested function, a
#: field name and a key (structure by their shape), and a joiner.
WRITERS = """NOTE = "a module-level sentence"
FIELDS = ("strength", "dexterity")


class Sheet:
    label = "a class body sentence"
    lookups = {"status": "status__isnull"}

    def summary(self, words):
        return words.a + " / " + "Sheet's own words"


class Other:
    def summary(self, words):
        return words.a


def outer(words):
    def inner():
        return "nested words"

    return inner, words.b, "outer words", "more outer words"
"""


def no_joiner(node, parents, function) -> bool:
    """No joiner may stand anywhere."""
    return False


class WritersTest(SimpleTestCase):
    """Each place's strings, by qualified name, so a list of places cannot
    grow inside a place it already holds (#261)."""

    def test_each_place_is_read_by_its_qualified_name(self):
        self.assertEqual(
            scanned(WRITERS, writers, no_joiner),
            {
                "NOTE": ("a module-level sentence",),
                "Sheet.label": ("a class body sentence",),
                "Sheet.summary": (" / ", "Sheet's own words"),
                "outer.inner": ("nested words",),
                "outer": ("outer words", "more outer words"),
            },
        )

    def test_a_word_added_in_a_listed_place_is_found(self):
        grown = WRITERS.replace(
            '"Sheet\'s own words"', '"Sheet\'s own words" + "more words"'
        )
        self.assertEqual(
            scanned(grown, writers, no_joiner)["Sheet.summary"],
            (" / ", "Sheet's own words", "more words"),
        )

    def test_a_word_run_into_a_joiner_is_found(self):
        """An f-string's ``)`` that becomes ``), and more`` keeps the count of
        strings and changes the string."""
        source = 'def summary(words):\n    return f"{words.a} ({words.b})"\n'
        grown = source.replace(')"', '), and steady"')
        self.assertEqual(scanned(source, writers, no_joiner), {"summary": (" (", ")")})
        self.assertEqual(
            scanned(grown, writers, no_joiner), {"summary": (" (", "), and steady")}
        )

    def test_a_new_class_attribute_is_a_new_place(self):
        grown = WRITERS.replace(
            '    label = "a class body sentence"\n',
            '    label = "a class body sentence"\n    title = "another title"\n',
        )
        self.assertEqual(
            scanned(grown, writers, no_joiner)["Sheet.title"], ("another title",)
        )

    def test_a_name_shaped_string_is_a_key_only_where_a_key_stands(self):
        """One rule for an identifier-shaped string (#261): a key where a key
        stands, words anywhere else, so a state the sheet prints is found."""
        source = (
            'FIELDS = ("strength", "is_dragonborn")\n'
            'NAMES = {"one": "first_name"}\n'
            "def lookup(row, query, state):\n"
            '    total = row["name"], row.get("total_xp", "unhurt")\n'
            '    kept = getattr(row, f"effective_{state}"), hasattr(row, "hp")\n'
            '    setattr(row, "hp", "dying")\n'
            '    query.filter("pk").values_list("pk", "name").order_by("name")\n'
            '    row.save(update_fields=["hp"])\n'
            '    marks = {f"{state}__isnull": False for state in FIELDS}\n'
            '    if state == "dead" or state in ("down", "out"):\n'
            '        return row._sum_field("stops_mod")\n'
            '    return "unconscious"\n'
        )
        self.assertEqual(
            scanned(
                source,
                writers,
                no_joiner,
                key_readers=frozenset({"_sum_field"}),
            ),
            {"lookup": ("unhurt", "dying", "unconscious")},
        )

    def test_a_name_keyword_is_words(self):
        """``name=`` names a thing a player may read, not a key."""
        source = 'def thing():\n    return Thing(name="dead")\n'
        self.assertEqual(scanned(source, writers, no_joiner), {"thing": ("dead",)})

    def test_a_key_readers_name_is_a_key_only_where_it_is_read(self):
        """Without the module's own reader named, its argument is words."""
        source = 'def total(row):\n    return row._sum_field("stops_mod")\n'
        self.assertEqual(scanned(source, writers, no_joiner), {"total": ("stops_mod",)})

    def test_literal_words_reads_a_name_shaped_string_by_the_same_rule(self):
        source = (
            "def state(row):\n"
            '    if row.get("hp") == "dead":\n'
            '        return "dead"\n'
            '    return "unhurt"\n'
        )
        self.assertEqual(
            scanned(source, literal_words), ["scanned.py:3", "scanned.py:4"]
        )

    def test_a_structure_value_is_allowed_once_in_the_module(self):
        source = (
            'PREFIX = "load-"\n'
            "class Badge:\n"
            '    again = "load-"\n'
            "def badge(level):\n"
            '    return "load-" + level\n'
        )
        self.assertEqual(
            scanned(source, writers, no_joiner, frozenset({"load-"})),
            {"Badge.again": ("load-",), "badge": ("load-",)},
        )


class ImportedWordsTest(SimpleTestCase):
    def test_strings_containers_module_attributes_and_stars_are_found(self):
        """Only ``from x import NAME`` of a string was seen (#261)."""
        source = (
            "from common.tests.refusal_scan_fixture import NUMBERS, SENTENCES\n"
            "from common.tests.refusal_scan_fixture import SENTENCE as said\n"
            "from common.tests.refusal_scan_fixture import *\n"
            "import common.tests.refusal_scan_fixture as kept\n"
            "from pathlib import Path\n"
            "def use():\n"
            "    return kept.SENTENCE, kept.NUMBERS\n"
        )
        self.assertEqual(
            scanned(source, imported_words),
            [
                "SENTENCES",
                "said",
                "common.tests.refusal_scan_fixture.*",
                "kept.SENTENCE",
            ],
        )


class MisplacedJoinersTest(SimpleTestCase):
    def test_joiners_are_read_by_function_and_specs_are_not(self):
        source = (
            "def joined(words, count):\n"
            "    return words.a + ' = ' + f'{count:+d}'\n"
            "def listed(words):\n"
            "    return ', '.join(words.items)\n"
        )

        def may_stand(node, parents, function):
            return function == "listed"

        self.assertEqual(
            scanned(source, misplaced_joiners, may_stand),
            ["2 (joined): ' = '"],
        )
        self.assertEqual(
            scanned(
                source, misplaced_joiners, may_stand, functions=frozenset({"listed"})
            ),
            [],
        )
