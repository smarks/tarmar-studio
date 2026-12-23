"""The stylesheet contrast audit, and the guard it exists to provide (#306).

The bug this prevents shipped and stayed shipped: the classic arena's sheet
inverted the page's ground and ink but repainted only some of the components
standing on them, so the battle log and every error notice rendered as
near-white text on a near-white panel. Nothing failed, because valid CSS that
renders an unreadable page is still valid CSS.

:class:`EveryRegisteredThemeIsReadableTest` is the guard. The rest of this
module exists so the guard can be trusted: a check nobody has watched fail is
indistinguishable from a check that cannot fail.
"""

import re
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from common import css_contrast
from common.css_contrast import (
    DECORATIVE_COMPONENTS,
    _blend,
    _is_layer_rule,
    _negated_states,
    audit_conditionals,
    audit_faded,
    audit_modified_descendants,
    audit_text_on_ground,
    audit_theme,
    colour_literals,
    conditional_layers,
    contrast_ratio,
    custom_properties,
    failures,
    relative_luminance,
    unaudited_rules,
    undefined_custom_properties,
)
from common.stylesheets import (
    TOP_LEVEL,
    rule_blocks,
    rule_bodies,
    rules_in_context,
    stylesheet,
    stylesheet_names,
    without_comments,
)
from common.theme import THEMES


class ContrastMathTest(SimpleTestCase):
    """The WCAG arithmetic, against values that can be checked by hand."""

    def test_black_on_white_is_the_maximum_ratio(self):
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0, places=2)

    def test_a_colour_against_itself_is_the_minimum_ratio(self):
        self.assertAlmostEqual(contrast_ratio("#7a7a7a", "#7a7a7a"), 1.0, places=6)

    def test_the_ratio_does_not_depend_on_which_colour_is_the_text(self):
        self.assertAlmostEqual(
            contrast_ratio("#123456", "#fedcba"),
            contrast_ratio("#fedcba", "#123456"),
            places=9,
        )

    def test_three_digit_shorthand_means_the_same_as_six(self):
        self.assertAlmostEqual(
            relative_luminance("#fff"), relative_luminance("#ffffff"), places=9
        )
        self.assertAlmostEqual(
            relative_luminance("#c00"), relative_luminance("#cc0000"), places=9
        )

    def test_the_failure_that_shipped_measures_as_unreadable(self):
        """#f1eff7 ink on the #f5f5f5 panel .dice-log used to render as."""
        self.assertLess(contrast_ratio("#f1eff7", "#f5f5f5"), 1.1)


class EveryRegisteredThemeIsReadableTest(SimpleTestCase):
    """No registered theme may produce text below WCAG AA. This is the guard.

    It enumerates ``common.theme.THEMES`` rather than naming sheets, so a
    theme added later is covered the day it is registered rather than the day
    somebody remembers to add it here.
    """

    def test_every_registered_theme_meets_wcag_aa(self):
        base = stylesheet("base.css")
        for theme in THEMES.values():
            with self.subTest(theme=theme.key):
                sheet = (
                    stylesheet(Path(theme.stylesheet).name) if theme.stylesheet else ""
                )
                unreadable = failures(base, sheet, theme.key)
                self.assertEqual(
                    unreadable,
                    [],
                    "Unreadable text:\n  "
                    + "\n  ".join(str(pairing) for pairing in unreadable),
                )

    def test_each_theme_actually_has_pairings_to_check(self):
        """Guards the test above: zero failures out of zero pairings is not a pass."""
        base = stylesheet("base.css")
        for theme in THEMES.values():
            with self.subTest(theme=theme.key):
                sheet = (
                    stylesheet(Path(theme.stylesheet).name) if theme.stylesheet else ""
                )
                self.assertGreater(len(audit_theme(base, sheet, theme.key)), 20)


class EverySheetTheSiteLoadsIsReadableTest(SimpleTestCase):
    """The same guard, over the component sheets rather than base.css alone (#730).

    The test above names two sheets. The site loads eighteen, and the fifteen
    component sheets were measured by nobody: eighteen text colours sat below
    AA on their own grounds -- a green at 3.30:1, a gold at 2.42:1, greys on
    tinted panels -- while the guard was green. Naming sheets is what let that
    happen, so this enumerates the directory: a sheet added tomorrow is
    audited the day it lands.

    This calls :func:`failures`, which is every audit the module has: text on
    an inherited ground, text on a component that paints itself, and both of
    those through each conditional block. #730 could only assert the first of
    the three, because the six painted-component pairings the other two found
    were undecided design questions about backgrounds; #732 settled them, so
    the guard is now the whole audit over the whole directory.
    """

    def _every_sheet_but_the_themes(self) -> str:
        """base.css and every component sheet, concatenated as the page loads them."""
        theme_sheets = {
            Path(theme.stylesheet).name for theme in THEMES.values() if theme.stylesheet
        }
        component_sheets = [
            name
            for name in stylesheet_names()
            if name != "base.css" and name not in theme_sheets
        ]
        self.assertGreater(len(component_sheets), 10)
        return "\n".join(
            [stylesheet("base.css")] + [stylesheet(name) for name in component_sheets]
        )

    def test_no_sheet_the_site_loads_puts_any_text_below_aa(self):
        """The whole audit over every sheet -- what #730 asked to be able to run."""
        sheets = self._every_sheet_but_the_themes()
        for theme in THEMES.values():
            with self.subTest(theme=theme.key):
                theme_sheet = (
                    stylesheet(Path(theme.stylesheet).name) if theme.stylesheet else ""
                )
                unreadable = failures(sheets, theme_sheet, theme.key)
                self.assertEqual(
                    unreadable,
                    [],
                    "Unreadable text:\n  "
                    + "\n  ".join(str(pairing) for pairing in unreadable),
                )

    def test_there_are_component_pairings_to_check(self):
        """Guards the test above: zero failures out of zero pairings is not a pass."""
        only_base = audit_text_on_ground(stylesheet("base.css"))
        every_sheet = audit_text_on_ground(self._every_sheet_but_the_themes())

        self.assertGreater(len(every_sheet), len(only_base) + 100)

    def test_the_painted_components_are_checked_too_not_only_the_ground_text(self):
        """The other half of the audit, which #730 could not assert (#732)."""
        painted = audit_theme(self._every_sheet_but_the_themes())

        self.assertGreater(len(painted), 100)

    def test_a_failure_in_a_component_sheet_is_reported_once_not_once_per_block(self):
        """The inflation #732 was filed for: six pairings read as 138.

        An unconditional failure used to come back from every ``@media`` block
        as well as from the sheet, so the count scaled with how many blocks
        the sheets happened to have rather than with how many things were
        wrong. Measured here over the live sheets with one planted failure, so
        it states the ratio of reports to problems rather than a fixed number.
        """
        sheets = self._every_sheet_but_the_themes()
        blocks = len(conditional_layers(sheets))
        self.assertGreater(blocks, 10, "the live sheets need blocks to inflate by")
        planted = sheets + "\n.planted-failure { background: #eeeeee; color: #dddddd; }"

        reported = failures(planted, "", "tarmar")

        self.assertEqual(
            [pairing.selector for pairing in reported], [".planted-failure"]
        )


class NoSheetHoldsRulesTheAuditCannotReadTest(SimpleTestCase):
    """The audit reads rules outside any at-rule and inside ``@media`` and
    ``@supports``, however nested; a rule anywhere else would paint the page
    unmeasured (280-292 review). No sheet holds one, and this keeps it so."""

    def test_every_sheet_the_site_loads_is_read_whole(self):
        for name in stylesheet_names():
            with self.subTest(sheet=name):
                self.assertEqual(unaudited_rules(stylesheet(name)), [])

    def test_a_rule_in_an_at_rule_the_audit_does_not_read_is_listed(self):
        for prelude in (
            "@layer base",
            "@container (min-width: 30em)",
            "@scope (.card)",
        ):
            with self.subTest(prelude=prelude):
                sheet = (
                    f"body{{color:#000}}\n{prelude} {{ .x, .y {{ color: #fff }} }}\n"
                )
                self.assertEqual(
                    unaudited_rules(sheet), [(prelude, ".x"), (prelude, ".y")]
                )

    def test_an_unread_at_rule_inside_a_conditional_block_is_listed(self):
        sheet = "@media print { .a { color: #000 } @layer x { .b { color: #fff } } }\n"
        self.assertEqual(unaudited_rules(sheet), [("@media print @layer x", ".b")])

    def test_a_style_rule_nested_in_another_is_listed(self):
        """Native CSS nesting is read by no audit (280-292 review)."""
        sheet = (
            ".card { color: #000; .x { color: #fff } }\n"
            "@media print { .row { .y { color: #fff } } }\n"
        )
        self.assertEqual(
            unaudited_rules(sheet), [("", ".card"), ("@media print", ".row")]
        )

    def test_a_walk_that_stops_short_leaves_its_rules_listed(self):
        """The guard and the layers come from one walk, so a reader that
        stopped descending into nested blocks would fail the guard rather
        than pass it with the rules unread (280-292 review)."""
        sheet = "@media print { .a { color: #000 } @media (pointer: coarse) { .b {} } }"
        stopped_short = mock.patch(
            "common.css_contrast._CONDITIONAL_AT_RULE", re.compile(r"@media print")
        )
        css_contrast.read_sheet.cache_clear()
        self.addCleanup(css_contrast.read_sheet.cache_clear)
        with stopped_short:
            self.assertEqual(
                unaudited_rules(sheet),
                [("@media print @media (pointer: coarse)", ".b")],
            )

    def test_what_the_audit_reads_or_holds_no_element_is_not_listed(self):
        sheet = (
            ".a { color: #000 }\n"
            "@media (max-width: 600px) { .b { color: #111 } }\n"
            "@supports (color: oklch(0 0 0)) { .c { color: #222 } }\n"
            "@media print { @supports (display: grid) { .d { color: #333 } } }\n"
            "@keyframes pulse { 0% { opacity: 1 } 50% { opacity: 0.5 } }\n"
            "@font-face { font-family: x; src: url(x.woff2) }\n"
            "@import url(other.css);\n"
        )
        self.assertEqual(unaudited_rules(sheet), [])


