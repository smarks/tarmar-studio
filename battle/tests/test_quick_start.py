"""The battle list says what a battle is, and a quick start (#200, #202).

#200: a newcomer meets the battle list first, and it said "Battle Royale
Simulator" and "opens the muster". The heading and the line under it now say
what a battle is, and the full setup's list of who fights is the roster
wherever a player reads it. The words are configuration.

#202: a newcomer's first fight began on a setup page that shows everything at
once. The quick start puts one of the player's own finished characters
against one catalog beast of about its strength, on the default rules and a
rolled seed, through the setup's own gate, so it makes nothing the full setup
would refuse the player.
"""

import random
import re

from django.urls import reverse
from django.utils.html import escape, strip_tags

from battle import control
from battle.adaptation import beast_attack
from battle.models import Battle, BattleDraft
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.refusal_words import refusal_words
from battle.services import (
    BattleRefusal,
    add_draft_entry,
    create_battle,
    quick_start,
    quick_start_beast,
)
from battle.wording import words
from bestiary.generation import DIFFICULTY_BANDS, band_for_strength
from common.test_helpers import BaseTestCase, create_character

#: The word #200 retired from what a player reads.
RETIRED_WORD = "muster"
#: Attributes whose values a reader sees or hears: a confirmation's question,
#: a screen reader's label, a tooltip.
READ_ATTRIBUTES = re.compile(
    r'(?:data-confirm|aria-label|title|placeholder|alt)="([^"]*)"'
)
SCRIPT = re.compile(r"<script\b.*?</script>", re.DOTALL)


def read_text(html: str) -> str:
    """What a reader of the page meets: its text and its spoken attributes."""
    without_scripts = SCRIPT.sub("", html)
    return " ".join(
        [strip_tags(without_scripts), *READ_ATTRIBUTES.findall(without_scripts)]
    )


