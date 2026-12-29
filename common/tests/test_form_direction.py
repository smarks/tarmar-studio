"""A flex form says which way it runs (#236).

base.css lays every form out as a column (``form { display: flex;
flex-direction: column }``). A page sheet that gives one form its own
``display: flex`` and writes wrapping, alignment or a gap for a row, but no
``flex-direction``, still gets the column: the controls stack, and the form
reads as if the author never saw it. The quick-start form and the generators
each shipped that way. These tests read the sheets and fail on any rule that
makes a form flex and leaves its direction to the base rule, so a row form
cannot fall back to a column unnoticed, and a column form is written as one.

A direction counts only where it applies with the ``display: flex``: one in the
same block, or at the top level of a sheet. A ``flex-direction: row`` inside
``@media (max-width: 600px)`` or ``@media print`` leaves the desktop layout a
column, so it does not pass a form that is flex everywhere.

Only the sheets in ``static/css`` are read. Inline ``<style>`` blocks and
``{% block extra_styles %}`` are not scanned: none of them styles a form today,
and ``gate.html``, whose inline block does (``form { display: flex }``), does
not load base.css, so no column is inherited there.
"""

import re

from django.test import SimpleTestCase

from common.stylesheets import (
    TOP_LEVEL,
    rules_in_context,
    stylesheet,
    stylesheet_names,
)
from common.tests.css_source import TEMPLATE_ROOTS

# A <form ...> tag, whose template tags may contain a ">" of their own.
FORM_OPENING = re.compile(r"<form\b", re.IGNORECASE)
# A "{{" closes only at the first "}}" and a "{%" only at the first "%}", as
# Django reads them, and no other piece starts with "{{" or "{%". Each piece
# of a tag can then be read only one way, so a tag that never closes fails in
# time linear in its length. A tag piece that could end at either closer, or
# run past one, gave each run of tags many readings, and an unclosed tag full
# of them took exponential time to fail.
TEMPLATE_VARIABLE_PIECE = r"\{\{(?:[^}]|\}(?!\}))*\}\}"
TEMPLATE_STATEMENT_PIECE = r"\{%(?:[^%]|%(?!\}))*%\}"
FORM_TAG = re.compile(
    rf"<form\b(?:{TEMPLATE_VARIABLE_PIECE}|{TEMPLATE_STATEMENT_PIECE}"
    r"|[^>{]|\{(?![{%]))*>",
    re.IGNORECASE | re.DOTALL,
)
# Not preceded by a word character or a hyphen, so "data-class" and "subclass"
# are not the class attribute; a "}" before it (a closing template tag) is fine.
CLASS_ATTRIBUTE = re.compile(r'(?<![\w-])class="([^"]*)"')
ID_ATTRIBUTE = re.compile(r'(?<![\w-])id="([^"]*)"')
TEMPLATE_VARIABLE = re.compile(TEMPLATE_VARIABLE_PIECE)
# A class or id that is only a template variable: "{{ form_class }}".
BARE_TEMPLATE_VARIABLE = re.compile(r"(?<!\S)\{\{\s*(\w+)\s*\}\}(?!\S)")
INCLUDE_TAG = re.compile(r"\{%\s*include\b[^%]*%\}", re.DOTALL)
INCLUDE_LITERAL = re.compile(r'\b(\w+)="([^"{}]*)"')
TEMPLATE_STATEMENT = re.compile(TEMPLATE_STATEMENT_PIECE)
UNKNOWN_NAME = "\0"

FLEX_DISPLAY = re.compile(r"(?<![\w-])display:\s*(inline-)?flex\b")
# "flex-direction: <anything>" states a direction, so do "inherit" and "var(...)"
# (whatever they resolve to, the author chose it). "flex-flow" states one when
# it names a direction among its words ("flex-flow: wrap" alone does not).
FLEX_DIRECTION = re.compile(
    r"(?<![\w-])flex-direction:\s*[\w-]|"
    r"(?<![\w-])flex-flow:\s*(var\(|[^;]*\b(row|column|inherit|initial|unset|revert)\b)"
)
COMPOUND_SEPARATORS = re.compile(r"[\s>+~]+")


