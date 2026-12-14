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

import dataclasses
import random
import re
from collections.abc import Iterator, Mapping
from html.parser import HTMLParser

from django.urls import reverse
from django.utils.html import escape

from battle import control
from battle.access import Actor, decides_for, plays
from battle.adaptation import beast_attack
from battle.generation import ARCHETYPES
from battle.models import Battle, BattleDraft, BattleEvent
from battle.persistence import CLASSIC_PROFILE, TARMAR_PROFILE
from battle.refusal_words import refusal_words
from battle.services import (
    MAX_COMBATANTS,
    BattleRefusal,
    add_draft_entry,
    advance_turn,
    create_battle,
    quick_start,
    quick_start_beast,
    start_draft,
)
from battle.views import pending_payload, seat_summaries
from battle.wording import words
from bestiary.generation import DIFFICULTY_BANDS, band_for_strength
from bestiary.models import Beast
from characters.skills import get_aging_penalties_for_age
from common.test_helpers import BaseTestCase, create_character

#: The word #200 retired from what a player reads.
RETIRED_WORD = "muster"
#: Attributes whose values a reader sees or hears: a confirmation's question,
#: a screen reader's label, a tooltip.
READ_ATTRIBUTES = frozenset(
    {"data-confirm", "aria-label", "title", "placeholder", "alt"}
)
#: Elements whose content is code, not text a reader meets.
UNREAD_ELEMENTS = frozenset({"script", "style"})
#: The payload key every change-of-control log line carries.
CONTROL_PAYLOAD_KEY = "control_mode"


def control_lines(battle: Battle) -> list[BattleEvent]:
    """The battle's log lines that record a change of who decides."""
    return [
        event
        for event in BattleEvent.objects.filter(battle=battle)
        if CONTROL_PAYLOAD_KEY in (event.payload or {})
    ]