class TheDarkenedTextColoursClearTheirGroundsTest(SimpleTestCase):
    """What #730 decided, stated as ratios rather than as three hex literals.

    The flat audit reads a ground from the selectors themselves, so it cannot
    see that ``.turn-option-ai-pick`` stands inside a turn option that turns
    gold when it is pressed, or that an equipped item can sit on a dropped
    row's muted ground. Those grounds are named here, and each token is read
    from base.css rather than restated, so a later edit to the palette is
    measured instead of quietly drifting past this.
    """

    def ratio_of_token(self, token: str, ground: str) -> float:
        """Contrast between a base.css colour token and a ground it lands on.

        Args:
            token: Name of the text colour's token in base.css.
            ground: Name of the ground's token, or a literal colour.

        Returns:
            The WCAG ratio between the two, 1.0 to 21.0.
        """
        palette = custom_properties(stylesheet("base.css"))
        self.assertIn(token, palette, f"base.css no longer defines {token}")
        return contrast_ratio(palette[token].strip(), palette.get(ground, ground))

    def test_the_positive_green_reads_on_the_sheet_and_on_a_muted_row(self):
        for ground in ("--colour-surface", "--colour-surface-muted"):
            with self.subTest(ground=ground):
                self.assertGreaterEqual(
                    self.ratio_of_token("--colour-sheet-positive", ground), 4.5
                )

    def test_the_gold_used_as_text_reads_on_every_ground_it_stands_on(self):
        grounds = (
            "--colour-surface",
            "--colour-surface-gold-pressed",  # a pressed turn option
            "--colour-surface-warm",  # the battle panels
        )
        for ground in grounds:
            with self.subTest(ground=ground):
                self.assertGreaterEqual(
                    self.ratio_of_token("--colour-accent-gold-on-light", ground), 4.5
                )

    def test_the_gold_fill_is_left_where_it_is(self):
        """Darkening the fill was not the decision; a separate text token was.

        --colour-accent-gold-strong stays light because it is a fill, a
        border and a focus ring, and it is measured against the near-black
        ink that sits on it rather than against a white page.
        """
        palette = custom_properties(stylesheet("base.css"))

        self.assertEqual(palette["--colour-accent-gold-strong"].strip(), "#a8871f")
        self.assertGreaterEqual(
            self.ratio_of_token(
                "--colour-accent-gold-ink", "--colour-accent-gold-strong"
            ),
            4.5,
        )

    def test_the_negative_red_reads_on_the_tints_it_is_printed_on(self):
        grounds = (
            "--colour-surface",
            "--colour-surface-tint",  # the encumbrance bar's penalty
            "--colour-sheet-negative-surface-faint",  # the death card
            "--colour-sheet-negative-border",  # the remove button
        )
        for ground in grounds:
            with self.subTest(ground=ground):
                self.assertGreaterEqual(
                    self.ratio_of_token("--colour-sheet-negative", ground), 4.5
                )

    def test_the_faint_grey_reads_on_a_tinted_panel_as_well_as_on_the_page(self):
        for ground in (
            "--colour-surface",
            "--colour-surface-muted",
            "--colour-surface-tint",
        ):
            with self.subTest(ground=ground):
                self.assertGreaterEqual(
                    self.ratio_of_token("--colour-ink-faint", ground), 4.5
                )


class TheLogsOutcomeWordsReadOnEveryGroundTest(SimpleTestCase):
    """A roll's outcome is a green or red word in the battle log (#363).

    The flat audit measures ``.event-outcome`` against the page, since nothing
    in its selector says it stands in ``#battle-log``, whose panel is warm, or
    in a line the page is anchored to (``.battle-event:target``), whose
    translucent gold lies over that. Both are measured here, from the sheet's
    own rules, so another token on the word is measured too.
    """

    def declared(self, selector: str, property_name: str) -> str:
        """The custom property battle.css gives ``selector``'s property.

        Read from the rule that applies at every width; from one inside a
        conditional block only where no such rule declares it. Exactly one
        rule of whichever is read declares it.
        """
        declared = [
            (context, token)
            for context, found, body in rules_in_context(stylesheet("battle.css"))
            if found == selector
            for token in re.findall(rf"\b{property_name}: var\((--[\w-]+)\);", body)
        ]
        always = [token for context, token in declared if context == TOP_LEVEL]
        (token,) = always or [token for _context, token in declared]
        return token

    def test_won_and_lost_read_on_the_panel_and_on_an_anchored_line(self):
        palette = custom_properties(stylesheet("base.css"))
        panel = palette[self.declared("#battle-log", "background")].strip()
        highlight = palette[self.declared(".battle-event:target", "background")].strip()
        self.assertRegex(highlight, r"^#[0-9a-f]{8}$", "a translucent highlight")
        anchored = _blend(highlight[:7], panel, int(highlight[7:], 16) / 255)
        for outcome in ("won", "lost"):
            ink = palette[self.declared(f".event-outcome.is-{outcome}", "color")]
            for ground in (panel, anchored):
                with self.subTest(outcome=outcome, ground=ground):
                    self.assertGreaterEqual(contrast_ratio(ink.strip(), ground), 4.5)


class ThePaintedComponentsClearTheirOwnFillsTest(SimpleTestCase):
    """What #732 decided, stated as ratios rather than as two hex literals.

    Three of the six pairings #732 lists are one decision each about a
    *background* or about which token a piece of live text may borrow. Each is
    measured here from the tokens in base.css rather than from a restated
    value, so moving a token is measured instead of drifting past this.
    """

    def ratio_of_token(self, token: str, ground: str) -> float:
        """Contrast between a base.css colour token and a ground it lands on.

        Args:
            token: Name of the text colour's token in base.css.
            ground: Name of the ground's token, or a literal colour.

        Returns:
            The WCAG ratio between the two, 1.0 to 21.0.
        """
        palette = custom_properties(stylesheet("base.css"))
        self.assertIn(token, palette, f"base.css no longer defines {token}")
        return contrast_ratio(palette[token].strip(), palette.get(ground, ground))

    def test_the_teal_fill_carries_white_at_full_body_contrast(self):
        """The pager's current-page chip and the open help summary.

        Neither is large text -- the chip is 15.2px regular, the summary's '?'
        is 12px bold -- so both are held to 4.5:1 rather than to the 3:1 WCAG
        allows above 18.66px bold / 24px regular.
        """
        self.assertGreaterEqual(
            self.ratio_of_token("--colour-surface", "--colour-accent-teal"), 4.5
        )

    def test_the_placeholder_grey_reads_on_the_field_it_sits_in(self):
        self.assertGreaterEqual(
            self.ratio_of_token("--colour-ink-placeholder", "--colour-surface"), 4.5
        )

    def test_the_disabled_grey_is_left_where_it_is(self):
        """Darkening it was not the decision; taking live text off it was.

        WCAG 1.4.3 exempts an inactive component, and greying one out is the
        signal that it cannot be used. --colour-ink-disabled therefore stays
        light and is spent only on inactive controls; the chat input's
        placeholder, which is live text in an enabled field, moved off it.
        """
        palette = custom_properties(stylesheet("base.css"))
        self.assertEqual(palette["--colour-ink-disabled"].strip(), "#999")

        # One rule, whatever its list names: counted once per block.
        placeholder_rules = [
            body
            for _context, selectors, body in rule_blocks(stylesheet("chat.css"))
            if "::placeholder" in selectors
        ]
        self.assertEqual(len(placeholder_rules), 1)
        self.assertIn("--colour-ink-placeholder", placeholder_rules[0])

    def test_a_pool_bars_fill_is_exempt_because_it_holds_no_text(self):
        """The other three of the six: a 7px gauge, not a label (#732).

        Nothing is printed inside a .pool-bar, so measuring the page's ink
        against its fill asks a question the component never poses. The
        numbers live in the .pool-label above the bar, on the card's ground,
        where audit_text_on_ground measures them. battle.test.js holds the
        markup to that shape, so the exemption cannot quietly stop being true.
        """
        for fill in (
            ".pool-bar.body span",
            ".pool-bar.st span",
            ".pool-bar.fatigue span",
        ):
            with self.subTest(fill=fill):
                self.assertIn(fill, DECORATIVE_COMPONENTS)
                self.assertTrue(DECORATIVE_COMPONENTS[fill].strip())

    def test_the_pool_colours_are_left_where_they_are(self):
        """They say how hurt a figure is; battle.js reads them by name."""
        palette = custom_properties(stylesheet("base.css"))

        self.assertEqual(palette["--colour-pool-death"].strip(), "#b03030")
        self.assertEqual(palette["--colour-pool-fatigue"].strip(), "#2e8b57")


