"""The setup page's and the lobby's words a player reads (tarmar-studio #331
to #336): the default battle name, the seed's hint, a (?) help beside every
input and on the battle page's two Game Master panels, "Add" and "place" for
"seat", and "Remove" for "Strike".

Every expectation is read from the loaded configuration, never copied from it,
so a change of wording in the TOML files changes no test.
"""

import re
import tempfile
from dataclasses import fields, replace
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils.html import escape

from battle import magic_bounds
from battle.access import Actor, default_battle_name, default_name_regex
from battle.models import Battle, BattleDraft
from battle.persistence import CLASSIC_PROFILE, PROFILE_CHOICES, TARMAR_PROFILE
from battle.services import (
    add_draft_team,
    claim_seat,
    create_battle,
    set_magic_bounds_lifted,
)
from battle.templatetags.battle_help import setup_help_fills
from battle.views import lobby_blocked_line
from battle.wording import (
    SETUP_HELP_PLACEHOLDERS,
    SetupFieldWords,
    load_rulings_wording,
    words,
)
from bestiary.models import CATEGORY_CHOICES
from common.helpers import column_length
from common.refusal_words import refusal_words as common_refusal_words
from common.templatetags.help_disclosure import help_disclosure
from common.test_helpers import BaseTestCase, create_character

from .magic_fixtures import seated_rules
from .test_magic_bounds import CanonImposesTestCase, rules_imposing
from .test_services import make_beast
from .test_setup_views import make_draft

#: The rulings' words as the repository ships them.
RULINGS_WORDING_FILE = (
    Path(__file__).resolve().parents[2] / "config" / ("battle-rulings.toml")
)

#: The inputs only a Game Master's setup page carries (#750, #751).
GAME_MASTER_ONLY_INPUTS = {"writes_to_records"}


def help_button(label: str) -> str:
    """The configured name of the (?) beside ``label``, as the page escapes it."""
    return escape(common_refusal_words().help.button.format(label=label))


def setup_word(table: SetupFieldWords, name: str) -> str:
    """A setup input's label or help as the page draws it: its placeholders
    filled from their one source, escaped."""
    return escape(getattr(table, name).format(**setup_help_fills()))


#: A help's (?) control: the summary of a details.help, whatever it carries.
HELP_SUMMARY = re.compile(r'<details class="help"[^>]*>\s*<summary([^>]*)>')


