"""The refusal scan finds every way a refusal's words can be fixed in code (#97)."""

import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from common.tests.refusal_scan import literal_refusals, literal_returns, literal_words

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


class LiteralRefusalsTest(SimpleTestCase):
    def test_each_fixed_shape_is_found_and_configured_words_are_not(self):
        with tempfile.TemporaryDirectory() as scratch:
            module = Path(scratch) / "refusing.py"
            module.write_text(SOURCE, encoding="utf-8")
            found = literal_refusals(
                module, {"Refusal"}, structure_keywords=frozenset({"field"})
            )
        self.assertEqual(found, [f"refusing.py:{line}" for line in range(7, 15)])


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
        Consult GM were missed that way."""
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