def form_tags(template_text: str) -> list[str]:
    """The opening ``<form ...>`` tags of a template."""
    return FORM_TAG.findall(template_text)


def include_literals(template_text: str) -> dict[str, set[str]]:
    """The literal values templates pass to includes, by variable name.

    ``{% include "x.html" with form_class="a-form" %}`` gives ``form_class`` the
    value ``a-form``. A partial whose form takes its class from such a variable
    is then known to render with those classes.
    """
    literals: dict[str, set[str]] = {}
    for tag in INCLUDE_TAG.findall(template_text):
        for name, value in INCLUDE_LITERAL.findall(tag):
            literals.setdefault(name, set()).add(value)
    return literals


def names_on_form_tag(
    tag: str, passed_literals: dict[str, set[str]] | None = None
) -> tuple[set[str], set[str]]:
    """The class names and ids a ``<form>`` tag states outright.

    A name that is only a template variable stands for the literals that
    includes pass for it (``passed_literals``); a name built from one
    (``{{ kind }}-form``) is not known until the page renders, so it is left
    out rather than guessed at.
    """
    passed_literals = passed_literals or {}
    classes: set[str] = set()
    identifiers: set[str] = set()
    for attribute_pattern, names in (
        (CLASS_ATTRIBUTE, classes),
        (ID_ATTRIBUTE, identifiers),
    ):
        for value in attribute_pattern.findall(tag):
            value = BARE_TEMPLATE_VARIABLE.sub(
                lambda match: " ".join(sorted(passed_literals.get(match[1], ()))),
                value,
            )
            value = TEMPLATE_VARIABLE.sub(UNKNOWN_NAME, value)
            value = TEMPLATE_STATEMENT.sub(" ", value)
            names.update(token for token in value.split() if UNKNOWN_NAME not in token)
    return classes, identifiers


def targets_a_form(selector: str, classes: set[str], identifiers: set[str]) -> bool:
    """Whether the last compound of ``selector`` can only match a ``<form>``."""
    last_compound = COMPOUND_SEPARATORS.split(selector.strip())[-1]
    if re.match(r"form\b", last_compound):
        return True
    named_classes = set(re.findall(r"\.([\w-]+)", last_compound))
    named_identifiers = set(re.findall(r"#([\w-]+)", last_compound))
    return bool(named_classes & classes) or bool(named_identifiers & identifiers)


def _applies_in(stated_context: str, flex_context: str) -> bool:
    """Whether a direction stated in one context holds where the flex is set.

    It does at the top level, in the same context, and in an at-rule nested
    inside the context it was stated in (``@media A`` covers ``@media A @supports B``).
    """
    return (
        stated_context == TOP_LEVEL
        or stated_context == flex_context
        or flex_context.startswith(f"{stated_context} @")
    )


def undirected_flex_forms(
    css_text: str, classes: set[str], identifiers: set[str]
) -> list[str]:
    """The selectors of forms that are ``display: flex`` with no direction.

    A direction counts when it is in the same at-rule context as the
    ``display: flex`` or at the top level of the sheet.
    """
    flex_contexts: dict[str, set[str]] = {}
    direction_contexts: dict[str, set[str]] = {}
    for context, selector, body in rules_in_context(css_text):
        if not targets_a_form(selector, classes, identifiers):
            continue
        if FLEX_DISPLAY.search(body):
            flex_contexts.setdefault(selector, set()).add(context)
        if FLEX_DIRECTION.search(body):
            direction_contexts.setdefault(selector, set()).add(context)

    flagged = []
    for selector, contexts in flex_contexts.items():
        stated_in = direction_contexts.get(selector, set())
        for context in sorted(contexts):
            if not any(_applies_in(stated, context) for stated in stated_in):
                flagged.append(selector if not context else f"{selector} ({context})")
    return flagged