class DefaultBattleNameTest(BaseTestCase):
    """A new draft arrives named, so a battle starts without typing (#331)."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player()
        self.login_as(self.player)

    def open_draft(self) -> BattleDraft:
        self.client.post(reverse("battle:setup-create"))
        return BattleDraft.objects.filter(created_by=self.player).latest("pk")

    def test_a_new_draft_arrives_with_the_configured_name(self):
        draft = self.open_draft()
        expected = words().battle_setup.default_name.format(number=1)
        self.assertEqual(draft.name, expected)
        page = self.client.get(reverse("battle:setup", args=[draft.pk]))
        self.assertContains(page, f'value="{escape(expected)}"')

    def numbered(self, number: int) -> str:
        return words().battle_setup.default_name.format(number=number)

    def test_the_number_follows_the_highest_the_maker_holds(self):
        create_battle(self.player, name=self.numbered(4), count=2, seed=1)
        create_battle(self.player, name="Named by hand", count=2, seed=1)
        latest = self.open_draft()
        self.assertEqual(latest.name, self.numbered(5))

    def test_a_discarded_draft_never_hands_its_number_out_twice(self):
        """Two drafts open, the first discarded, a third opened: the third
        is not named as the second is (the review of #331)."""
        first = self.open_draft()
        second = self.open_draft()
        self.client.post(reverse("battle:setup-discard", args=[first.pk]))
        self.assertFalse(BattleDraft.objects.filter(pk=first.pk).exists())
        third = self.open_draft()
        self.assertEqual(second.name, self.numbered(2))
        self.assertEqual(third.name, self.numbered(3))

    def test_a_name_only_like_the_pattern_is_not_counted(self):
        prefix, suffix = words().battle_setup.default_name.split("{number}")
        create_battle(self.player, name=f"{prefix}seven{suffix}", count=2, seed=1)
        create_battle(self.player, name=f"{prefix}9{suffix} again", count=2, seed=1)
        self.assertEqual(self.open_draft().name, self.numbered(1))

    def test_another_players_battles_do_not_count(self):
        create_battle(self.create_player(username="other"), name="Theirs", count=2)
        draft = self.open_draft()
        self.assertEqual(draft.name, words().battle_setup.default_name.format(number=1))

    def test_a_guest_counts_only_their_own(self):
        self.client.logout()
        self.client.post(reverse("battle:setup-create"))
        draft = BattleDraft.objects.get(created_by__isnull=True)
        self.assertEqual(draft.name, words().battle_setup.default_name.format(number=1))

    def test_the_database_reads_only_names_the_pattern_made(self):
        create_battle(self.player, name=self.numbered(7), count=2, seed=1)
        create_battle(self.player, name="Named by hand", count=2, seed=1)
        matcher = default_name_regex(words().battle_setup.default_name)
        self.assertEqual(
            list(
                Battle.objects.filter(name__regex=matcher).values_list(
                    "name", flat=True
                )
            ),
            [self.numbered(7)],
        )

    def test_a_trailing_newline_is_not_the_pattern_s(self):
        matcher = re.compile(default_name_regex(words().battle_setup.default_name))
        self.assertIsNotNone(matcher.match(self.numbered(3)))
        self.assertIsNone(matcher.match(self.numbered(3) + "\n"))

    def test_a_pattern_with_escaped_braces_matches_its_own_names(self):
        pattern = "{{Skirmish}} {number}"
        name = pattern.format(number=4)
        found = re.compile(default_name_regex(pattern)).match(name)
        assert found is not None, name
        self.assertEqual(found.group(1), "4")
        wordy = replace(
            words(), battle_setup=replace(words().battle_setup, default_name=pattern)
        )
        create_battle(self.player, name=name, count=2, seed=1)
        with override_settings(BATTLE_RULINGS_WORDING=wordy):
            self.assertEqual(
                default_battle_name(Actor(user=self.player, guest_key="")),
                pattern.format(number=5),
            )

    def test_a_pattern_s_own_symbols_are_taken_literally(self):
        matcher = re.compile(default_name_regex("Fight (no. {number})"))
        found = matcher.match("Fight (no. 12)")
        assert found is not None
        self.assertEqual(found.group(1), "12")
        self.assertIsNone(matcher.match("Fight Xno. 12)"))

    def test_a_pattern_without_its_number_stops_the_server(self):
        text = RULINGS_WORDING_FILE.read_text(encoding="utf-8")
        start = text.index("[battle_setup]")
        line = text.index("\ndefault_name = ", start)
        end = text.index("\n", line + 1)
        numberless = text[:line] + '\ndefault_name = "Battle"' + text[end:]
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        broken = directory / RULINGS_WORDING_FILE.name
        broken.write_text(numberless, encoding="utf-8")
        with self.assertRaisesMessage(ImproperlyConfigured, "number"):
            load_rulings_wording(broken)

    def test_the_name_is_cut_to_the_column(self):
        nobody = Actor(user=None, guest_key="")
        longest = column_length(BattleDraft, "name")
        long_pattern = "Long " * longest + "{number}"
        wordy = replace(
            words(),
            battle_setup=replace(words().battle_setup, default_name=long_pattern),
        )
        with override_settings(BATTLE_RULINGS_WORDING=wordy):
            self.assertEqual(len(default_battle_name(nobody)), longest)

    def test_the_battle_begins_under_the_default_name_untouched(self):
        draft = self.open_draft()
        setup_add = reverse("battle:setup-add", args=[draft.pk])
        self.client.post(setup_add, {"kind": "fighter", "archetype": "archer"})
        self.client.post(setup_add, {"kind": "fighter", "archetype": "wizard"})
        response = self.client.post(reverse("battle:setup-start", args=[draft.pk]))
        battle = Battle.objects.get(name=draft.name)
        self.assertRedirects(response, reverse("battle:detail", args=[battle.pk]))


class SetupHelpTest(BaseTestCase):
    """Every input carries a (?) whose help stays open until closed (#333)."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.login_as(self.dm)
        self.draft = make_draft(self.dm)

    def page(self) -> str:
        return self.client.get(
            reverse("battle:setup", args=[self.draft.pk])
        ).content.decode()

    def test_each_input_has_its_label_and_its_help(self):
        # A team and an entry, so each entry's team menu is drawn too.
        self.client.post(
            reverse("battle:setup-team-add", args=[self.draft.pk]),
            {"team_name": "Wolves"},
        )
        self.client.post(
            reverse("battle:setup-add", args=[self.draft.pk]),
            {"kind": "fighter", "archetype": "archer"},
        )
        page = self.page()
        # Each entry's team help is named for the entry, as its menu is.
        labels = {
            "entry_team": words().battle_setup.entry_team_label.format(
                entry=words().battle_setup.entry_numbered.format(
                    number=1, name=self.row_label(page)
                )
            )
        }
        for word_field in fields(SetupFieldWords):
            name = word_field.name
            with self.subTest(input=name):
                label = labels.get(name) or getattr(words().setup_labels, name).format(
                    **setup_help_fills()
                )
                self.assertIn(f'data-help="{name}"', page)
                self.assertIn(help_button(label), page)
                self.assertIn(setup_word(words().setup_help, name), page)

    def row_label(self, page: str) -> str:
        """The name the roster prints for its first entry, as the entry's
        menu is labelled by."""
        found = re.search(r'<strong class="muster-name">([^<]*)</strong>', page)
        assert found is not None
        return found.group(1)

    def test_each_entry_s_team_help_has_its_own_name(self):
        self.client.post(
            reverse("battle:setup-team-add", args=[self.draft.pk]),
            {"team_name": "Wolves"},
        )
        # Two of one archetype: the same name, told apart by their number.
        for archetype in ("archer", "archer"):
            self.client.post(
                reverse("battle:setup-add", args=[self.draft.pk]),
                {"kind": "fighter", "archetype": archetype},
            )
        page = self.page()
        names = re.findall(
            r'<details class="help" data-help="entry_team">\s*'
            r'<summary aria-label="([^"]*)"',
            page,
        )
        self.assertEqual(len(names), 2)
        self.assertEqual(len(set(names)), 2, names)

    def test_a_checkbox_label_reads_as_plain_text_beside_its_box(self):
        page = self.page()
        self.assertIn('<label for="setup-auto-start">', page)
        self.assertIn('<label class="setup-field-label" for="setup-seed">', page)

    def test_each_placeholder_is_filled_from_its_one_source(self):
        """Every word a help may name, and where it comes from."""
        setup_words = words().battle_setup
        profile_names = dict(PROFILE_CHOICES)
        sources = {
            "tarmar": profile_names[TARMAR_PROFILE],
            "classic": profile_names[CLASSIC_PROFILE],
            "advance": words().control.advance_turn,
            # Who plays a "Played by" menu's AI choice (#338).
            "ai": words().control.ai_owner,
            "free_for_all": words().turn_panel.free_for_all,
            "remove": setup_words.remove_button,
            "edit": setup_words.edit_button,
            "move": setup_words.move_button,
            "add_beast": setup_words.add_beast,
            "add_random_beast": setup_words.add_random_beast,
            "any_category": setup_words.any_category,
            "any_difficulty": setup_words.any_difficulty,
        }
        self.assertEqual(set(sources), set(SETUP_HELP_PLACEHOLDERS))
        fills = setup_help_fills()
        for placeholder, source in sources.items():
            with self.subTest(placeholder=placeholder):
                self.assertEqual(fills[placeholder], source)

    def test_no_help_is_drawn_with_a_placeholder_left_in_it(self):
        page = self.page()
        for word_field in fields(SetupFieldWords):
            with self.subTest(input=word_field.name):
                self.assertNotIn("{", setup_word(words().setup_help, word_field.name))
        # A help that names configured words is drawn with them filled in:
        # the rules profile's names the two profiles (the battle-wide Who
        # decides, which named the Advance button, went with #337).
        rules_help = setup_word(words().setup_help, "rules_profile")
        self.assertIn(escape(setup_help_fills()["tarmar"]), rules_help)
        self.assertIn(rules_help, page)

    def test_each_hint_is_tied_to_its_input(self):
        page = self.page()
        for input_id, hint in (
            ("setup-name", words().battle_setup.name_hint),
            ("setup-writes-to-records", words().battle_setup.writes_to_records_hint),
            ("setup-seed", words().battle_setup.seed_hint),
        ):
            with self.subTest(input=input_id):
                control = re.search(rf'<[^>]*id="{input_id}"[^>]*>', page)
                assert control is not None, input_id
                self.assertIn(f'aria-describedby="{input_id}-hint"', control.group(0))
                hint_text = hint.format(**setup_help_fills())
                self.assertIn(f'id="{input_id}-hint">{escape(hint_text)}</span>', page)
        # The battle-wide Who decides and its hint are gone (#337): each
        # roster line names its own player.
        self.assertNotIn('id="setup-control-mode"', page)
        self.assertNotIn('name="control_mode"', page)

    def test_a_player_has_no_help_for_an_input_they_are_not_offered(self):
        player = self.create_player()
        self.login_as(player)
        self.draft = make_draft(player)
        page = self.page()
        for name in GAME_MASTER_ONLY_INPUTS:
            self.assertNotIn(f'data-help="{name}"', page)

    def test_the_help_is_a_disclosure_and_never_a_tooltip(self):
        page = self.page()
        self.assertIn('<details class="help" data-help="seed">', page)
        summaries = HELP_SUMMARY.findall(page)
        self.assertEqual(len(summaries), page.count('<details class="help"'))
        for attributes in summaries:
            self.assertNotIn("title=", attributes)
        # Nor does the required mark carry a hover tooltip.
        self.assertNotRegex(page, r'class="setup-field-required"[^>]*title=')

    def test_the_help_is_outside_the_label_that_names_the_input(self):
        page = self.page()
        label_start = page.index('<label class="setup-field-label" for="setup-seed">')
        label_end = page.index("</label>", label_start)
        self.assertNotIn("data-help", page[label_start:label_end])
        self.assertIn('id="setup-seed"', page)

    def test_the_seed_says_what_it_is_for(self):
        page = self.page()
        self.assertIn(escape(words().battle_setup.seed_hint), page)
        self.assertIn('aria-describedby="setup-seed-hint"', page)

    def test_the_empty_text_draws_no_disclosure(self):
        self.assertEqual(help_disclosure("nothing", "Nothing", ""), "")

    def test_the_help_escapes_configured_words(self):
        drawn = help_disclosure("probe", "A & B", "<b>bold</b>")
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", drawn)
        self.assertIn(help_button("A & B"), drawn)


class SetupRosterWordsTest(BaseTestCase):
    """ "Add" puts a character on the roster (#334); "Remove" takes it off
    (#336)."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.login_as(self.dm)
        self.draft = make_draft(self.dm)
        create_character(self.dm, name="Morwen")
        self.setup_add = reverse("battle:setup-add", args=[self.draft.pk])

    def page(self):
        return self.client.get(reverse("battle:setup", args=[self.draft.pk]))

    def test_the_shelf_adds_and_never_seats(self):
        page = self.page().content.decode()
        self.assertIn(escape(words().battle_setup.add_character), page)
        visible = re.sub(r"<[^>]+>", " ", page)
        self.assertNotRegex(visible, r"(?i)\bseat\b")

    def test_the_shelf_search_draws_the_same_button(self):
        body = self.client.get(
            reverse("battle:setup-picker", args=[self.draft.pk, "characters"]),
            {"q": "Mor"},
        )
        self.assertContains(body, escape(words().battle_setup.add_character))

    def test_an_entry_is_removed_and_never_struck(self):
        self.client.post(self.setup_add, {"kind": "fighter", "archetype": "archer"})
        page = self.page()
        self.assertContains(
            page, f'data-confirm-label="{escape(words().battle_setup.remove_button)}"'
        )
        self.assertNotContains(page, "Strike")

    def test_a_team_asks_before_it_is_disbanded(self):
        """Disbanding loses the grouping, so the form asks first (#406)."""
        add_draft_team(self.draft, "Red & Blue")
        page = self.page()
        setup_words = words().battle_setup
        self.assertContains(
            page,
            f'data-confirm="{escape(setup_words.disband_team.format(team="Red & Blue"))}"',
        )
        self.assertContains(
            page, f'data-confirm-label="{escape(setup_words.disband_button)}"'
        )

    def test_each_entry_s_note_is_configured(self):
        self.client.post(self.setup_add, {"kind": "fighter", "archetype": "archer"})
        self.client.post(self.setup_add, {"kind": "random_beast"})
        page = self.page()
        setup_words = words().battle_setup
        for word in (
            setup_words.fighter_note,
            setup_words.random_beast_entry,
            setup_words.random_beast_any_note,
        ):
            self.assertContains(page, escape(word))

    def test_a_beast_gone_from_the_catalog_says_so(self):
        beast = make_beast()
        draft = make_draft(self.dm, roster_json=[{"kind": "beast", "slug": beast.slug}])
        beast.delete()
        page = self.client.get(reverse("battle:setup", args=[draft.pk]))
        self.assertContains(page, escape(words().battle_setup.beast_gone_note))

    def test_a_random_beast_names_its_filter(self):
        category, category_label = CATEGORY_CHOICES[0]
        draft = make_draft(
            self.dm, roster_json=[{"kind": "random_beast", "category": category}]
        )
        page = self.client.get(reverse("battle:setup", args=[draft.pk]))
        self.assertContains(
            page,
            escape(
                words().battle_setup.random_beast_note.format(filters=category_label)
            ),
        )

    def test_an_open_place_is_named_a_place(self):
        self.client.post(self.setup_add, {"kind": "fighter", "archetype": "archer"})
        self.client.post(self.setup_add, {"kind": "open_seat"})
        page = self.page()
        self.assertContains(page, escape(words().battle_setup.open_place_entry))
        self.assertContains(page, escape(words().battle_setup.add_open_place))
        self.assertContains(page, escape(words().battle_setup.opens_as_lobby))


class LobbyBlockedLineTest(BaseTestCase):
    """The lobby names the places holding its start in one sentence (#334)."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(self.dm, name="Pit", count=2, seed=3)
        self.figures = list(self.battle.combatants.order_by("pk"))

    def test_nothing_holds_the_start(self):
        self.assertEqual(lobby_blocked_line([]), "")

    def test_one_figure_is_named_in_bold(self):
        figure = self.figures[0]
        line = lobby_blocked_line([figure])
        expected = escape(words().lobby.blocked_one).format(
            names=f"<strong>{escape(figure.display_name)}</strong>"
        )
        self.assertEqual(line, expected)

    def test_several_are_named_together(self):
        line = lobby_blocked_line(self.figures)
        for figure in self.figures:
            self.assertIn(f"<strong>{escape(figure.display_name)}</strong>", line)
        self.assertTrue(
            line.startswith(escape(words().lobby.blocked_many).split("{names}")[0])
        )

    def test_a_name_is_escaped(self):
        figure = self.figures[0]
        figure.display_name = "<script>"
        self.assertIn("&lt;script&gt;", lobby_blocked_line([figure]))


class LobbyPlaceWordsTest(BaseTestCase):
    """The lobby offers places, not seats (#334)."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.player = self.create_player()
        self.battle = create_battle(
            self.dm, name="Open Pit", count=1, seed=7, player_seats=1
        )
        self.seat = self.battle.combatants.get(is_open_seat=True)
        self.detail = reverse("battle:detail", args=[self.battle.pk])

    def test_the_lobby_heading_and_the_take_offer(self):
        self.login_as(self.player)
        page = self.client.get(self.detail)
        self.assertContains(page, f"<h2>{escape(words().lobby.heading)}</h2>")
        self.assertContains(page, escape(words().lobby.take_place))
        self.assertContains(page, escape(words().lobby.lede_open))

    def test_the_lobby_says_who_decides_in_its_words(self):
        """Who will decide once the fight begins, with no battle-wide mode
        to name since #337: each figure's player is on its line."""
        self.login_as(self.player)
        page = self.client.get(self.detail)
        self.assertContains(page, escape(words().lobby.players_note))

    def test_a_game_master_releases_a_place_and_is_asked_first(self):
        claim_seat(self.battle.pk, self.seat.pk, self.player, archetype="archer")
        self.seat.refresh_from_db()
        self.login_as(self.dm)
        page = self.client.get(self.detail)
        self.assertContains(page, escape(words().lobby.release_place))
        self.assertContains(
            page,
            escape(
                words().lobby.release_confirm.format(
                    name=self.seat.display_name, player=self.player.username
                )
            ),
        )
        self.assertContains(page, escape(words().lobby.release_confirm_button))

    def test_the_holder_gives_up_a_place_and_is_asked_first(self):
        """The player loses the figure they brought, so giving the place up
        asks first, as a Game Master freeing it does (#406)."""
        claim_seat(self.battle.pk, self.seat.pk, self.player, archetype="archer")
        self.seat.refresh_from_db()
        self.login_as(self.player)
        page = self.client.get(self.detail)
        self.assertContains(page, escape(words().lobby.lede_holder))
        self.assertContains(page, escape(words().lobby.give_up_place))
        self.assertContains(
            page,
            'data-confirm="'
            + escape(words().lobby.give_up_confirm.format(name=self.seat.display_name)),
        )
        self.assertContains(
            page, f'data-confirm-label="{escape(words().lobby.give_up_confirm_button)}"'
        )

    def test_the_list_counts_places_taken(self):
        self.login_as(self.player)
        page = self.client.get(reverse("battle:list"))
        self.assertContains(
            page, escape(words().battle_list.places_taken_one.format(taken=0, total=1))
        )


class GameMasterPanelHelpTest(BaseTestCase):
    """The battle page's Game Master panels say what they are for (#335)."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(self.dm, name="Pit", count=2, seed=5)
        self.detail = reverse("battle:detail", args=[self.battle.pk])

    def test_a_helps_heading_is_named_by_its_label_alone(self):
        self.login_as(self.dm)
        page = self.client.get(self.detail)
        self.assertContains(page, f"<h2>{escape(words().hth_agreement.heading)}</h2>")

    def test_the_control_desk_names_the_advance_button_in_its_words(self):
        self.login_as(self.dm)
        page = self.client.get(self.detail)
        control_words = words().control
        self.assertContains(
            page,
            escape(
                control_words.nothing_waits.format(advance=control_words.advance_turn)
            ),
        )

    def test_who_plays_each_figure_has_its_help(self):
        """The panel that names each figure's player (#337) has its (?), in
        the configured words, the AI and the Advance button filled in."""
        self.login_as(self.dm)
        page = self.client.get(self.detail)
        control_words = words().control
        self.assertContains(page, 'data-help="players"')
        self.assertContains(page, help_button(control_words.players_heading))
        self.assertContains(
            page,
            escape(
                control_words.players_help.format(
                    ai=control_words.ai_owner, advance=control_words.advance_turn
                )
            ),
        )

    def test_hand_to_hand_by_agreement_has_its_help(self):
        for viewer in (self.dm, self.create_player()):
            with self.subTest(viewer=viewer.username):
                self.login_as(viewer)
                page = self.client.get(self.detail)
                self.assertContains(page, 'data-help="hth_agreement"')
                self.assertContains(page, help_button(words().hth_agreement.heading))
                self.assertContains(page, escape(words().hth_agreement.help))

    def test_the_panels_render_their_help_for_the_poll_too(self):
        self.login_as(self.dm)
        state = self.client.get(reverse("battle:state", args=[self.battle.pk])).json()
        rulings = "".join(state["rulings_html"].values())
        self.assertIn(escape(words().hth_agreement.help), rulings)


class MagicBoundsHelpTest(CanonImposesTestCase):
    """The magic-bounds panel's (?) names the bounds it can lift (#335)."""

    imposed = (magic_bounds.CHANNEL, magic_bounds.COUNTER_BOUNDS)

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(self.dm, name="Pit", count=2, seed=5)
        self.detail = reverse("battle:detail", args=[self.battle.pk])

    def expected_help(self) -> str:
        bounds_words = words().magic_bounds
        return escape(
            bounds_words.help.format(
                bounds=magic_bounds.bound_words(self.imposed),
                hold_again=bounds_words.hold_again,
            )
        )

    def test_every_viewer_reads_it(self):
        for viewer in (self.dm, self.create_player()):
            with self.subTest(viewer=viewer.username):
                self.login_as(viewer)
                page = self.client.get(self.detail)
                self.assertContains(page, 'data-help="magic_bounds"')
                self.assertContains(page, help_button(words().magic_bounds.heading))
                self.assertContains(page, self.expected_help())

    def test_it_names_only_the_bounds_this_canon_imposes(self):
        self.login_as(self.dm)
        page = self.client.get(self.detail).content.decode()
        body = page[page.index('data-help="magic_bounds"') :]
        body = body[: body.index("</details>")]
        self.assertNotIn(escape(words().magic_bounds.push_cap), body)
        self.assertIn(escape(words().magic_bounds.channel), body)

    def test_the_poll_carries_it_too(self):
        self.login_as(self.dm)
        state = self.client.get(reverse("battle:state", args=[self.battle.pk])).json()
        self.assertIn(self.expected_help(), "".join(state["rulings_html"].values()))


class MagicBoundsHelpUnderLaterRulesTest(BaseTestCase):
    """A bound lifted under earlier rules, read under a canon that imposes
    none: the help does not claim the rules still hold a caster to it."""

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.battle = create_battle(self.dm, name="Pit", count=2, seed=5)
        figure = self.battle.combatants.order_by("pk").first()
        assert figure is not None
        with seated_rules(rules_imposing(magic_bounds.CHANNEL)):
            set_magic_bounds_lifted(
                self.battle.pk,
                Actor(user=self.dm, guest_key=""),
                combatant_id=figure.pk,
                bounds=[magic_bounds.CHANNEL],
                lifted=True,
            )
        # The rules change: the loaded canon now imposes no bound at all.
        self.enterContext(seated_rules(rules_imposing()))

    def test_the_help_says_the_bounds_were_lifted_under_earlier_rules(self):
        self.login_as(self.dm)
        page = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        bounds_words = words().magic_bounds
        self.assertContains(
            page,
            escape(
                bounds_words.help_earlier_rules.format(
                    bounds=magic_bounds.bound_words([magic_bounds.CHANNEL])
                )
            ),
        )
        self.assertNotContains(
            page,
            escape(
                bounds_words.help.format(
                    bounds=magic_bounds.bound_words([magic_bounds.CHANNEL]),
                    hold_again=bounds_words.hold_again,
                )
            ),
        )


class SetupWordsLoadTest(SimpleTestCase):
    """The labels and their help are one set of keys (#333)."""

    def test_the_shipped_file_loads(self):
        loaded = load_rulings_wording(RULINGS_WORDING_FILE)
        self.assertEqual(
            {word_field.name for word_field in fields(type(loaded.setup_labels))},
            {word_field.name for word_field in fields(type(loaded.setup_help))},
        )

    def test_a_label_without_its_help_stops_the_server(self):
        text = RULINGS_WORDING_FILE.read_text(encoding="utf-8")
        start = text.index("[setup_help]")
        seed_line = text.index("\nseed = ", start)
        without_seed = text[:seed_line] + text[text.index("\n", seed_line + 1) :]
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        broken = directory / RULINGS_WORDING_FILE.name
        broken.write_text(without_seed, encoding="utf-8")
        with self.assertRaisesMessage(ImproperlyConfigured, "missing keys ['seed']"):
            load_rulings_wording(broken)
