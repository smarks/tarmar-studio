"""Every figure has one designated player, a person or the AI (#337).

Spencer's play-test of 2026-12-11 asked what "Follow the battle" meant, and
ruled out the battle-wide Who decides it followed. These pin the model that
replaced it:

* a setup roster line names who plays it (``"plays"``): the AI, whoever
  runs the battle, or a saved character's owner; each line arrives with a
  default, and the maker may choose only what :func:`offered_plays` offers
  (players held to the rules, a Game Master overriding). A player's battle
  fights another player's character as a copy and never seats its owner
  (#252 ruling 3); a Game Master's gives it to its owner by default;
* the draft compiles those into each figure's seat and mode when the battle
  is created, and ``create_battle`` refuses a player's battle that would seat
  another account;
* the battle page's panel offers each figure the viewer may change a menu of
  its two players, the person by name and the AI, with nothing battle-wide.
"""

import re

from django.urls import reverse
from django.utils.html import escape
from django.utils.text import capfirst

from battle import control
from battle.access import Actor
from battle.generation import ARCHETYPES
from battle.models import Battle, BattleCombatant, BattleDraft
from battle.refusal_words import refusal_words
from battle.services import (
    BEAST_ENTRY,
    CHARACTER_ENTRY,
    FIGHTER_ENTRY,
    OPEN_SEAT_ENTRY,
    RANDOM_BEAST_ENTRY,
    DraftPlayers,
    add_draft_entry,
    claim_seat,
    create_battle,
    default_plays,
    draft_create_kwargs,
    import_party_into_draft,
    offered_plays,
    set_draft_entry_player,
    set_seat_ready,
    start_battle,
    start_draft,
)
from battle.views import ROSTER_VERSION_FIELD, players_panel, seat_summaries
from battle.wording import words
from bestiary.models import Beast
from common.test_helpers import BaseTestCase, create_character
from parties.models import Party, PartyMembership

#: The maker in :class:`DefaultsAndChoicesTest`'s table, and another owner.
MAKER_ID = 1
OTHER_OWNER_ID = 2


class DefaultsAndChoicesTest(BaseTestCase):
    """What each line starts with, and what its maker may choose."""

    #: (kind, owner, maker is a Game Master, offered, the default first).
    CHOICES = (
        (FIGHTER_ENTRY, None, False, (control.PLAYS_AI, control.PLAYS_RUNNER)),
        (BEAST_ENTRY, None, True, (control.PLAYS_AI, control.PLAYS_RUNNER)),
        (RANDOM_BEAST_ENTRY, None, False, (control.PLAYS_AI, control.PLAYS_RUNNER)),
        # The maker's own character: its owner is the maker.
        (CHARACTER_ENTRY, MAKER_ID, False, (control.PLAYS_OWNER, control.PLAYS_AI)),
        (CHARACTER_ENTRY, MAKER_ID, True, (control.PLAYS_OWNER, control.PLAYS_AI)),
        # Another player's, in a player's battle: a copy, the AI's by
        # default or the maker's, its owner never offered (#252 ruling 3).
        (
            CHARACTER_ENTRY,
            OTHER_OWNER_ID,
            False,
            (control.PLAYS_AI, control.PLAYS_RUNNER),
        ),
        # His player's, at a Game Master's table: its owner's by default, or
        # his, or the AI's.
        (
            CHARACTER_ENTRY,
            OTHER_OWNER_ID,
            True,
            (control.PLAYS_OWNER, control.PLAYS_RUNNER, control.PLAYS_AI),
        ),
        # Whoever takes an open place plays it.
        (OPEN_SEAT_ENTRY, None, True, ()),
    )

    def test_who_may_be_named_for_each_line_and_who_is_by_default(self):
        for kind, owner_id, maker_is_dm, offered in self.CHOICES:
            facts = {
                "owner_id": owner_id,
                "maker_id": MAKER_ID,
                "maker_is_dm": maker_is_dm,
            }
            with self.subTest(kind=kind, owner=owner_id, game_master=maker_is_dm):
                self.assertEqual(offered_plays(kind, **facts), offered)
                self.assertEqual(
                    default_plays(kind, **facts), offered[0] if offered else ""
                )

    def test_a_guest_s_line_offers_what_a_player_s_does(self):
        self.assertEqual(
            offered_plays(
                FIGHTER_ENTRY, owner_id=None, maker_id=None, maker_is_dm=False
            ),
            (control.PLAYS_AI, control.PLAYS_RUNNER),
        )

    def test_a_line_that_names_nobody_reads_as_its_default(self):
        players = DraftPlayers(
            maker_id=MAKER_ID,
            maker_is_dm=False,
            owners={10: MAKER_ID, 11: OTHER_OWNER_ID},
        )
        for entry, reads in (
            ({"kind": CHARACTER_ENTRY, "character_id": 10}, control.PLAYS_OWNER),
            ({"kind": CHARACTER_ENTRY, "character_id": 11}, control.PLAYS_AI),
            ({"kind": FIGHTER_ENTRY, "archetype": ARCHETYPES[0]}, control.PLAYS_AI),
            (
                {"kind": FIGHTER_ENTRY, control.PLAYS_KEY: control.PLAYS_RUNNER},
                control.PLAYS_RUNNER,
            ),
            ({"kind": OPEN_SEAT_ENTRY}, ""),
        ):
            with self.subTest(entry=entry):
                self.assertEqual(players.plays(entry), reads)