class AStateRuleDoesNotHideTheRestingPairingTest(SimpleTestCase):
    """A :hover ground used to file the component as painted, so rest was skipped (#736).

    :func:`_base_form` strips state pseudo-classes so a hover background is
    measured against the component's own ink rather than the page's, which is
    right and which :meth:`ColourReadingTest.
    test_a_states_background_is_measured_against_its_components_ink` states.
    But it also filed the hover rule's *background* under the plain selector,
    and :func:`audit_text_on_ground` skips any selector that paints a ground.
    A component whose only painted ground was a hover ground therefore had its
    resting pairing measured by nobody.

    ``.session-delete-btn`` is the live instance: ``background: transparent``
    at rest, so the hover rule's ``#f0f0f0`` was the only ground on file and
    its 4.77:1 the only pairing reported, while the resting ``#999`` sat on
    the chat sidebar at 2.71:1 -- on the control a reader presses to delete a
    session. Every sheet audited, no failure.

    State rules are read as a layer of their own now: a component can carry a
    resting pairing and a hover pairing and both are reported, under
    ``.session-delete-btn`` and ``.session-delete-btn:hover``.
    """

    #: The chat sidebar's own ground, which the flat audit cannot see: the
    #: button is a child of .session-item, and the background is painted by
    #: .sidebar further up. The audit measures it against the page ground
    #: instead, so the sidebar is named here the way
    #: TheDarkenedTextColoursClearTheirGroundsTest names its grounds.
    SIDEBAR_GROUND = "--colour-surface-subtle"

    def every_sheet(self) -> str:
        """base.css and every component sheet, concatenated as the page loads them."""
        theme_sheets = {
            Path(theme.stylesheet).name for theme in THEMES.values() if theme.stylesheet
        }
        return "\n".join(
            stylesheet(name)
            for name in stylesheet_names()
            if name not in theme_sheets or name == "base.css"
        )

    def test_the_session_delete_button_is_measured_at_rest(self):
        """The pairing that went unreported: the resting colour on its ground."""
        measured = {
            pairing.selector for pairing in audit_text_on_ground(self.every_sheet())
        }

        self.assertIn(".session-delete-btn", measured)

    def test_the_session_delete_buttons_hover_is_still_measured_too(self):
        """The layer does not cost us the pairing that was being reported."""
        measured = {pairing.selector for pairing in audit_theme(self.every_sheet())}

        self.assertIn(".session-delete-btn:hover", measured)

    def test_the_session_delete_button_reads_on_the_sidebar_it_sits_in(self):
        """And the colour itself: live text may not borrow the disabled grey."""
        palette = custom_properties(stylesheet("base.css"))
        resting = rule_bodies(stylesheet("chat.css"), ".session-delete-btn")
        if not resting:
            self.fail("chat.css no longer has a resting rule for .session-delete-btn")
        token = re.search(r"color:\s*var\(\s*(--[\w-]+)", resting[0])
        if token is None:
            self.fail("the delete button's resting colour is not a base.css token")
        self.assertNotEqual(
            token.group(1),
            "--colour-ink-disabled",
            "the delete button is live text, not an inactive control (#736)",
        )

        self.assertGreaterEqual(
            contrast_ratio(
                palette[token.group(1)].strip(), palette[self.SIDEBAR_GROUND].strip()
            ),
            4.5,
        )

    def test_the_restore_button_carries_white_at_rest_and_not_only_on_hover(self):
        """The second live instance, found by the same change (#736).

        ``.restore-btn`` fills with --colour-restore and prints
        --colour-surface on it. That was #28a745 under white, 3.13:1 -- and
        the hover rule's darker fill was the only ground on file, so 4.52:1
        was the only pairing reported. Both fills are measured now, and the
        hover stays a step darker than the resting one so pressing the button
        still reads as a change.
        """
        palette = custom_properties(stylesheet("base.css"))
        white = palette["--colour-surface"].strip()
        resting = palette["--colour-restore"].strip()
        hover = palette["--colour-restore-strong"].strip()

        self.assertGreaterEqual(contrast_ratio(white, resting), 4.5)
        self.assertGreaterEqual(contrast_ratio(white, hover), 4.5)
        self.assertGreater(
            contrast_ratio(white, hover),
            contrast_ratio(white, resting),
            "the hover fill is meant to be the darker of the two",
        )

    def test_the_battle_tabs_live_dot_is_exempt_because_it_holds_no_text(self):
        """A pseudo-element is a box of its own, and this one is empty.

        Its fill used to be filed under ``.gm-panel-tab-button.is-live``, so
        exempting the dot would have exempted the tab's own label as well.
        Keeping ``::after`` in the key is what lets the entry name the dot.
        """
        dot = ".gm-panel-tab-button.is-live::after"

        self.assertIn(dot, DECORATIVE_COMPONENTS)
        self.assertTrue(DECORATIVE_COMPONENTS[dot].strip())
        self.assertNotIn(".gm-panel-tab-button.is-live", DECORATIVE_COMPONENTS)

    def test_a_component_whose_only_ground_is_a_hover_ground_is_caught(self):
        """The shape, stated as a fixture so the guard can be watched failing."""
        base = (
            "body { background: #ffffff; color: #333333; }"
            ".quiet-btn { background: transparent; color: #999999; }"
            ".quiet-btn:hover { background: #f0f0f0; color: #c0392b; }"
        )

        unreadable = failures(base, "", "default")

        # #999999 on the page's white is 2.85:1, and it renders at rest.
        self.assertEqual([pairing.selector for pairing in unreadable], [".quiet-btn"])

    def test_the_same_component_passes_once_its_resting_colour_does(self):
        """So the failure above is the colour's doing, not the fixture's."""
        base = (
            "body { background: #ffffff; color: #333333; }"
            ".quiet-btn { background: transparent; color: #666666; }"
            ".quiet-btn:hover { background: #f0f0f0; color: #c0392b; }"
        )

        self.assertEqual(failures(base, "", "default"), [])

    def test_a_state_that_paints_a_ground_is_reported_under_its_own_name(self):
        """So a failure says which state to look at rather than only which box."""
        base = (
            "body { background: #ffffff; color: #333333; }"
            ".tab { background: #ffffff; color: #333333; }"
            ".tab:hover { background: #eeeeee; color: #dddddd; }"
        )

        unreadable = failures(base, "", "default")

        self.assertEqual([pairing.selector for pairing in unreadable], [".tab:hover"])

    def test_a_focus_visible_rule_is_not_read_as_a_selector_called_visible(self):
        """The pseudo list matched `focus` first and left `-visible` behind.

        `.choice-btn:focus-visible` reduced to `.choice-btn-visible`, a
        component no sheet names, so its ground found no ink but the page's
        and the real pairing -- the button's own ink on its hover fill -- was
        never measured. Nothing failed, because the page's ink happened to
        clear the fill.
        """
        base = (
            "body { background: #ffffff; color: #333333; }"
            ".tab { background: #ffffff; color: #ffffff; }"
            ".tab:focus-visible { background: #fafafa; }"
        )

        unreadable = failures(base, "", "default")

        self.assertEqual(
            [pairing.selector for pairing in unreadable], [".tab", ".tab:focus-visible"]
        )


class TheGuardCatchesTheBugItWasWrittenForTest(SimpleTestCase):
    """A guard nobody has watched fail is not yet known to work."""

    BASE = """
        body { background: #ffffff; color: #333333; }
        .card { background: #f5f5f5; }
        .plain { color: #555555; }
    """

    def test_a_theme_that_moves_the_ground_and_leaves_a_panel_behind_is_caught(self):
        # Exactly #306's shape: the ink goes light, .card keeps its light
        # background, and the two meet on the page.
        theme = '[data-theme="x"] body { background: #222222; color: #eeeeee; }'

        unreadable = failures(self.BASE, theme, "x")

        self.assertIn(".card", [pairing.selector for pairing in unreadable])

    def test_the_same_theme_passes_once_the_panel_comes_with_it(self):
        # .plain is repainted too. It paints no ground of its own, so before
        # audit_text_on_ground (issue #709) nothing measured it and this theme
        # passed while leaving #555555 text on a #222222 page -- 1.50:1. The
        # fixture now states the whole job a theme has to do.
        theme = (
            '[data-theme="x"] body { background: #222222; color: #eeeeee; }'
            '[data-theme="x"] .card { background: #333333; }'
            '[data-theme="x"] .plain { color: #cccccc; }'
        )

        self.assertEqual(failures(self.BASE, theme, "x"), [])

    def test_a_theme_that_moves_the_ground_and_leaves_ground_text_behind_is_caught(
        self,
    ):
        """#709: the chrome sets a colour and no background, so nothing saw it."""
        theme = (
            '[data-theme="x"] body { background: #222222; color: #eeeeee; }'
            '[data-theme="x"] .card { background: #333333; }'
        )

        unreadable = failures(self.BASE, theme, "x")

        self.assertIn(".plain", [pairing.selector for pairing in unreadable])

    def test_the_default_theme_of_that_fixture_is_clean(self):
        """So the failure above is the theme's doing, not the fixture's."""
        self.assertEqual(failures(self.BASE, "", "default"), [])


class AScrollbarHoldsNoTextTest(SimpleTestCase):
    """The scrollbar's parts are measured as graphics, not as text (issue #63).

    The audit pairs the page's ink with any ground a rule paints, which is
    right for a panel and meaningless for a scrollbar thumb: nothing is
    printed on one. A thumb colour was chosen to satisfy that invented pairing
    (#a0a0a0, because #999 read 4.43:1 under the body's #333) when the
    ratio that applies is the thumb against its track, a graphic under WCAG
    1.4.11, which needs 3:1.
    """

    BASE = "body { background: #ffffff; color: #333333; }"
    SCROLLBAR_PARTS = (
        "::-webkit-scrollbar",
        "::-webkit-scrollbar-track",
        "::-webkit-scrollbar-thumb",
        "::-webkit-scrollbar-corner",
    )

    def test_no_part_of_the_scrollbar_is_paired_with_the_pages_ink(self):
        for part in self.SCROLLBAR_PARTS:
            with self.subTest(part=part):
                css = self.BASE + f".scroller{part} {{ background: #999999; }}"

                self.assertEqual(failures(css, "", "tarmar"), [])

    def test_the_same_ground_on_a_box_that_can_hold_text_is_still_caught(self):
        """So the exemption is the scrollbar's, not every #999999 ground."""
        css = self.BASE + ".scroller { background: #999999; }"

        self.assertIn(".scroller", [p.selector for p in failures(css, "", "tarmar")])

    def test_the_thumb_stands_out_from_its_track(self):
        """WCAG 1.4.11: the graphic that tells a reader where they are."""
        palette = custom_properties(stylesheet("base.css"))

        ratio = contrast_ratio(
            palette["--colour-scroll-cue-thumb"].split("/*")[0].strip(),
            palette["--colour-hairline"].split("/*")[0].strip(),
        )

        self.assertGreaterEqual(ratio, 3.0)