class _ReadTextParser(HTMLParser):
    """Collects what a reader of a page meets: the text outside scripts and
    styles, and the values of :data:`READ_ATTRIBUTES` on every element.

    A parser, not a pattern: it reads tags in any case, attributes in any
    quoting, and entities decoded, as a browser does.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.read: list[str] = []
        self._unread_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.read.extend(
            value for name, value in attrs if name in READ_ATTRIBUTES and value
        )
        if tag in UNREAD_ELEMENTS:
            self._unread_depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # A self-closed element opens nothing to skip.
        self.read.extend(
            value for name, value in attrs if name in READ_ATTRIBUTES and value
        )

    def handle_endtag(self, tag: str) -> None:
        if tag in UNREAD_ELEMENTS and self._unread_depth:
            self._unread_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._unread_depth:
            self.read.append(data)


def read_text(html: str) -> str:
    """What a reader of the page meets: its text and its spoken attributes."""
    parser = _ReadTextParser()
    parser.feed(html)
    parser.close()
    return " ".join(parser.read)


def configured_sentences(value: object, path: str) -> Iterator[tuple[str, str]]:
    """Every sentence in a loaded wording table, at any depth, by its path.

    A table is dataclasses of groups, and a group's value may itself be a
    mapping or a sequence of sentences (a per-option table, say). Anything
    else is a shape this sweep does not know, and it says so rather than
    passing over it.
    """
    if isinstance(value, str):
        yield path, value
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            yield from configured_sentences(
                getattr(value, field.name), f"{path}.{field.name}"
            )
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from configured_sentences(item, f"{path}[{key!r}]")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from configured_sentences(item, f"{path}[{index}]")
    else:
        raise TypeError(
            f"{path} is a {type(value).__name__}; the sweep reads only "
            "sentences, dataclasses, mappings and sequences"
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

    def test_an_aged_character_meets_a_beast_of_the_strength_it_has_left(self):
        """Aging takes strength away; the beast is matched to what is left,
        not to the strength the record began with. The age is the schedule's
        first to take enough strength to move the record's band, read from the
        rules rather than typed here."""
        left = 8
        age = next(
            age
            for age in range(1, 1000)
            if (totals := get_aging_penalties_for_age(age))
            and band_for_strength(left + abs(totals["strength"]))
            != band_for_strength(left)
        )
        aged = create_character(self.player, age=age)
        drop = aged.strength - aged.effective_strength
        aged.strength = left + drop
        aged.save()
        aged.refresh_from_db()
        self.assertEqual(aged.effective_strength, left)
        self.assertNotEqual(band_for_strength(aged.strength), band_for_strength(left))
        for seed in range(6):
            with self.subTest(seed=seed):
                beast = quick_start_beast(aged, random.Random(seed))
                self.assertEqual(
                    band_for_strength(beast.strength), band_for_strength(left)
                )
                self.assertLessEqual(beast.strength, left)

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
        # One player each (#337): the character its owner's by hand, the
        # beast the AI's, each written on its own row.
        self.assertEqual(mine.control_mode, control.MANUAL)
        self.assertEqual(mine.player, self.player)
        self.assertEqual(beast.control_mode, control.AUTOMATIC)
        self.assertEqual(
            battle.name,
            words().quick_start.battle_name.format(
                character="Aldwin", beast=beast.beast.name
            ),
        )
        self.assertFalse(BattleDraft.objects.filter(created_by=self.player).exists())

    def test_the_log_does_not_open_with_a_change_of_control(self):
        """The figure is played by hand from its creation, so nothing in the
        log says its mode changed."""
        battle = self.start()
        self.assertEqual(control_lines(battle), [])

    def test_the_full_setup_writes_no_change_of_control_either(self):
        draft = BattleDraft.objects.create(created_by=self.player, name="Setup")
        add_draft_entry(
            draft, self.player, kind="character", character_id=self.character.pk
        )
        add_draft_entry(draft, self.player, kind="fighter", archetype=ARCHETYPES[0])
        battle = start_draft(draft)
        self.assertEqual(control_lines(battle), [])
        # Each figure arrives with its line's player (#337): the character
        # its owner's by hand, the fighter the AI's.
        modes = {
            figure.character_id == self.character.pk: figure.control_mode
            for figure in battle.combatants.all()
        }
        self.assertEqual(modes, {True: control.MANUAL, False: control.AUTOMATIC})

    def test_a_seated_character_must_be_on_the_roster(self):
        other = create_character(self.player, name="Elsewhere")
        with self.assertRaises(ValueError):
            create_battle(
                self.player,
                name="Odd",
                count=1,
                character_ids=(self.character.pk,),
                seated_character_ids=(other.pk,),
            )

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
            BattleRefusal, refusal_words().services.quick_start_unfinished_character
        ):
            self.start(character_id=unfinished.pk)
        self.assertFalse(Battle.objects.exists())

    def test_a_dead_character_is_refused(self):
        fallen = create_character(self.player, name="Fallen", is_alive=False)
        with self.assertRaisesMessage(
            BattleRefusal, refusal_words().services.quick_start_unfinished_character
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


class QuickStartSeatsThePlayerTest(BaseTestCase):
    """The player sits in their own quick-start character (#237).

    Quick start put the character on the roster unseated, so
    ``battle.access.plays`` answered for it through ``commands_foes``, which
    is true for any Game Master account: a Game Master opening a player's
    quick-start battle read "Manual — played by you" on the player's card,
    and the page treated him as the one who plays it. The player now sits in
    the character, as a lobby claim seats them, and the seat rules answer:
    the player plays it, the card names them to everyone else, and a Game
    Master keeps the override through ``decides_for``.
    """

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="quickseat237")
        self.game_master = self.create_dm(username="quickmaster237")
        self.bystander = self.create_user(username="quickwatcher237")
        self.character = create_character(self.player, name="Wren Ashby")
        self.battle = quick_start(
            self.player, character_id=self.character.pk, rules_profile=TARMAR_PROFILE
        )
        self.figure = self.battle.combatants.get(character=self.character)
        self.beast = self.battle.combatants.get(beast__isnull=False)

    @staticmethod
    def actor(user) -> Actor:
        return Actor.for_user_or_guest(user, "")

    def summary(self, user, combatant) -> dict:
        (seat,) = [
            seat
            for seat in seat_summaries(self.battle, self.actor(user))
            if seat["combatant_id"] == combatant.pk
        ]
        return seat

    def test_the_player_holds_the_seat_of_their_own_character(self):
        self.assertEqual(self.figure.player, self.player)
        self.assertEqual(self.figure.guest_key, "")
        self.assertFalse(self.figure.is_open_seat)
        self.assertEqual(self.figure.control_mode, control.MANUAL)
        self.assertIsNone(self.beast.player)

    def test_the_player_plays_it_and_a_game_master_decides_for_it(self):
        """Held to the seat for a player; the Game Master overrides."""
        for user, plays_it, acts_for in (
            (self.player, True, True),
            (self.game_master, False, True),
            (self.bystander, False, False),
        ):
            with self.subTest(user=user.username):
                actor = self.actor(user)
                self.assertEqual(plays(actor, self.battle, self.figure), plays_it)
                self.assertEqual(decides_for(actor, self.battle, self.figure), acts_for)

    def test_the_beast_is_still_the_runner_s_and_the_game_master_s(self):
        for user in (self.player, self.game_master):
            with self.subTest(user=user.username):
                actor = self.actor(user)
                self.assertTrue(plays(actor, self.battle, self.beast))
                self.assertTrue(decides_for(actor, self.battle, self.beast))

    def test_a_game_master_s_card_names_the_player(self):
        said = words().control
        named = said.manual_line.format(owner=self.player.username)

        theirs = self.summary(self.game_master, self.figure)
        mine = self.summary(self.player, self.figure)

        self.assertFalse(theirs["you_decide"])
        self.assertFalse(theirs["is_you"])
        self.assertEqual(theirs["player"], self.player.username)
        self.assertEqual(theirs["control_line"], named)
        self.assertTrue(theirs["can_set_control"], "the Game Master's override")
        self.assertTrue(mine["you_decide"])
        self.assertTrue(mine["is_you"])

    def test_a_game_master_advancing_waits_on_the_player(self):
        """Who is asked for the move when the Game Master advances."""
        battle, _events = advance_turn(self.battle.pk)
        self.assertEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.pending_input_json["combatant_id"], self.figure.pk)

        asked = pending_payload(battle, self.actor(self.player))
        overriding = pending_payload(battle, self.actor(self.game_master))
        assert asked and overriding

        self.assertTrue(asked["is_you"])
        self.assertTrue(asked["candidates"])
        self.assertFalse(overriding["is_you"])
        self.assertEqual(overriding["player"], self.player.username)
        self.assertTrue(overriding["candidates"], "the Game Master may act for it")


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

    def test_a_player_with_no_character_is_sent_to_make_one(self):
        self.login_as(self.player)
        page = self.client.get(self.url)
        self.assertContains(
            page, escape(refusal_words().services.quick_start_no_character)
        )
        self.assertContains(page, reverse("characters:create"))
        self.assertNotContains(page, escape(words().quick_start.your_characters))
        self.assertNotContains(page, 'name="character_id"')

    def test_a_player_with_only_unready_characters_is_sent_to_finish_one(self):
        """Their characters are unfinished or dead: finish one, or create a
        new one, with a link to the ones they have."""
        create_character(self.player, name="Half", fatigue_roll=None)
        create_character(self.player, name="Fallen", is_alive=False)
        self.login_as(self.player)
        page = self.client.get(self.url)
        self.assertContains(
            page, escape(refusal_words().services.quick_start_unfinished_character)
        )
        self.assertNotContains(
            page, escape(refusal_words().services.quick_start_no_character)
        )
        self.assertContains(page, f'href="{reverse("characters:list")}"')
        self.assertContains(page, escape(words().quick_start.your_characters))
        self.assertContains(page, reverse("characters:create"))
        self.assertNotContains(page, 'name="character_id"')

    def test_no_beast_to_match_is_refused_with_the_form_kept(self):
        """Nothing in the band can fight: the reason stays on the page, the
        form with it, and nothing is left half-built."""
        character = create_character(self.player, name="Aldwin")
        Beast.objects.update(movement=0)
        self.login_as(self.player)
        response = self.client.post(self.url, {"character_id": character.pk})
        self.assertContains(
            response,
            escape(refusal_words().services.quick_start_no_beast.format(name="Aldwin")),
            status_code=400,
        )
        self.assertContains(response, 'name="character_id"', status_code=400)
        self.assertFalse(Battle.objects.exists())
        self.assertFalse(BattleDraft.objects.exists())

    def test_the_lede_names_the_ai_as_the_fight_does(self):
        self.login_as(self.player)
        page = self.client.get(self.url)
        (lede,) = re.findall(
            r'<p class="quick-start-lede">(.*?)</p>', page.content.decode(), re.DOTALL
        )
        self.assertIn(escape(words().control.ai_owner), lede)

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
        self.assertContains(
            page, escape(list_words.lede.format(ai=words().control.ai_owner))
        )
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
        for table_name, table in (("words", words()), ("refusals", refusal_words())):
            sentences = list(configured_sentences(table, table_name))
            # A walk that finds nothing would pass without checking anything.
            self.assertTrue(sentences, f"no sentences found in {table_name}")
            for path, sentence in sentences:
                with self.subTest(path=path):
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

    def test_the_setup_says_how_full_the_roster_is_and_when_it_begins(self):
        self.client.post(reverse("battle:setup-create"))
        draft = BattleDraft.objects.get()
        add_draft_entry(
            draft, self.player, kind="character", character_id=self.character.pk
        )
        add_draft_entry(draft, self.player, kind="fighter", archetype=ARCHETYPES[0])
        page = self.client.get(reverse("battle:setup", args=[draft.pk]))
        setup_words = words().battle_setup
        self.assertContains(
            page,
            f'aria-label="{escape(setup_words.capacity.format(count=2, most=MAX_COMBATANTS))}"',
        )
        self.assertContains(page, '<span class="setup-capacity-count">2</span>')
        self.assertContains(page, escape(setup_words.begins_at_once))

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