class DraftLinePlayerTest(BaseTestCase):
    """The draft's writes of a line's player: on adding it, and after."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="lineplayer337")
        self.friend = self.create_player(username="linefriend337")
        self.game_master = self.create_dm(username="linewarden337")
        self.own = create_character(self.player, name="Ilse Varrow")
        self.borrowed = create_character(
            self.friend, name="Tamsin Reed", is_public=True
        )
        self.draft = BattleDraft.objects.create(created_by=self.player, name="Lines")

    def roster(self) -> list[dict]:
        self.draft.refresh_from_db()
        return self.draft.roster_json

    def test_a_line_is_added_with_the_player_named(self):
        add_draft_entry(
            self.draft,
            self.player,
            kind=FIGHTER_ENTRY,
            archetype=ARCHETYPES[0],
            plays=control.PLAYS_RUNNER,
        )
        add_draft_entry(
            self.draft, self.player, kind=FIGHTER_ENTRY, archetype=ARCHETYPES[0]
        )
        first, second = self.roster()
        self.assertEqual(first[control.PLAYS_KEY], control.PLAYS_RUNNER)
        # Unnamed, the line holds no key and reads as its default.
        self.assertNotIn(control.PLAYS_KEY, second)

    def test_a_player_may_not_name_another_players_character_s_owner(self):
        """Was: a player could not play it by hand. A copy writes no record,
        so the player may (#337 review); its owner is what they may not
        name, which would seat another account in their battle."""
        with self.assertRaisesMessage(
            ValueError, refusal_words().services.not_a_player_choice
        ):
            add_draft_entry(
                self.draft,
                self.player,
                kind=CHARACTER_ENTRY,
                character_id=self.borrowed.pk,
                plays=control.PLAYS_OWNER,
            )
        self.assertEqual(self.roster(), [])
        add_draft_entry(
            self.draft,
            self.player,
            kind=CHARACTER_ENTRY,
            character_id=self.borrowed.pk,
            plays=control.PLAYS_RUNNER,
        )
        self.assertEqual(self.roster()[0][control.PLAYS_KEY], control.PLAYS_RUNNER)

    def test_an_open_place_names_nobody(self):
        with self.assertRaises(ValueError):
            add_draft_entry(
                self.draft, self.player, kind=OPEN_SEAT_ENTRY, plays=control.PLAYS_AI
            )

    def test_the_maker_changes_a_lines_player(self):
        add_draft_entry(
            self.draft, self.player, kind=CHARACTER_ENTRY, character_id=self.borrowed.pk
        )
        set_draft_entry_player(
            self.draft,
            0,
            control.PLAYS_RUNNER,
            roster_version=self.draft.roster_version,
        )
        self.assertEqual(self.roster()[0][control.PLAYS_KEY], control.PLAYS_RUNNER)
        set_draft_entry_player(
            self.draft, 0, control.PLAYS_AI, roster_version=self.draft.roster_version
        )
        self.assertEqual(self.roster()[0][control.PLAYS_KEY], control.PLAYS_AI)

    def test_a_change_not_offered_is_refused_and_the_line_kept(self):
        add_draft_entry(
            self.draft, self.player, kind=CHARACTER_ENTRY, character_id=self.borrowed.pk
        )
        for plays in (control.PLAYS_OWNER, "", "everyone"):
            with self.subTest(plays=plays):
                with self.assertRaisesMessage(
                    ValueError, refusal_words().services.not_a_player_choice
                ):
                    set_draft_entry_player(
                        self.draft, 0, plays, roster_version=self.draft.roster_version
                    )
                self.assertNotIn(control.PLAYS_KEY, self.roster()[0])

    def test_a_line_the_roster_does_not_have_is_refused(self):
        with self.assertRaisesMessage(
            ValueError, refusal_words().services.no_such_muster_entry
        ):
            set_draft_entry_player(
                self.draft,
                0,
                control.PLAYS_AI,
                roster_version=self.draft.roster_version,
            )

    def test_a_game_master_may_play_his_players_character_himself(self):
        draft = BattleDraft.objects.create(created_by=self.game_master, name="Table")
        add_draft_entry(
            draft, self.game_master, kind=CHARACTER_ENTRY, character_id=self.borrowed.pk
        )
        for plays in (control.PLAYS_RUNNER, control.PLAYS_OWNER, control.PLAYS_AI):
            with self.subTest(plays=plays):
                set_draft_entry_player(
                    draft, 0, plays, roster_version=draft.roster_version
                )
                draft.refresh_from_db()
                self.assertEqual(draft.roster_json[0][control.PLAYS_KEY], plays)


class DraftCompilesEachLineTest(BaseTestCase):
    """Each line's player becomes its figure's seat and mode at the start."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm(username="compilewarden337")
        self.player = self.create_player(username="compileplayer337")
        self.his = create_character(self.game_master, name="Brand")
        self.theirs = create_character(self.player, name="Aldwin")
        self.beasts = list(Beast.objects.filter(is_generated=False).order_by("id")[:2])
        self.draft = BattleDraft.objects.create(
            created_by=self.game_master, name="Every kind", seed=7
        )
        add = self.add
        add(kind=FIGHTER_ENTRY, archetype=ARCHETYPES[0])
        add(kind=FIGHTER_ENTRY, archetype=ARCHETYPES[1], plays=control.PLAYS_RUNNER)
        add(kind=RANDOM_BEAST_ENTRY, plays=control.PLAYS_RUNNER)
        add(kind=BEAST_ENTRY, slug=self.beasts[0].slug)
        add(kind=BEAST_ENTRY, slug=self.beasts[1].slug, plays=control.PLAYS_RUNNER)
        add(kind=CHARACTER_ENTRY, character_id=self.his.pk, plays=control.PLAYS_AI)
        add(kind=CHARACTER_ENTRY, character_id=self.theirs.pk)

    def add(self, **entry) -> None:
        add_draft_entry(self.draft, self.game_master, **entry)

    def test_the_lines_compile_to_seats_and_manual_slots(self):
        kwargs = draft_create_kwargs(self.draft)
        self.assertEqual(kwargs["manual_fighter_slots"], (1,))
        # Slugs first, then random specs: the random beast is beast 2.
        self.assertEqual(kwargs["manual_beast_slots"], (1, 2))
        # His own is seated to him though the AI plays it (#252); his
        # player's, left with its owner, is seated to them and by hand.
        self.assertEqual(kwargs["seated_character_ids"], (self.his.pk, self.theirs.pk))
        self.assertEqual(kwargs["manual_character_ids"], (self.theirs.pk,))
        self.assertNotIn("control_mode", kwargs)

    def test_the_battle_begins_with_every_figure_assigned(self):
        battle = start_draft(self.draft)
        rows = battle.combatants.select_related("character", "beast")
        fighters = list(rows.filter(beast__isnull=True, is_saved_character=False))
        self.assertEqual(
            [fighter.control_mode for fighter in fighters],
            [control.AUTOMATIC, control.MANUAL],
        )
        by_slug = {row.beast.slug: row for row in rows.filter(beast__isnull=False)}
        self.assertEqual(by_slug[self.beasts[0].slug].control_mode, control.AUTOMATIC)
        self.assertEqual(by_slug[self.beasts[1].slug].control_mode, control.MANUAL)
        drawn = [
            row
            for slug, row in by_slug.items()
            if slug not in (self.beasts[0].slug, self.beasts[1].slug)
        ]
        self.assertEqual([row.control_mode for row in drawn], [control.MANUAL])
        his = rows.get(character=self.his)
        self.assertEqual(
            (his.player, his.control_mode), (self.game_master, control.AUTOMATIC)
        )
        theirs = rows.get(character=self.theirs)
        self.assertEqual(
            (theirs.player, theirs.control_mode), (self.player, control.MANUAL)
        )


class NobodySeatsAnotherAccountTest(BaseTestCase):
    """``create_battle``'s own guard, whatever the caller: a player's battle
    seats nobody else in a character (#252 ruling 3, the #337 review)."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="guardplayer337")
        self.friend = self.create_player(username="guardfriend337")
        self.borrowed = create_character(self.friend, name="Tamsin", is_public=True)

    def build(self, user, **seating):
        return create_battle(
            user,
            name="Guarded",
            count=1,
            seed=5,
            character_ids=(self.borrowed.pk,),
            **seating,
        )

    def test_a_player_may_not_seat_another_players_character_s_owner(self):
        """Was: a player could seat the owner, and the battle then waited on
        an account the player could not act for."""
        for seating in (
            {"seated_character_ids": (self.borrowed.pk,)},
            {
                "seated_character_ids": (self.borrowed.pk,),
                "manual_character_ids": (self.borrowed.pk,),
            },
        ):
            with self.subTest(seating=seating):
                with self.assertRaisesMessage(
                    ValueError, refusal_words().services.not_yours_to_seat
                ):
                    self.build(self.player, **seating)

    def test_a_player_plays_the_copy_by_hand_and_a_game_master_seats_its_owner(
        self,
    ):
        """Was: a player could not play it by hand. A copy writes no record,
        so they may; seating its owner is a Game Master's."""
        copy = self.build(
            self.player, manual_character_ids=(self.borrowed.pk,)
        ).combatants.get(character=self.borrowed)
        self.assertIsNone(copy.player)
        self.assertFalse(copy.is_saved_character)
        self.assertEqual(copy.control_mode, control.MANUAL)
        game_master = self.create_dm(username="guardwarden337")
        seated = self.build(
            game_master,
            seated_character_ids=(self.borrowed.pk,),
            manual_character_ids=(self.borrowed.pk,),
        ).combatants.get(character=self.borrowed)
        self.assertEqual(seated.player, self.friend)
        self.assertEqual(seated.control_mode, control.MANUAL)


class ThePlayersBattleNeverStallsOnAnotherAccountTest(BaseTestCase):
    """The review's probe: a player's setup with another player's public
    character, every line left as it came, and then a party import of the
    same kind. Nobody else is seated, and the maker can act for every
    figure, so the battle never waits on someone they cannot reach."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="probeplayer337")
        self.friend = self.create_player(username="probefriend337")
        self.own = create_character(self.player, name="Ilse Varrow")
        self.borrowed = create_character(self.friend, name="Tamsin", is_public=True)

    def started(self, draft: BattleDraft):
        battle = start_draft(draft)
        figure = battle.combatants.get(character=self.borrowed)
        return battle, figure

    def assert_the_maker_runs_it(self, battle, figure) -> None:
        self.assertIsNone(figure.player)
        self.assertEqual(figure.control_mode, control.AUTOMATIC)
        self.assertFalse(
            battle.combatants.exclude(player__isnull=True)
            .exclude(player=self.player)
            .exists(),
            "nobody but the maker is seated",
        )
        self.login_as(self.player)
        for mode in (control.MANUAL, control.AUTOMATIC):
            with self.subTest(mode=mode):
                response = self.client.post(
                    reverse("battle:combatant-control", args=[battle.pk, figure.pk]),
                    {"control_mode": mode},
                )
                self.assertRedirects(
                    response, reverse("battle:detail", args=[battle.pk])
                )

    def test_the_setup_s_defaults_give_the_copy_to_the_ai(self):
        draft = BattleDraft.objects.create(created_by=self.player, name="Probe", seed=3)
        add_draft_entry(
            draft, self.player, kind=CHARACTER_ENTRY, character_id=self.own.pk
        )
        add_draft_entry(
            draft, self.player, kind=CHARACTER_ENTRY, character_id=self.borrowed.pk
        )
        self.assert_the_maker_runs_it(*self.started(draft))

    def test_a_party_import_goes_through_the_same_default(self):
        party = Party.objects.create(name="The Company", owner=self.friend)
        PartyMembership.objects.create(party=party, character=self.borrowed)
        draft = BattleDraft.objects.create(
            created_by=self.player, name="Import", seed=3
        )
        add_draft_entry(
            draft, self.player, kind=CHARACTER_ENTRY, character_id=self.own.pk
        )
        import_party_into_draft(draft, self.player, party.pk)
        self.assertEqual(
            draft_create_kwargs(draft)["seated_character_ids"], (self.own.pk,)
        )
        self.assert_the_maker_runs_it(*self.started(draft))

    def test_a_game_master_s_import_gives_his_players_theirs(self):
        game_master = self.create_dm(username="probewarden337")
        party = Party.objects.create(name="The Table", owner=self.friend)
        PartyMembership.objects.create(party=party, character=self.borrowed)
        draft = BattleDraft.objects.create(created_by=game_master, name="Table", seed=3)
        add_draft_entry(draft, game_master, kind=FIGHTER_ENTRY, archetype=ARCHETYPES[0])
        import_party_into_draft(draft, game_master, party.pk)
        _battle, figure = self.started(draft)
        self.assertEqual(figure.player, self.friend)
        self.assertEqual(figure.control_mode, control.MANUAL)


class SetupEntryPlayerViewTest(BaseTestCase):
    """The setup's endpoint for a line's player: the draft's maker only."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="viewplayer337")
        self.draft = BattleDraft.objects.create(created_by=self.player, name="Lines")
        add_draft_entry(
            self.draft, self.player, kind=FIGHTER_ENTRY, archetype=ARCHETYPES[0]
        )
        self.url = reverse("battle:setup-entry-player", args=[self.draft.pk])

    def line_zero(self, plays: str) -> dict[str, str]:
        """The form's post naming the first line, at the roster's version."""
        return {
            "index": "0",
            ROSTER_VERSION_FIELD: str(self.draft.roster_version),
            control.PLAYS_KEY: plays,
        }

    def test_the_maker_names_a_lines_player(self):
        self.login_as(self.player)
        response = self.client.post(self.url, self.line_zero(control.PLAYS_RUNNER))
        self.assertRedirects(response, reverse("battle:setup", args=[self.draft.pk]))
        self.draft.refresh_from_db()
        self.assertEqual(
            self.draft.roster_json[0][control.PLAYS_KEY], control.PLAYS_RUNNER
        )

    def test_a_choice_not_offered_is_refused_on_the_page(self):
        self.login_as(self.player)
        response = self.client.post(self.url, self.line_zero(control.PLAYS_OWNER))
        self.assertContains(
            response,
            escape(refusal_words().services.not_a_player_choice),
            status_code=400,
        )

    def test_a_line_named_by_no_number_is_refused(self):
        self.login_as(self.player)
        response = self.client.post(
            self.url, {**self.line_zero(control.PLAYS_AI), "index": "first"}
        )
        self.assertContains(
            response,
            escape(refusal_words().views.numeric_entry_index),
            status_code=400,
        )

    def test_nobody_else_reaches_the_draft(self):
        for user in (
            self.create_player(username="viewstranger337"),
            self.create_dm(username="viewwarden337"),
        ):
            with self.subTest(user=user.username):
                self.login_as(user)
                response = self.client.post(
                    self.url, self.line_zero(control.PLAYS_RUNNER)
                )
                self.assertEqual(response.status_code, 404)
        self.draft.refresh_from_db()
        self.assertNotIn(control.PLAYS_KEY, self.draft.roster_json[0])


class BattlePagePlayersPanelTest(BaseTestCase):
    """The battle page's panel: each figure the viewer may change, a menu of
    the person by name and the AI, and nothing battle-wide (#337)."""

    def setUp(self):
        super().setUp()
        self.maker = self.create_player(username="panelmaker337")
        self.holder = self.create_user(username="panelholder337")
        self.game_master = self.create_dm(username="panelwarden337")
        battle = create_battle(
            self.maker, name="Panel", count=2, seed=11, player_seats=1
        )
        seat = battle.combatants.get(is_open_seat=True)
        self.seat = claim_seat(battle.pk, seat.pk, self.holder, archetype="archer")
        set_seat_ready(battle.pk, self.seat.pk, self.holder, ready=True)
        self.battle = start_battle(battle.pk)
        self.fighters = list(self.battle.combatants.filter(is_open_seat=False))

    def panel(self, user) -> dict:
        actor = Actor.for_user_or_guest(user, "")
        return players_panel(seat_summaries(self.battle, actor))

    def test_the_maker_is_offered_their_own_figures_named_as_you(self):
        panel = self.panel(self.maker)
        rows = {row["combatant_id"]: row for row in panel["player_rows"]}
        self.assertEqual(set(rows), {fighter.pk for fighter in self.fighters})
        you = capfirst(words().control.you)
        self.assertEqual({row["person_option"] for row in rows.values()}, {you})
        self.assertEqual(panel["ai_option"], capfirst(words().control.ai_owner))

    def test_a_game_master_reads_each_figures_person_by_name(self):
        rows = {
            row["combatant_id"]: row
            for row in self.panel(self.game_master)["player_rows"]
        }
        self.assertEqual(rows[self.seat.pk]["person_option"], self.holder.username)
        self.assertEqual(
            rows[self.fighters[0].pk]["person_option"], self.maker.username
        )

    def test_the_lede_counts_who_waits_for_a_person(self):
        said = words().control
        self.assertEqual(
            self.panel(self.maker)["players_lede"],
            said.waiting_count.format(count=1, total=3),
        )
        # With nobody waiting, it says the Advance button plays straight on.
        self.battle.combatants.update(control_mode=control.AUTOMATIC)
        self.assertEqual(
            self.panel(self.maker)["players_lede"],
            said.nothing_waits.format(advance=said.advance_turn),
        )

    def test_the_page_draws_each_menu_and_nothing_battle_wide(self):
        self.login_as(self.maker)
        page = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        said = words().control
        self.assertContains(page, escape(said.players_heading))
        for fighter in self.fighters:
            with self.subTest(figure=fighter.display_name):
                self.assertContains(
                    page,
                    reverse(
                        "battle:combatant-control", args=[self.battle.pk, fighter.pk]
                    ),
                )
                self.assertContains(
                    page, escape(said.who_plays.format(name=fighter.display_name))
                )
        # The held seat is its holder's, so the maker gets no menu for it.
        self.assertNotContains(
            page,
            reverse("battle:combatant-control", args=[self.battle.pk, self.seat.pk]),
        )
        self.assertContains(
            page, f'<option value="{control.AUTOMATIC}" selected>', count=2
        )
        self.assertContains(page, f'<option value="{control.MANUAL}" >', count=2)
        for gone in ("Follow the battle", "Who decides", "apply_to_all"):
            self.assertNotContains(page, gone)
        # Each Set button has a name of its own for a screen reader, which
        # begins with the button's words.
        for fighter in self.fighters:
            with self.subTest(button=fighter.display_name):
                self.assertContains(
                    page,
                    f'aria-label="{escape(said.set_who_plays.format(name=fighter.display_name))}"',
                )
        self.assertTrue(said.set_who_plays.startswith(said.set_player))

    def test_a_row_the_old_release_wrote_reads_its_battles_mode(self):
        """While blue and green run side by side (#337 review), the old
        release may write a row that follows its battle; it reads as the
        battle's mode, and the menu marks that player."""
        Battle.objects.filter(pk=self.battle.pk).update(control_mode=control.MANUAL)
        follows = self.fighters[0]
        BattleCombatant.objects.filter(pk=follows.pk).update(control_mode="")
        self.battle.refresh_from_db()
        follows.refresh_from_db()
        self.assertEqual(control.effective_mode(self.battle, follows), control.MANUAL)
        self.assertTrue(control.is_manual(self.battle, follows))
        rows = {
            row["combatant_id"]: row for row in self.panel(self.maker)["player_rows"]
        }
        self.assertTrue(rows[follows.pk]["is_manual"])
        self.assertEqual(rows[follows.pk]["control_mode"], control.MANUAL)
        self.login_as(self.maker)
        page = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        row = re.search(
            rf'<li class="control-combatant" data-combatant="{follows.pk}">.*?</li>',
            page.content.decode(),
            re.DOTALL,
        )
        assert row is not None
        self.assertIn(f'<option value="{control.MANUAL}" selected>', row.group(0))
        self.assertIn(f'<option value="{control.AUTOMATIC}" >', row.group(0))


class MyFiguresPanelTest(BaseTestCase):
    """A seated player's own panel: its heading and (?) from configuration."""

    def setUp(self):
        super().setUp()
        maker = self.create_player(username="minemaker337")
        self.holder = self.create_user(username="mineholder337")
        battle = create_battle(maker, name="Mine", count=1, seed=11, player_seats=1)
        seat = battle.combatants.get(is_open_seat=True)
        seat = claim_seat(battle.pk, seat.pk, self.holder, archetype="archer")
        set_seat_ready(battle.pk, seat.pk, self.holder, ready=True)
        self.battle = start_battle(battle.pk)
        self.seat = seat

    def test_the_heading_and_its_help_are_configured(self):
        said = words().control
        self.login_as(self.holder)
        page = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertContains(page, 'id="battle-my-control"')
        self.assertContains(page, escape(said.my_figure_heading))
        self.assertContains(page, 'data-help="my_figures"')
        self.assertContains(page, escape(said.my_figures_help.format(ai=said.ai_owner)))
        self.assertContains(
            page,
            f'aria-label="{escape(said.set_who_plays.format(name=self.seat.display_name))}"',
        )