class ColourReadingTest(SimpleTestCase):
    """What the audit will and will not draw a conclusion from."""

    def test_a_colour_keyword_is_understood(self):
        base = "body { background: #ffffff; color: #333333; }"
        theme = '[data-theme="x"] .chip { background: #c82333; color: white; }'

        # white on #c82333 is 5.9:1 -- readable, so no failure is reported.
        self.assertEqual(failures(base, theme, "x"), [])

    def test_a_custom_property_is_resolved_before_measuring(self):
        base = "body { background: #ffffff; color: #333333; }"
        theme = (
            '[data-theme="x"] { --ink: #f0f0f0; }'
            '[data-theme="x"] .chip { background: #fafafa; color: var(--ink); }'
        )

        self.assertIn(
            ".chip", [pairing.selector for pairing in failures(base, theme, "x")]
        )

    def test_a_translucent_colour_is_skipped_rather_than_guessed_at(self):
        """An alpha channel makes the rendered colour depend on what is behind."""
        base = "body { background: #ffffff; color: #333333; }"
        theme = '[data-theme="x"] .chip { background: #ffffff11; }'

        self.assertEqual(failures(base, theme, "x"), [])

    def test_a_states_background_is_measured_against_its_components_ink(self):
        """A :hover background carries the component's text colour, not the page's."""
        base = (
            "body { background: #ffffff; color: #333333; }"
            ".button { background: #333333; color: white; }"
            ".button.danger:hover { background: #a00000; }"
        )

        # white on #a00000 is 7.0:1. Pairing it with the page's #333 ink
        # instead would invent a failure at 1.6:1.
        self.assertEqual(failures(base, "", "default"), [])

    def test_an_inactive_control_is_exempt(self):
        """WCAG 1.4.3 exempts inactive components; greying out is the signal."""
        base = (
            "body { background: #ffffff; color: #333333; }"
            "input:disabled { background: #f5f5f5; color: #999999; }"
        )

        self.assertEqual(failures(base, "", "default"), [])

    def test_a_decorative_box_is_exempt(self):
        """The hamburger bars hold no text, so a ratio for them means nothing."""
        base = (
            "body { background: #ffffff; color: #333333; }"
            ".menu-toggle span { width: 24px; height: 2px; background: #333333; }"
        )

        self.assertEqual(failures(base, "", "default"), [])


class ColoursComeFromBaseTokensTest(SimpleTestCase):
    """Only base.css may write a hex colour; every other sheet names a token (#338)."""

    def test_no_sheet_but_base_paints_with_a_hex_literal(self):
        theme_sheets = {
            Path(theme.stylesheet).name for theme in THEMES.values() if theme.stylesheet
        }
        names = stylesheet_names()
        self.assertGreater(len(names), 10)
        for name in names:
            if name == "base.css":
                continue
            with self.subTest(sheet=name):
                literals = colour_literals(
                    stylesheet(name),
                    allow_custom_properties=name in theme_sheets,
                )
                self.assertEqual(
                    literals,
                    [],
                    f"{name} paints with literals; add a token to base.css",
                )

    def test_every_sheets_comments_close_where_they_mean_to(self):
        """A '*/' inside a comment ends it early and eats the next declaration.

        Both this guard and the browser strip comments the same shortest-match
        way, so an unbalanced comment would hide a token from the browser while
        the audit still saw it.
        """
        for name in stylesheet_names():
            with self.subTest(sheet=name):
                outside = without_comments(stylesheet(name))
                self.assertNotIn("*/", outside)
                self.assertNotIn("/*", outside)

    def test_a_literal_in_a_declaration_is_caught(self):
        self.assertEqual(
            colour_literals(".x { color: #666; }", allow_custom_properties=False),
            ["#666"],
        )

    def test_a_token_reference_is_not_a_literal(self):
        css = ".x { color: var(--colour-ink-muted); }"
        self.assertEqual(colour_literals(css, allow_custom_properties=False), [])

    def test_an_issue_number_in_a_comment_is_not_a_colour(self):
        css = "/* issue #312 */ .x { color: var(--colour-ink); } /* #abc */"
        self.assertEqual(colour_literals(css, allow_custom_properties=False), [])

    def test_a_theme_may_define_its_own_token_but_not_paint_directly(self):
        css = '[data-theme="x"] { --accent: #443a86; } .y { color: #666; }'
        self.assertEqual(colour_literals(css, allow_custom_properties=True), ["#666"])
        self.assertEqual(
            colour_literals(css, allow_custom_properties=False), ["#443a86", "#666"]
        )

    def test_a_private_token_set_in_a_component_sheet_is_caught(self):
        css = ".page { --ink: #2b2b2b; }"
        self.assertEqual(
            colour_literals(css, allow_custom_properties=False), ["#2b2b2b"]
        )


class EveryTokenASheetUsesIsDefinedTest(SimpleTestCase):
    """A var() naming a token nobody defined renders as nothing (#461)."""

    def test_no_sheet_uses_an_undefined_token_without_a_fallback(self):
        sheets = {name: stylesheet(name) for name in stylesheet_names()}
        self.assertGreater(len(sheets), 10)

        self.assertEqual(undefined_custom_properties(sheets), [])

    def test_an_undefined_token_is_caught(self):
        sheets = {
            "base.css": ":root { --colour-ink: #333; }",
            "battle.css": ".note { background: var(--battle-panel); }",
        }

        self.assertEqual(
            undefined_custom_properties(sheets), ["battle.css: --battle-panel"]
        )

    def test_a_token_defined_in_another_sheet_or_given_a_fallback_is_allowed(self):
        sheets = {
            "base.css": ":root { --colour-ink: #333; }",
            "chat.css": (
                ".a { color: var(--colour-ink); }"
                ".b { color: var(--colour-accent, var(--colour-ink)); }"
                "/* var(--only-in-a-comment) */"
            ),
        }

        self.assertEqual(undefined_custom_properties(sheets), [])


class DeletedBattleNoteIsReadableTest(SimpleTestCase):
    """The soft-deleted battle note has a ground, and its text reads on it (#461)."""

    def test_the_note_has_the_warm_ground_under_every_theme(self):
        base_and_battle = stylesheet("base.css") + "\n" + stylesheet("battle.css")
        for theme in THEMES.values():
            with self.subTest(theme=theme.key):
                theme_sheet = (
                    stylesheet(Path(theme.stylesheet).name) if theme.stylesheet else ""
                )
                pairings = {
                    pairing.selector: pairing
                    for pairing in audit_theme(base_and_battle, theme_sheet, theme.key)
                }

                self.assertIn(".battle-deleted-note", pairings)
                note = pairings[".battle-deleted-note"]
                self.assertEqual(note.background.lower(), "#faf9f6")
                self.assertTrue(note.passes, str(note))


class ThemePrefixTest(SimpleTestCase):
    """A theme's rules must key to the components base.css paints."""

    def test_a_themes_override_replaces_the_base_rule_it_targets(self):
        base = "body { background: #ffffff; color: #333333; } .card { background: #f5f5f5; }"
        theme = (
            '[data-theme="x"] body { background: #222222; color: #eeeeee; }'
            '[data-theme="x"] .card { background: #f5f5f5; }'
        )

        # The theme restates the light panel under its dark ink: still broken,
        # and reported once rather than twice.
        unreadable = failures(base, theme, "x")

        self.assertEqual([pairing.selector for pairing in unreadable], [".card"])