def _form_names_in_templates() -> tuple[set[str], set[str], int]:
    """The classes and ids the templates put on a ``<form>``, and how many forms."""
    texts = [
        template.read_text()
        for template_root in TEMPLATE_ROOTS
        for template in template_root.rglob("*.html")
    ]
    passed_literals: dict[str, set[str]] = {}
    for text in texts:
        for name, values in include_literals(text).items():
            passed_literals.setdefault(name, set()).update(values)

    classes: set[str] = set()
    identifiers: set[str] = set()
    forms_found = 0
    forms_present = 0
    for text in texts:
        forms_present += len(FORM_OPENING.findall(text))
        for tag in form_tags(text):
            forms_found += 1
            tag_classes, tag_identifiers = names_on_form_tag(tag, passed_literals)
            classes |= tag_classes
            identifiers |= tag_identifiers
    assert forms_found == forms_present, (
        f"the form-tag pattern found {forms_found} of {forms_present} <form tags: "
        "it no longer reads every form, so the guard would miss some"
    )
    return classes, identifiers, forms_found


class FormDirectionTest(SimpleTestCase):
    def test_every_flex_form_states_its_direction(self):
        classes, identifiers, forms_found = _form_names_in_templates()
        self.assertGreater(forms_found, 30)
        self.assertIn("quick-start-form", classes)
        self.assertIn("generate-form", identifiers)
        # Forms whose class an include passes in as a literal (#236).
        self.assertIn("magic-bounds-restore-form", classes)
        self.assertIn("working-grant-withdraw-form", classes)

        undirected = []
        for name in stylesheet_names():
            for selector in undirected_flex_forms(
                stylesheet(name), classes, identifiers
            ):
                undirected.append(f"{selector} ({name})")

        self.assertEqual(
            undirected,
            [],
            "these forms are display: flex with no flex-direction where they are "
            "flex, so base.css's column applies: write flex-direction: row (or "
            "column) on each",
        )


class UndirectedFlexFormsTest(SimpleTestCase):
    """The decision itself, on small sheets, apart from the real CSS."""

    CLASSES = {"row-form", "plain-form"}
    IDENTIFIERS = {"id-form"}

    def flagged(self, css_text: str) -> list[str]:
        return undirected_flex_forms(css_text, self.CLASSES, self.IDENTIFIERS)

    def test_a_flex_form_with_no_direction_where_it_is_flex_is_flagged(self):
        cases = {
            "no direction at all": (
                ".row-form { display: flex; flex-wrap: wrap; gap: 1rem; }",
                ".row-form",
            ),
            "flex-flow with only a wrap states no direction": (
                ".row-form { display: flex; flex-flow: wrap; }",
                ".row-form",
            ),
            "a flex in a media block needs a direction that applies there": (
                "@media (min-width: 900px) { .row-form { display: flex; } }",
                ".row-form (@media (min-width: 900px))",
            ),
            "a direction in a longer media name does not cover a shorter one": (
                "@media (min-width: 9000px) { .row-form { flex-direction: row; } }"
                "@media (min-width: 900px) { .row-form { display: flex; } }",
                ".row-form (@media (min-width: 900px))",
            ),
            "a statement at-rule is not part of the next selector": (
                '@charset "utf-8"; @layer base, forms; @import url("x.css");'
                ".row-form { display: flex; }",
                ".row-form",
            ),
        }
        for label, (css, selector) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.flagged(css), [selector])

    def test_a_flex_form_that_states_a_direction_passes(self):
        for statement in (
            "flex-direction: row;",
            "flex-direction: column;",
            "flex-direction: inherit;",
            "flex-direction: var(--form-direction);",
            "flex-flow: row wrap;",
            "flex-flow: column nowrap;",
            "flex-flow: var(--form-flow);",
        ):
            with self.subTest(statement=statement):
                css = f".row-form {{ display: flex; {statement} }}"
                self.assertEqual(self.flagged(css), [])

    def test_what_is_not_flagged(self):
        cases = {
            "a direction in another rule of the same context": (
                ".row-form { display: flex; } .row-form { flex-direction: row; }"
            ),
            "a top-level direction covers a flex set in a media block": (
                ".row-form { flex-direction: row; }"
                "@media (min-width: 900px) { .row-form { display: flex; } }"
            ),
            "a direction in an enclosing at-rule covers a nested flex": (
                "@media (min-width: 900px) { .row-form { flex-direction: row; } }"
                "@media (min-width: 900px) { @supports (display: flex) "
                "{ .row-form { display: flex; } } }"
            ),
            "comments and other selectors are not read as forms": (
                "/* .row-form { display: flex; } */"
                ".not-a-form { display: flex; }"
                ".plain-form { display: grid; }"
                ".row-form .inner { display: flex; }"
            ),
        }
        for label, css in cases.items():
            with self.subTest(label):
                self.assertEqual(self.flagged(css), [])

    def test_a_direction_set_only_in_a_media_block_does_not_pass(self):
        for condition in ("(max-width: 600px)", "print"):
            with self.subTest(condition=condition):
                css = (
                    ".row-form { display: flex; gap: 1rem; }"
                    f"@media {condition} {{ .row-form {{ flex-direction: row; }} }}"
                )
                self.assertEqual(self.flagged(css), [".row-form"])

    def test_a_form_is_found_by_element_class_or_id(self):
        for selector in ("form", ".page form", ".row-form", "#id-form", "form.x"):
            with self.subTest(selector=selector):
                css = f"{selector} {{ display: inline-flex; }}"
                self.assertEqual(self.flagged(css), [selector])