class SuitableBeastTest(BaseTestCase):
    """The beast a character meets: about its strength, and able to fight."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player()

    def test_the_beast_is_in_the_characters_band_and_no_stronger(self):
        for strength in (6, 8, 12, 14, 20):
            with self.subTest(strength=strength):
                character = create_character(self.player, strength=strength)
                beast = quick_start_beast(character, random.Random(strength))
                minimum, maximum = DIFFICULTY_BANDS[band_for_strength(strength)]
                self.assertGreaterEqual(beast.strength, max(minimum, strength // 2))
                self.assertLessEqual(beast.strength, strength)
                self.assertGreater(beast.movement, 0)
                self.assertFalse(beast_attack(beast).substituted)
                self.assertFalse(beast.is_generated)

    def test_the_same_seed_draws_the_same_beast(self):
        character = create_character(self.player, strength=12)
        first = quick_start_beast(character, random.Random(41))
        again = quick_start_beast(character, random.Random(41))
        self.assertEqual(first, again)

    def test_a_strength_with_no_match_below_it_takes_the_bands_fighters(self):
        # The weakest band's beasts start above a strength of 0.
        character = create_character(self.player, strength=0)
        beast = quick_start_beast(character, random.Random(3))
        self.assertEqual(band_for_strength(beast.strength), band_for_strength(0))

    def test_each_strength_falls_in_one_band(self):
        self.assertEqual(band_for_strength(9), "easy")
        self.assertEqual(band_for_strength(10), "moderate")
        self.assertEqual(band_for_strength(59), "hard")
        self.assertEqual(band_for_strength(200), "deadly")


class QuickStartServiceTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.player = self.create_player()
        self.character = create_character(self.player, name="Aldwin")

    def start(self, user=None, character_id=None) -> Battle:
        return quick_start(
            self.player if user is None else user,
            character_id=self.character.pk if character_id is None else character_id,
            rules_profile=TARMAR_PROFILE,
        )

    def test_the_character_meets_one_beast_and_the_fight_is_ready(self):
        battle = self.start()

        self.assertEqual(battle.status, Battle.STATUS_SETUP)
        self.assertEqual(battle.rules_profile, TARMAR_PROFILE)
        self.assertIsNotNone(battle.seed)
        self.assertFalse(battle.writes_to_records)
        figures = list(battle.combatants.all())
        self.assertEqual(len(figures), 2)
        (mine,) = [figure for figure in figures if figure.character == self.character]
        (beast,) = [figure for figure in figures if figure.beast is not None]
        self.assertEqual(battle.control_mode, control.AUTOMATIC)
        self.assertEqual(mine.control_mode, control.MANUAL)
        self.assertEqual(beast.control_mode, control.INHERIT)
        self.assertEqual(
            battle.name,
            words().quick_start.battle_name.format(
                character="Aldwin", beast=beast.beast.name
            ),
        )
        self.assertFalse(BattleDraft.objects.filter(created_by=self.player).exists())

    def test_the_rules_are_the_ones_the_door_proposes(self):
        battle = quick_start(
            self.player, character_id=self.character.pk, rules_profile=CLASSIC_PROFILE
        )
        self.assertEqual(battle.rules_profile, CLASSIC_PROFILE)

    def test_a_guest_is_refused(self):
        with self.assertRaisesMessage(
            BattleRefusal, refusal_words().services.quick_start_guest
        ):
            quick_start(
                None, character_id=self.character.pk, rules_profile=TARMAR_PROFILE
            )

    def test_an_unfinished_character_is_refused(self):
        unfinished = create_character(self.player, name="Half", fatigue_roll=None)
        with self.assertRaisesMessage(
            BattleRefusal, refusal_words().services.quick_start_no_character
        ):
            self.start(character_id=unfinished.pk)
        self.assertFalse(Battle.objects.exists())

    def test_a_dead_character_is_refused(self):
        fallen = create_character(self.player, name="Fallen", is_alive=False)
        with self.assertRaisesMessage(
            BattleRefusal, refusal_words().services.quick_start_no_character
        ):
            self.start(character_id=fallen.pk)

    def test_another_players_character_is_refused_even_to_a_game_master(self):
        """Held to the rules: one of *your* characters. A Game Master's full
        setup may seat anyone's, but a quick start brings your own."""
        game_master = self.create_dm()
        with self.assertRaisesMessage(
            BattleRefusal, refusal_words().services.quick_start_no_character
        ):
            self.start(user=game_master)
        self.assertFalse(Battle.objects.exists())

    def test_it_builds_only_what_the_full_setup_would(self):
        """The same roster through the setup's own gate gives the same
        figures, so the quick start can make nothing the setup would not."""
        battle = self.start()
        beast = battle.combatants.get(beast__isnull=False).beast
        draft = BattleDraft.objects.create(created_by=self.player, name="Same")
        add_draft_entry(
            draft, self.player, kind="character", character_id=self.character.pk
        )
        add_draft_entry(draft, self.player, kind="beast", slug=beast.slug)
        by_hand = create_battle(
            self.player,
            name="Same",
            seed=battle.seed,
            character_ids=(self.character.pk,),
            beast_slugs=(beast.slug,),
            count=0,
        )
        self.assertEqual(
            sorted(by_hand.combatants.values_list("display_name", flat=True)),
            sorted(battle.combatants.values_list("display_name", flat=True)),
        )


class QuickStartPageTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.player = self.create_player()
        self.url = reverse("battle:quick-start")

    def test_a_player_picks_a_character_and_lands_on_the_fight(self):
        character = create_character(self.player, name="Aldwin")
        self.login_as(self.player)
        page = self.client.get(self.url)
        self.assertContains(page, escape(words().quick_start.heading))
        self.assertContains(page, f'value="{character.pk}"')

        response = self.client.post(self.url, {"character_id": character.pk})

        battle = Battle.objects.get()
        self.assertRedirects(
            response,
            reverse("battle:detail", args=[battle.pk]),
            fetch_redirect_response=False,
        )

    def test_a_player_with_no_finished_character_is_sent_to_make_one(self):
        create_character(self.player, name="Half", fatigue_roll=None)
        self.login_as(self.player)
        page = self.client.get(self.url)
        self.assertContains(
            page, escape(refusal_words().services.quick_start_no_character)
        )
        self.assertContains(page, reverse("characters:create"))
        self.assertNotContains(page, 'name="character_id"')

    def test_a_guest_is_told_to_sign_in(self):
        page = self.client.get(self.url)
        self.assertContains(page, escape(refusal_words().services.quick_start_guest))
        self.assertNotContains(page, 'name="character_id"')

    def test_a_refused_start_keeps_its_reason_on_the_page(self):
        stranger = create_character(self.create_player(username="other"), name="Theirs")
        self.login_as(self.player)
        create_character(self.player, name="Mine")
        response = self.client.post(self.url, {"character_id": stranger.pk})
        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            escape(refusal_words().services.quick_start_no_character),
            status_code=400,
        )
        self.assertFalse(Battle.objects.exists())

    def test_a_post_with_no_character_is_refused(self):
        self.login_as(self.player)
        response = self.client.post(self.url, {})
        self.assertEqual(response.status_code, 400)

    def test_the_full_setup_is_one_button_away(self):
        self.login_as(self.player)
        page = self.client.get(self.url)
        self.assertContains(page, reverse("battle:setup-create"))
        self.assertContains(page, escape(words().quick_start.full_setup))


class BattleListSaysWhatABattleIsTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.player = self.create_player()

    def test_the_heading_and_line_say_what_a_battle_is(self):
        self.login_as(self.player)
        page = self.client.get(reverse("battle:list"))
        list_words = words().battle_list
        self.assertContains(page, f"<h1>{list_words.heading}</h1>", html=True)
        self.assertContains(page, escape(list_words.lede))
        self.assertContains(page, escape(list_words.empty))
        self.assertContains(page, reverse("battle:quick-start"))

    def test_a_guest_reads_the_guests_empty_list_and_no_quick_start(self):
        page = self.client.get(reverse("battle:list"))
        self.assertContains(page, escape(words().battle_list.empty_guest))
        self.assertNotContains(page, reverse("battle:quick-start"))


class RosterNotMusterTest(BaseTestCase):
    """#200: "muster" is gone from what a player reads, swept page by page and
    across the configured words."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player()
        self.character = create_character(self.player, name="Aldwin")
        self.login_as(self.player)

    def assert_reads_plainly(self, response) -> None:
        self.assertNotIn(RETIRED_WORD, read_text(response.content.decode()).lower())

    def test_the_configured_words_never_say_it(self):
        for table in (words(), refusal_words()):
            for group in vars(table).values():
                for key, sentence in vars(group).items():
                    with self.subTest(key=key):
                        self.assertNotIn(RETIRED_WORD, sentence.lower())

    def test_the_list_with_a_draft_on_it(self):
        self.client.post(reverse("battle:setup-create"))
        self.assert_reads_plainly(self.client.get(reverse("battle:list")))

    def test_the_setup_empty_and_with_an_entry(self):
        self.client.post(reverse("battle:setup-create"))
        draft = BattleDraft.objects.get()
        setup = reverse("battle:setup", args=[draft.pk])
        self.assert_reads_plainly(self.client.get(setup))
        add_draft_entry(
            draft, self.player, kind="character", character_id=self.character.pk
        )
        add_draft_entry(draft, self.player, kind="open_seat")
        self.assert_reads_plainly(self.client.get(setup))

    def test_the_lobby(self):
        battle = create_battle(
            self.player, name="Lobby", count=1, seed=3, player_seats=1
        )
        page = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertContains(page, escape(words().lobby.heading))
        self.assert_reads_plainly(page)

    def test_a_too_small_roster_says_how_small(self):
        self.client.post(reverse("battle:setup-create"))
        draft = BattleDraft.objects.get()
        add_draft_entry(
            draft, self.player, kind="character", character_id=self.character.pk
        )
        page = self.client.get(reverse("battle:setup", args=[draft.pk]))
        self.assertContains(
            page,
            escape(words().battle_setup.roster_too_small_one.format(fewest=2, total=1)),
        )