class ConditionalBlocksAreAuditedTest(SimpleTestCase):
    """@media and @supports blocks, which used to be half-read (issue #681).

    The flat rule regex took ``@media (...)`` as a selector and swallowed the
    block's first rule as its declarations -- dropping that rule -- while
    every later rule in the block was audited as if it were unconditional. A
    dark-mode block that moves ``body``'s ink is the #306 shape this module
    exists to catch, so it was a hole in the guard rather than a detail.
    """

    BASE = """
        body { background: #ffffff; color: #111111; }
        .card { background: #ffffff; }
        @media (prefers-color-scheme: dark) {
            body { background: #101010; color: #f5f5f5; }
            .panel { background: #151515; }
        }
        .after-the-block { background: #ffffff; }
    """

    def test_a_dark_mode_block_that_leaves_a_panel_light_is_caught(self):
        """The failure the module exists for, inside a conditional block."""
        sheet = """
            body { background: #ffffff; color: #111111; }
            .card { background: #ffffff; }
            @media (prefers-color-scheme: dark) {
                body { background: #101010; color: #f5f5f5; }
            }
        """

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([pairing.selector for pairing in unreadable], [".card"])
        self.assertIn("prefers-color-scheme: dark", unreadable[0].theme)

    def test_a_block_nested_in_another_is_audited_under_both_conditions(self):
        """battle.css's touch-screen block inside its pinned-layout block was
        read by no audit (280-292 review). It applies while both hold, so it
        stands on the outer block's grounds."""
        sheet = """
            body { background: #ffffff; color: #111111; }
            @media (prefers-color-scheme: dark) {
                body { background: #101010; color: #f5f5f5; }
                .panel { background: #151515; }
                @media (pointer: coarse) {
                    .panel .hint { color: #202020; }
                }
            }
        """

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual(
            [(pairing.selector, pairing.background) for pairing in unreadable],
            [(".panel .hint", "#151515")],
        )
        self.assertIn(
            "prefers-color-scheme: dark) @media (pointer: coarse", unreadable[0].theme
        )

    def test_a_nested_block_is_unwrapped_where_it_stands(self):
        """The outer block's rules after the nested one still come after it:
        built as the outer block followed by the nested one, the white
        ``.panel`` the outer block overrides stood under the hint and raised
        a false alarm (280-292 review)."""
        sheet = """
            body { background: #ffffff; color: #111111; }
            @media (prefers-color-scheme: dark) {
                .panel { background: #151515; color: #eeeeee; }
                @media (pointer: coarse) {
                    .panel { background: #ffffff; color: #111111; }
                }
                .panel { background: #151515; color: #eeeeee; }
                .panel .hint { color: #eeeeee; }
            }
        """

        self.assertEqual(failures(sheet, "", "tarmar"), [])

    def test_the_first_rule_in_a_block_is_not_swallowed(self):
        """It was taken as the @media selector's declarations and dropped."""
        layers = audit_conditionals(self.BASE, "", "tarmar")

        painted = {pairing.selector for pairing in layers}
        self.assertIn("body", painted)
        self.assertIn(".panel", painted)

    def test_a_blocks_rules_are_not_audited_as_unconditional(self):
        """`.panel` exists only in the dark block; the light sheet has none."""
        unconditional = {
            pairing.selector for pairing in audit_theme(self.BASE, "", "tarmar")
        }

        self.assertNotIn(".panel", unconditional)
        self.assertIn(".after-the-block", unconditional)

    def test_the_layer_is_named_after_the_condition_it_holds_under(self):
        """A failure has to say which block to open."""
        names = {pairing.theme for pairing in audit_conditionals(self.BASE, "", "x")}

        self.assertEqual(names, {"x @media (prefers-color-scheme: dark)"})

    def test_a_token_redefined_in_a_block_does_not_leak_out_of_it(self):
        """_variables scanned the whole sheet flat, later winning."""
        sheet = """
            :root { --ink: #111111; }
            body { background: #ffffff; color: var(--ink); }
            @media (prefers-color-scheme: dark) {
                :root { --ink: #f5f5f5; }
                body { background: #101010; }
            }
        """

        unconditional = {
            pairing.selector: pairing for pairing in audit_theme(sheet, "", "tarmar")
        }

        # Light mode still reads its own ink, not the dark block's.
        self.assertEqual(unconditional["body"].foreground.lower(), "#111111")

    def test_the_live_sheets_really_do_have_layers_to_audit(self):
        """Guards the tests above: no blocks would make them vacuous.

        base.css's own three blocks move layout, and set one text colour: the
        stacked table's cell labels. Text that paints no ground is read in a
        block since #49, so that label is reported from it (and passes). Both
        facts are stated: the blocks exist, and across every sheet the site
        loads components are painted inside a block and reported from it.
        """
        base = stylesheet("base.css")
        self.assertGreater(len(conditional_layers(base)), 0)
        reported = audit_conditionals(base, "", "tarmar")
        self.assertEqual(
            [pairing.selector for pairing in reported],
            ["table.table-stack td[data-label]::before"],
        )
        self.assertTrue(all(pairing.passes for pairing in reported))

        theme_sheets = {
            Path(theme.stylesheet).name for theme in THEMES.values() if theme.stylesheet
        }
        every_sheet = "\n".join(
            stylesheet(name) for name in stylesheet_names() if name not in theme_sheets
        )
        self.assertGreater(len(audit_conditionals(every_sheet, "", "tarmar")), 0)

    def test_a_block_that_moves_only_layout_reports_nothing(self):
        """#732: an unconditional pairing used to come back from every block.

        Six failing pairings read as 138 across the component sheets' 23
        blocks, which is what made running the whole audit look unapproachable.
        A block that repaints nothing has changed nothing to report.
        """
        sheet = """
            body { background: #ffffff; color: #111111; }
            .card { background: #f5f5f5; }
            @media (max-width: 600px) {
                .card { padding: 0.5rem; display: block; }
            }
        """

        self.assertEqual(audit_conditionals(sheet, "", "tarmar"), [])

    def test_a_failure_outside_every_block_is_reported_once(self):
        """Once by audit_theme, and not again by each block it is visible in."""
        sheet = """
            body { background: #ffffff; color: #111111; }
            .card { background: #f5f5f5; color: #eeeeee; }
            @media (max-width: 600px) { .card { padding: 0.5rem; } }
            @media (max-width: 900px) { .card { margin: 0; } }
            @media print { .card { border: 0; } }
        """

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([pairing.selector for pairing in unreadable], [".card"])
        self.assertEqual(unreadable[0].theme, "tarmar")

    def test_a_block_that_repaints_a_component_is_still_reported(self):
        """Filtering out what a block leaves alone must not filter out its own work."""
        sheet = """
            body { background: #ffffff; color: #111111; }
            .card { background: #f5f5f5; }
            @media (max-width: 600px) {
                .card { background: #2a2a2a; }
            }
        """

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([pairing.selector for pairing in unreadable], [".card"])
        self.assertIn("max-width: 600px", unreadable[0].theme)