class FormTagReadingTest(SimpleTestCase):
    def test_a_greater_than_sign_inside_a_template_tag_does_not_end_the_tag(self):
        text = '<form method="post" {% if a > b %}class="row-form"{% endif %}>'

        self.assertEqual(form_tags(text), [text])
        self.assertEqual(names_on_form_tag(text), ({"row-form"}, set()))

    def test_a_template_variable_ends_only_at_its_own_closer(self):
        # Django ends "{{" at "}}", so the "%}" and the ">" are inside it.
        text = '<form {{ a %} > b }} class="row-form">'

        self.assertEqual(form_tags(text), [text])

    def test_a_tag_that_never_closes_is_given_up_on(self):
        # Each "{%}}{{%" could once be split between variables and statements
        # in many ways, and the pattern tried them all before failing.
        text = "<form " + "{%}}{{%" * 5000

        self.assertEqual(form_tags(text), [])

    def test_a_tag_over_several_lines_is_read_whole(self):
        text = '<form\n  method="post"\n  class="a b"\n  id="c">'

        self.assertEqual(names_on_form_tag(form_tags(text)[0]), ({"a", "b"}, {"c"}))

    def test_a_name_built_from_a_template_variable_is_left_out(self):
        tag = '<form class="{{ kind }}-form fixed" id="{{ prefix }}-id">'

        self.assertEqual(names_on_form_tag(tag), ({"fixed"}, set()))

    def test_a_bare_template_variable_is_the_literals_includes_pass_for_it(self):
        include = '{% include "x.html" with form_class="a-form" other="q" %}'
        another = "{% include 'y.html' with form_class=\"b-form\" %}"
        literals = include_literals(include + another)
        tag = '<form class="{{ form_class }} fixed" id="{{ other }}">'

        self.assertEqual(literals["form_class"], {"a-form", "b-form"})
        self.assertEqual(
            names_on_form_tag(tag, literals), ({"a-form", "b-form", "fixed"}, {"q"})
        )

    def test_a_variable_no_include_passes_a_literal_for_is_left_out(self):
        tag = '<form class="{{ form_class }} fixed">'

        self.assertEqual(names_on_form_tag(tag, {}), ({"fixed"}, set()))

    def test_only_the_class_attribute_is_a_class(self):
        tag = '<form data-class="x" subclass="y" class="z" data-id="q" id="w">'

        self.assertEqual(names_on_form_tag(tag), ({"z"}, {"w"}))