class AFadedElementIsMeasuredAsBlendedTest(SimpleTestCase):
    """``opacity`` fades text towards its ground, so the audit must see it (#49).

    ``.combatant-card.is-down { opacity: 0.55 }`` took a card's text from
    about 5.4:1 to about 2.3:1 and the audit, which read colours only, stayed
    green. Each test here states the page it audits, so the fade is the only
    thing that can make it fail.
    """

    PAGE = "body { background: #ffffff; color: #333333; }\n"

    def _blended(self, foreground: str, backdrop: str, opacity: float) -> float:
        """The issue's formula, worked per channel in the test, not imported."""
        channels = []
        for start in (1, 3, 5):
            over = int(foreground[start : start + 2], 16)
            under = int(backdrop[start : start + 2], 16)
            channels.append(int(under + (over - under) * opacity + 0.5))
        return contrast_ratio(
            "#" + "".join(f"{value:02x}" for value in channels), backdrop
        )

    def test_a_faded_rule_that_drops_text_below_aa_fails(self):
        sheet = self.PAGE + ".note { opacity: 0.4; }"

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([pairing.selector for pairing in unreadable], [".note"])
        self.assertAlmostEqual(
            unreadable[0].ratio, self._blended("#333333", "#ffffff", 0.4), places=2
        )
        self.assertLess(unreadable[0].ratio, 4.5)
        self.assertIn("opacity 0.4", str(unreadable[0]))

    def test_the_same_rule_at_opacity_one_is_unchanged(self):
        sheet = self.PAGE + ".note { opacity: 1; }"

        self.assertEqual(failures(sheet, "", "tarmar"), [])
        self.assertEqual(audit_faded(sheet), [])

    def test_a_rule_with_no_opacity_is_measured_exactly_as_before(self):
        sheet = self.PAGE + ".note { color: #777777; }"

        (pairing,) = [
            found for found in audit_text_on_ground(sheet) if found.selector == ".note"
        ]

        self.assertEqual(pairing.opacity, 1.0)
        self.assertAlmostEqual(pairing.ratio, contrast_ratio("#777777", "#ffffff"))

    def test_a_mild_fade_that_still_clears_aa_passes(self):
        sheet = self.PAGE + ".note { opacity: 0.8; }"

        self.assertEqual(failures(sheet, "", "tarmar"), [])
        self.assertEqual(
            [pairing.selector for pairing in audit_faded(sheet)], [".note"]
        )

    def test_a_percentage_opacity_is_read(self):
        sheet = self.PAGE + ".note { opacity: 40%; }"

        self.assertEqual([p.selector for p in failures(sheet, "", "tarmar")], [".note"])

    def test_a_painted_component_fades_its_ground_with_its_text(self):
        """White on black at half opacity is white on #808080, not on black."""
        sheet = (
            self.PAGE + ".panel { background: #000000; color: #ffffff; opacity: 0.5; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([pairing.selector for pairing in unreadable], [".panel"])
        self.assertAlmostEqual(
            unreadable[0].ratio, contrast_ratio("#ffffff", "#808080"), places=2
        )

    def test_the_card_that_motivated_the_issue_fails(self):
        """A modifier that only fades is the component it modifies, faded."""
        sheet = (
            self.PAGE
            + ".card { background: #ffffff; color: #333333; }\n"
            + ".card.is-down { opacity: 0.2; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".card.is-down"])

    def test_opacities_compose_down_through_nested_elements(self):
        """0.8 alone clears AA; 0.8 inside 0.8 (0.64) does not."""
        alone = self.PAGE + ".inner { opacity: 0.8; }"
        nested = self.PAGE + ".outer { opacity: 0.8; }\n.outer .inner { opacity: 0.8; }"

        self.assertEqual(failures(alone, "", "tarmar"), [])
        unreadable = failures(nested, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".outer .inner"])
        self.assertAlmostEqual(unreadable[0].opacity, 0.64)

    def test_text_inside_a_faded_modifier_is_faded_with_it(self):
        """The rename note on the downed card, not the card, was the 2.25:1."""
        sheet = (
            self.PAGE
            + ".row { background: #ffffff; }\n"
            + ".row .weight { color: #666666; }\n"
            + ".row.dropped { opacity: 0.5; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertIn(".row.dropped .weight", [p.selector for p in unreadable])

    def test_a_disabled_control_may_be_faded(self):
        """WCAG 1.4.3 exempts inactive components, as the rest of the audit does."""
        sheet = self.PAGE + "button:disabled { opacity: 0.3; }"

        self.assertEqual(failures(sheet, "", "tarmar"), [])

    def test_a_fade_inside_a_media_block_is_reported_under_that_block(self):
        sheet = self.PAGE + "@media (max-width: 600px) { .note { opacity: 0.4; } }"

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".note"])
        self.assertIn("max-width: 600px", unreadable[0].theme)

    def test_the_live_sheets_have_faded_rules_to_measure(self):
        """Guards the guard: no faded pairings at all would be a silent pass."""
        every_sheet = "\n".join(stylesheet(name) for name in stylesheet_names())

        faded = {pairing.selector for pairing in audit_faded(every_sheet)}

        self.assertIn(".beast-meta", faded)

    def test_a_faded_element_inside_a_faded_painted_ancestor_is_faded_once_each(self):
        """The inner group lands on the outer ground unfaded; the outer fades it.

        White page, ``.outer`` black at 0.7, ``.inner`` white text at 0.6. A
        browser paints the text as 255 * 0.6 = 153 over black, then fades that
        against the white page: 255 + (153 - 255) * 0.7 = 183.6 -> #b8b8b8. The
        black ground fades once: 255 + (0 - 255) * 0.7 = 76.5 -> #4d4d4d. The
        ratio is 4.2-ish, below AA; fading the ground twice reported 5.40:1.
        """
        sheet = (
            self.PAGE
            + ".outer { background: #000000; opacity: 0.7; }\n"
            + ".outer .inner { color: #ffffff; opacity: 0.6; }"
        )

        (inner,) = [p for p in failures(sheet, "", "tarmar") if "inner" in p.selector]

        self.assertAlmostEqual(
            inner.ratio, contrast_ratio("#b8b8b8", "#4d4d4d"), places=2
        )
        self.assertLess(inner.ratio, 4.5)
        self.assertEqual(inner.background, "#000000")
        self.assertAlmostEqual(inner.opacity, 0.42)

    def test_text_that_paints_nothing_is_faded_with_the_ground_it_stands_on(self):
        """A bare ``.inner`` on a faded ``.outer`` sees ``.outer``'s ground once."""
        sheet = (
            self.PAGE
            + ".outer { background: #000000; color: #ffffff; opacity: 0.7; }\n"
            + ".outer .inner { color: #ffffff; }"
        )

        (inner,) = [p for p in audit_text_on_ground(sheet) if "inner" in p.selector]

        self.assertAlmostEqual(
            inner.ratio, contrast_ratio("#ffffff", "#4d4d4d"), places=2
        )

    def test_a_media_block_that_only_fades_a_text_colour_rule_is_audited(self):
        sheet = (
            self.PAGE
            + ".note { color: #555555; }\n"
            + "@media (max-width: 600px) { .note { opacity: 0.4; } }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".note"])
        self.assertIn("max-width: 600px", unreadable[0].theme)
        self.assertLess(unreadable[0].ratio, 2.5)

    def test_a_media_block_that_only_recolours_a_text_colour_rule_is_audited(self):
        sheet = (
            self.PAGE
            + ".chip { color: #555555; }\n"
            + "@media (max-width: 600px) { .chip { color: #bbbbbb; } }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".chip"])
        self.assertIn("max-width: 600px", unreadable[0].theme)

    def test_a_state_rule_inside_a_faded_modifier_is_faded_with_it(self):
        sheet = (
            self.PAGE
            + ".row { background: #ffffff; }\n"
            + ".row .action:hover { color: #666666; }\n"
            + ".row.dropped { opacity: 0.5; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertIn(".row.dropped .action:hover", [p.selector for p in unreadable])

    def test_a_descendant_that_only_fades_is_measured_inside_a_faded_modifier(self):
        sheet = (
            self.PAGE
            + ".row { background: #ffffff; }\n"
            + ".row .hint { opacity: 0.9; }\n"
            + ".row.dropped { opacity: 0.5; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertIn(".row.dropped .hint", [p.selector for p in unreadable])

    def test_a_descendant_reports_the_ground_it_was_measured_on(self):
        sheet = (
            self.PAGE
            + ".row { background: #ffffff; }\n"
            + ".row .weight { color: #666666; }\n"
            + ".row.dropped { opacity: 0.5; background: #f5f5f5; }"
        )

        (weight,) = [
            p
            for p in audit_modified_descendants(sheet)
            if p.selector == ".row.dropped .weight"
        ]

        self.assertEqual(weight.background, "#f5f5f5")

    def test_important_does_not_hide_a_fade(self):
        sheet = self.PAGE + ".note { opacity: 0.4 !important; }"

        self.assertEqual([p.selector for p in failures(sheet, "", "tarmar")], [".note"])

    def test_fully_transparent_text_is_invisible_not_a_failure(self):
        sheet = self.PAGE + ".hidden { color: #333333; opacity: 0; }"

        self.assertEqual(failures(sheet, "", "tarmar"), [])


class TextInsideAModifierStandsOnTheModifiersGroundTest(SimpleTestCase):
    """A modifier that repaints the ground moves it out from under the text (#91).

    ``.equipment-row .item-equipped`` was measured on the row's white only.
    The dropped row repaints the row grey and the label lands on the grey,
    where nothing measured it: the fade walk #49 added re-measured the
    descendants of modifiers that fade, and this one does not. Each sheet
    here is built so the descendant passes on the component's ground and
    fails on the modifier's, so only the modifier's ground can fail it.
    """

    PAGE = "body { background: #ffffff; color: #111111; }\n"
    ROW = ".row { background: #ffffff; }\n.row .weight { color: #555555; }\n"

    def test_the_descendant_passes_on_the_components_own_ground(self):
        """The control for the tests below: without a modifier, nothing fails."""
        self.assertGreater(contrast_ratio("#555555", "#ffffff"), 4.5)
        self.assertEqual(failures(self.PAGE + self.ROW, "", "tarmar"), [])

    def test_a_modifier_painting_a_dark_ground_fails_the_text_it_holds(self):
        sheet = (
            self.PAGE
            + self.ROW
            + ".row.dropped { background: #333333; color: #ffffff; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".row.dropped .weight"])
        self.assertEqual(unreadable[0].background, "#333333")
        self.assertAlmostEqual(
            unreadable[0].ratio, contrast_ratio("#555555", "#333333"), places=6
        )
        self.assertEqual(unreadable[0].opacity, 1.0)

    def test_a_hover_ground_is_a_modifier_of_its_component_too(self):
        sheet = (
            self.PAGE + self.ROW + ".row:hover { background: #333333; color: #ffffff; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".row:hover .weight"])
        self.assertEqual(unreadable[0].background, "#333333")

    def test_a_modifier_of_a_modifier_reaches_the_components_descendants(self):
        """``.row.in-pack.dropped`` holds ``.row .weight``, the live shape."""
        sheet = (
            self.PAGE
            + self.ROW
            + ".row.in-pack.dropped { background: #333333; color: #ffffff; }"
        )

        self.assertEqual(
            [p.selector for p in failures(sheet, "", "tarmar")],
            [".row.in-pack.dropped .weight"],
        )

    def test_a_descendant_that_paints_its_own_ground_keeps_it(self):
        sheet = (
            self.PAGE
            + ".row { background: #ffffff; }\n"
            + ".row .badge { background: #ffffff; color: #555555; }\n"
            + ".row.dropped { background: #333333; color: #ffffff; }"
        )

        (badge,) = [
            p
            for p in audit_modified_descendants(sheet)
            if p.selector == ".row.dropped .badge"
        ]

        self.assertTrue(badge.passes)
        self.assertEqual(badge.background, "#ffffff")

    def test_a_rule_the_sheets_write_under_the_modifier_is_measured_once(self):
        """Its own colour wins in a browser, so the component's is not measured."""
        sheet = (
            self.PAGE
            + self.ROW
            + ".row.dropped { background: #333333; color: #ffffff; }\n"
            + ".row.dropped .weight { color: #eeeeee; }"
        )

        self.assertEqual(failures(sheet, "", "tarmar"), [])
        self.assertEqual(
            [
                p.selector
                for p in audit_modified_descendants(sheet)
                if p.selector == ".row.dropped .weight"
            ],
            [],
        )

    def test_text_written_under_a_hovered_ancestor_stands_on_the_hover_ground(self):
        """``.row:hover .weight`` was measured on ``.row``'s resting white."""
        sheet = (
            self.PAGE
            + ".row { background: #ffffff; }\n"
            + ".row:hover { background: #333333; color: #ffffff; }\n"
            + ".row:hover .weight { color: #555555; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".row:hover .weight"])
        self.assertEqual(unreadable[0].background, "#333333")

    def test_text_under_a_modifier_that_paints_nothing_stands_on_the_component(self):
        """``.row.dropped`` is a ``.row``, so it stands on the row's ground.

        It was measured on the page's white, because only a selector the
        sheets name exactly was looked up as an ancestor.
        """
        sheet = (
            self.PAGE
            + ".row { background: #333333; color: #ffffff; }\n"
            + ".row.dropped .weight { color: #555555; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".row.dropped .weight"])
        self.assertEqual(unreadable[0].background, "#333333")

    # The page the two tests below stand on: a dark page, a white row, and a
    # dropped row that repaints the row dark grey and fades it a little.
    DROPPED_ON_DARK = (
        "body { background: #000000; color: #eeeeee; }\n"
        ".row { background: #ffffff; color: #111111; }\n"
        ".row .weight { color: #555555; }\n"
        ".row.dropped { background: #333333; color: #ffffff; opacity: 0.9; }\n"
    )

    def test_a_rule_under_the_modifier_that_only_fades_keeps_the_components_ink(
        self,
    ):
        """The rule's fade applies; its missing colour is not the page's ink."""
        sheet = self.DROPPED_ON_DARK + ".row.dropped .weight { opacity: 0.99; }"

        reported = [
            p for p in failures(sheet, "", "tarmar") if p.foreground == "#555555"
        ]

        self.assertEqual([p.selector for p in reported], [".row.dropped .weight"])
        self.assertEqual(reported[0].background, "#333333")
        self.assertAlmostEqual(reported[0].opacity, 0.891)
        self.assertLess(reported[0].ratio, 2.0)

    def test_a_rule_under_the_modifier_that_only_paints_keeps_the_components_ink(
        self,
    ):
        """The rule's ground applies; the component's #555 stands on it."""
        sheet = self.DROPPED_ON_DARK + ".row.dropped .weight { background: #444; }"

        reported = [
            p for p in failures(sheet, "", "tarmar") if p.foreground == "#555555"
        ]

        self.assertEqual([p.selector for p in reported], [".row.dropped .weight"])
        self.assertEqual(reported[0].background, "#444")
        self.assertAlmostEqual(reported[0].opacity, 0.9)

    def test_a_modifier_that_clears_its_ground_does_not_borrow_the_components(self):
        """A quiet button's icon stands on the page, not on the loud button's red."""
        sheet = (
            self.PAGE
            + ".btn { background: #dc3545; color: #ffffff; }\n"
            + ".btn.quiet { background: none; color: #dc3545; }\n"
            + ".btn.quiet .icon { color: #dc3545; }"
        )

        self.assertEqual(failures(sheet, "", "tarmar"), [])
        measured = {p.selector: p for p in audit_text_on_ground(sheet)}
        self.assertEqual(measured[".btn.quiet .icon"].background, "#ffffff")
        self.assertEqual(measured[".btn.quiet"].background, "#ffffff")

    def test_a_transparent_background_colour_clears_the_ground_too(self):
        sheet = (
            self.PAGE
            + ".btn { background: #dc3545; color: #ffffff; }\n"
            + ".btn.quiet { background-color: transparent; color: #dc3545; }"
        )

        measured = {p.selector: p for p in audit_text_on_ground(sheet)}

        self.assertEqual(measured[".btn.quiet"].background, "#ffffff")

    def test_a_ground_painted_after_it_was_cleared_is_painted(self):
        """The later declaration decides, as in a browser: here, the white."""
        sheet = (
            "body { background: #000000; color: #eeeeee; }\n"
            ".btn.quiet { background-color: transparent; background: #ffffff;"
            " color: #eeeeee; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".btn.quiet"])
        self.assertEqual(unreadable[0].background, "#ffffff")
        self.assertLess(unreadable[0].ratio, 1.2)

    def test_a_ground_cleared_after_it_was_painted_is_cleared(self):
        """``background: none`` after ``background-color: #333`` leaves no fill."""
        sheet = (
            self.PAGE
            + ".btn { background: #dc3545; color: #ffffff; }\n"
            + ".btn.quiet { background-color: #333333; background: none;"
            + " color: #555555; }"
        )

        self.assertEqual(failures(sheet, "", "tarmar"), [])
        measured = {p.selector: p for p in audit_text_on_ground(sheet)}
        self.assertEqual(measured[".btn.quiet"].background, "#ffffff")

    def test_a_modifier_that_sets_only_a_colour_stands_on_its_component(self):
        """``.row.dropped`` is a ``.row``: its grey text is on the row's grey."""
        sheet = (
            self.PAGE
            + ".row { background: #888888; color: #000000; }\n"
            + ".row.dropped { color: #999999; }"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".row.dropped"])
        self.assertEqual(unreadable[0].background, "#888888")

    def test_a_disabled_modifier_is_not_walked(self):
        sheet = (
            self.PAGE
            + self.ROW
            + ".row.disabled { background: #333333; color: #ffffff; }"
        )

        self.assertEqual(failures(sheet, "", "tarmar"), [])

    def test_a_modifier_inside_a_media_block_is_reported_under_that_block(self):
        sheet = (
            self.PAGE
            + self.ROW
            + "@media (max-width: 600px) {\n"
            + "    .row.dropped { background: #333333; color: #ffffff; }\n"
            + "}"
        )

        unreadable = failures(sheet, "", "tarmar")

        self.assertEqual([p.selector for p in unreadable], [".row.dropped .weight"])
        self.assertIn("max-width: 600px", unreadable[0].theme)

    def test_the_live_dropped_row_measures_its_text_on_its_own_grey(self):
        """The pairings the #49 review found, read from the sheets as they are."""
        every_sheet = "\n".join(stylesheet(name) for name in stylesheet_names())
        muted = custom_properties(stylesheet("base.css"))["--colour-surface-muted"]

        measured = {
            pairing.selector: pairing
            for pairing in audit_modified_descendants(every_sheet)
        }

        for selector in (
            ".equipment-row.in-pack.pack-dropped .item-equipped",
            ".equipment-row.in-pack.pack-dropped .item-weight",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, measured)
                self.assertEqual(measured[selector].background, muted.strip())
                self.assertTrue(measured[selector].passes)
        self.assertIn(".choice-btn:hover .choice-key", measured)


class TheInkFollowsTheComponentsDescendantRuleTest(SimpleTestCase):
    """A descendant inside a modifier shows the component's descendant ink (#135).

    ``ink_for`` looked a selector's ink up by its last compound only, so
    ``.row.dropped .weight``, which paints its own ground, was measured with
    ``body``'s ink rather than the ``.row .weight`` ink a browser applies
    inside the dropped row: a false failure when the component's ink passes
    and ``body``'s does not, and a false pass the other way round.
    """

    SHEET = (
        "body{background:#000;color:#eee}\n"
        ".row{background:#fff;color:#111}\n"
        ".row .weight{color:#555}\n"
        ".row.dropped{background:#333}\n"
        ".row.dropped .weight{background:#444}\n"
    )

    def measured(self, selector: str) -> set[tuple[str, str]]:
        """Every (ink, ground) pairing any audit reports for ``selector``."""
        audits = (
            audit_theme,
            audit_text_on_ground,
            audit_faded,
            audit_modified_descendants,
            audit_conditionals,
        )
        return {
            (pairing.foreground, pairing.background)
            for audit in audits
            for pairing in audit(self.SHEET, "", "tarmar")
            if pairing.selector == selector
        }

    def test_the_text_in_the_dropped_row_is_one_pairing_555_on_444(self):
        self.assertEqual(self.measured(".row.dropped .weight"), {("#555", "#444")})

    def test_no_pairing_borrows_the_bodys_ink(self):
        for pairing in audit_theme(self.SHEET, "", "tarmar"):
            if pairing.selector != "body":
                with self.subTest(selector=pairing.selector):
                    self.assertNotEqual(pairing.foreground, "#eee")

    def test_a_faded_descendant_rule_reaches_the_modifier_too(self):
        """Its opacity is read the same way as its ink."""
        sheet = self.SHEET + ".row .weight{opacity:.5}\n"
        (pairing,) = [
            pairing
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector == ".row.dropped .weight"
        ]
        self.assertEqual(pairing.opacity, 0.5)

    def test_a_state_under_a_modifier_keeps_its_own_ground_and_ink(self):
        """``.row .x:hover`` applies inside the dropped row too: the state rule
        is read with only the ancestors widened, never its own state dropped."""
        sheet = (
            self.SHEET
            + ".row .x{background:#fee2e2;color:#b71e1e}\n"
            + ".row .x:hover{background:#fecaca;color:#7f1d1d}\n"
        )
        measured = {
            pairing.selector: pairing
            for pairing in audit_modified_descendants(sheet, "", "tarmar")
        }
        hovered = measured[".row.dropped .x:hover"]
        self.assertEqual(
            (hovered.foreground, hovered.background), ("#7f1d1d", "#fecaca")
        )

    def test_a_rule_that_only_sets_full_opacity_is_still_measured(self):
        """``opacity: 1`` fades nothing, so audit_faded reads no such rule; the
        walk measures the text it holds, as a browser shows it (#135 review)."""
        for modifier in (".row.dropped", ".row:hover"):
            with self.subTest(modifier=modifier):
                sheet = (
                    "body{background:#000;color:#eee}\n"
                    ".row{background:#fff;color:#111}\n"
                    ".row .weight{color:#555}\n"
                    f"{modifier}{{background:#333}}\n"
                    f"{modifier} .weight{{opacity:1}}\n"
                )
                unreadable = [
                    pairing
                    for pairing in failures(sheet, "", "tarmar")
                    if pairing.selector == f"{modifier} .weight"
                ]
                self.assertEqual(
                    [(p.foreground, p.background) for p in unreadable],
                    [("#555", "#333")],
                )

    def test_the_rule_keeping_more_of_the_selector_wins(self):
        """``.a .c.d.e`` (four classes) outranks ``.a.b .c`` (three) for
        ``.a.b .c.d.e``, as in a browser (#135 review)."""
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".a.b .c{color:#999}\n"
            ".a .c.d.e{color:#111}\n"
            ".a.b .c.d.e{background:#fff}\n"
        )
        (pairing,) = [
            pairing
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector == ".a.b .c.d.e"
        ]
        self.assertEqual(pairing.foreground, "#111")

    def test_a_state_in_an_ancestor_is_kept_when_another_class_is_dropped(self):
        """``.row:hover.x .y`` widens to ``.row:hover .y`` with its colon, not
        to ``.rowhover .y`` (#135 review)."""
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".row:hover .y{color:#222}\n"
            ".row:hover.x .y{background:#fff}\n"
        )
        (pairing,) = [
            pairing
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector == ".row:hover.x .y"
        ]
        self.assertEqual(pairing.foreground, "#222")

    def test_an_ancestor_with_a_bracketed_argument_widens_whole(self):
        """A functional pseudo-class or an attribute is one simple selector,
        spaces, commas and nested brackets inside it kept: ``.row:is(.a .b).x
        .y`` widens to ``.row:is(.a .b) .y``. ``split()`` cut it at the inner
        space and the list's comma, and the simple-selector pattern at the
        first ``)`` and at an escaped colon, so no wider form met a rule and
        the text took ``body``'s ink (#163)."""
        for ancestor in (
            ".row:is(.a .b)",
            ".row:where(.a .b)",
            ".row:is(.a, .b)",
            ".row:is(:not(.a))",
            '.row[title="a b"]',
            ".row\\:wide",
        ):
            with self.subTest(ancestor=ancestor):
                sheet = (
                    "body{background:#fff;color:#000}\n"
                    ".row .y{color:#999}\n"
                    f"{ancestor} .y{{color:#222}}\n"
                    f"{ancestor}.x .y{{background:#fff}}\n"
                )
                inks = [
                    pairing.foreground
                    for pairing in audit_theme(sheet, "", "tarmar")
                    if pairing.selector == f"{ancestor}.x .y"
                ]
                self.assertEqual(inks, ["#222"])

    def test_a_not_is_dropped_whole_with_whatever_it_holds(self):
        """``:not(...)`` is dropped from the component's name with its whole
        argument, nested brackets and all: ``[^)]*`` stopped at the first
        ``)`` and named ``.row:not(:is(.a .b)) .y`` as ``.row) .y`` (#163)."""
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".row .y{color:#222}\n"
            ".row:not(:is(.a .b)) .y{background:#eee}\n"
        )
        grounds = [
            (pairing.foreground, pairing.background)
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector == ".row .y"
        ]
        self.assertEqual(grounds, [("#222", "#eee")])

    def test_an_escaped_colon_is_part_of_the_class_before_a_state(self):
        """``.a\\::hover`` is the class ``a:`` hovered: the pseudo read over the
        raw text started at the escaped colon and swallowed the real ``:hover``,
        so the hover took ``body``'s ink (#163 review)."""
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".a\\: .b{color:#222}\n"
            ".a\\::hover .b{background:#eee}\n"
        )
        grounds = [
            (pairing.foreground, pairing.background)
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector == ".a\\::hover .b"
        ]
        self.assertEqual(grounds, [("#222", "#eee")])


class ANegatedStateIsTheRestingLayerOfThatStateTest(SimpleTestCase):
    """``.btn:not(:hover)`` paints the button only while it is not hovered
    (#163 review): it is the resting layer of the hover, and the hover's own
    rule is the other layer. Read as a hover rule, it stood the hovered row's
    text on a fill the hovered row never shows, and measured the resting row
    on none (#430)."""

    SHEET = (
        "body{background:#fff;color:#000}\n"
        ".btn{color:#222}\n"
        ".btn:not(:hover){background:#111}\n"
        ".btn:hover{color:#333}\n"
    )

    def test_the_hover_stands_on_the_page_not_on_the_unhovered_fill(self):
        grounds = {
            (pairing.foreground, pairing.background)
            for audit in (audit_theme, audit_text_on_ground)
            for pairing in audit(self.SHEET, "", "tarmar")
            if pairing.selector == ".btn:hover"
        }
        self.assertEqual(grounds, {("#333", "#fff")})

    def test_the_button_at_rest_stands_on_its_fill(self):
        grounds = {
            (pairing.foreground, pairing.background)
            for pairing in audit_theme(self.SHEET, "", "tarmar")
            if pairing.selector == ".btn"
        }
        self.assertEqual(grounds, {("#222", "#111")})

    def test_a_hover_without_a_ground_stands_on_the_plain_one_not_the_negated(self):
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".btn{background:#fafafa}\n"
            ".btn:not(:hover){background:#111;color:#eee}\n"
            ".btn:hover{color:#333}\n"
        )
        grounds = {
            (pairing.selector, pairing.foreground, pairing.background)
            for audit in (audit_theme, audit_text_on_ground)
            for pairing in audit(sheet, "", "tarmar")
            if pairing.selector.startswith(".btn")
        }
        self.assertEqual(
            grounds, {(".btn", "#eee", "#111"), (".btn:hover", "#333", "#fafafa")}
        )

    def test_a_hover_without_an_ink_shows_the_plain_ink_not_the_negated(self):
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".btn{color:#222}\n"
            ".btn:not(:hover){color:#eee;background:#111}\n"
            ".btn:hover{background:#fafafa}\n"
        )
        inks = {
            pairing.foreground
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector == ".btn:hover"
        }
        self.assertEqual(inks, {"#222"})

    def test_a_hover_is_not_faded_by_a_negated_fade(self):
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".btn{background:#fafafa;color:#222}\n"
            ".btn:not(:hover){opacity:0.5}\n"
            ".btn:hover{background:#eee}\n"
        )
        opacities = {
            pairing.selector: pairing.opacity
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector.startswith(".btn")
        }
        self.assertEqual(opacities, {".btn": 0.5, ".btn:hover": 1.0})


class ADescendantOfANegatedStateTest(SimpleTestCase):
    """``.row:not(:hover) .y`` is the text of a row at rest: measured on its
    own ground, and kept off the hovered row's (#430)."""

    SHEET = (
        "body{background:#fff;color:#000}\n"
        ".row:not(:hover) .y{background:#111;color:#eee}\n"
        ".row:hover .y{color:#222}\n"
    )

    def pairings(self) -> set[tuple[str, str, str]]:
        return {
            (pairing.selector, pairing.foreground, pairing.background)
            for audit in (audit_theme, audit_text_on_ground)
            for pairing in audit(self.SHEET, "", "tarmar")
            if pairing.selector != "body"
        }

    def test_the_row_at_rest_is_measured_on_its_ground(self):
        self.assertIn((".row .y", "#eee", "#111"), self.pairings())

    def test_the_hovered_row_stands_on_the_page_not_on_the_resting_fill(self):
        self.assertIn((".row:hover .y", "#222", "#fff"), self.pairings())
        self.assertEqual(len(self.pairings()), 2)


class ANegatedStateHoldsForTheModifiersTextTest(SimpleTestCase):
    """Text inside a modifier that is a state is read as an element in that
    state: a hovered row's text takes neither the ink nor the fade of
    ``.row:not(:hover) .y`` (#430 review)."""

    def test_the_hovered_row_s_text_takes_no_resting_ink(self):
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".y{color:#222}\n"
            ".row{background:#fafafa}\n"
            ".row:hover{background:#111}\n"
            ".row:not(:hover) .y{color:#eee}\n"
        )
        hovered = [
            pairing
            for pairing in failures(sheet, "", "tarmar")
            if pairing.selector == ".row:hover .y"
        ]
        # Read with the resting row's #eee, it passed on the hovered #111.
        self.assertEqual(
            [(pairing.background, pairing.foreground != "#eee") for pairing in hovered],
            [("#111", True)],
        )

    def test_the_hovered_row_s_text_is_not_faded_by_the_resting_fade(self):
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".y{color:#222}\n"
            ".row{background:#fafafa}\n"
            ".row:hover{background:#eee}\n"
            ".row:not(:hover) .y{opacity:0.5}\n"
        )
        opacities = {
            pairing.opacity
            for pairing in audit_modified_descendants(sheet, "", "tarmar")
            if pairing.selector == ".row:hover .y"
        }
        self.assertEqual(opacities, {1.0})


class AFocusRingHasTheFocusTest(SimpleTestCase):
    """``:focus-visible`` implies ``:focus``, so ``.btn:not(:focus)`` does not
    paint the button showing its ring (#430 review)."""

    def test_the_ring_stands_on_the_plain_ground_not_the_unfocused_fill(self):
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".btn{background:#fafafa;color:#222}\n"
            ".btn:not(:focus){background:#111;color:#eee}\n"
            ".btn:focus-visible{color:#333}\n"
        )
        grounds = {
            (pairing.foreground, pairing.background)
            for audit in (audit_theme, audit_text_on_ground)
            for pairing in audit(sheet, "", "tarmar")
            if pairing.selector == ".btn:focus-visible"
        }
        self.assertEqual(grounds, {("#333", "#fafafa")})


class ANegationInsideIsOrWhereIsRestingTooTest(SimpleTestCase):
    """``:is(:not(:hover))`` is no more a hover than ``:not(:hover)`` is
    (#430 review)."""

    def test_it_is_read_as_resting_and_as_negating_the_hover(self):
        for selector in (".btn:is(:not(:hover))", ".row:where(.a, :not(:hover)) .y"):
            with self.subTest(selector=selector):
                self.assertFalse(_is_layer_rule(selector))
                self.assertEqual(_negated_states(selector), {":hover"})
        self.assertTrue(_is_layer_rule(".btn:is(:hover)"))

    def test_the_hover_stands_on_the_plain_ground(self):
        for wrapper in (":is", ":where"):
            with self.subTest(wrapper=wrapper):
                sheet = (
                    "body{background:#fff;color:#000}\n"
                    ".btn{background:#fafafa;color:#222}\n"
                    f".btn{wrapper}(:not(:hover)){{background:#111;color:#eee}}\n"
                    ".btn:hover{color:#333}\n"
                )
                pairings = {
                    (pairing.selector, pairing.foreground, pairing.background)
                    for audit in (audit_theme, audit_text_on_ground)
                    for pairing in audit(sheet, "", "tarmar")
                    if pairing.selector.startswith(".btn")
                }
                self.assertIn((".btn:hover", "#333", "#fafafa"), pairings)
                self.assertIn(
                    (f".btn{wrapper}(:not(:hover))", "#eee", "#111"), pairings
                )


class AStateInAnyOtherBracketIsStillALayerTest(SimpleTestCase):
    def test_is_hover_paints_the_hover(self):
        sheet = (
            "body{background:#fff;color:#000}\n"
            ".btn{background:#fafafa;color:#222}\n"
            ".btn:is(:hover){background:#111;color:#eee}\n"
        )
        grounds = {
            (pairing.selector, pairing.background)
            for pairing in audit_theme(sheet, "", "tarmar")
            if pairing.selector.startswith(".btn")
        }
        self.assertEqual(grounds, {(".btn", "#fafafa"), (".btn:is(:hover)", "#111")})
