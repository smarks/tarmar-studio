"""A battle built through the setup seats its maker in their own characters (#252).

The full setup put the maker's own characters on the roster unseated, so
``battle.access.plays`` answered for them through ``commands_foes``, which is
true for any Game Master account: a Game Master opening a player's battle
read "Manual — played by you" on the player's card. The quick start's fix
(#237) seated the character through ``create_battle``, which also forced the
figure to be played by hand, so it could not be reused where the maker picks
the battle's mode.

Spencer's ruling of 2026-12-08:

1. The maker's own characters in a setup are seated to the maker.
2. The battle keeps the control mode the maker chose. A seat no longer
   forces hand-play, so a held seat that follows the battle is a valid state.
3. Other people's characters in the setup stay unseated until their owner
   joins.

#337 (Spencer's play-test of 2026-12-11) moved who plays a figure from the
battle onto each roster line, so point 2 is each line's choice now. Point 1
stands whoever plays the maker's own. Point 3 stands in a player's battle:
another player's character is fought there only as a copy, nobody is
seated in it, and its line offers only the AI or the maker, never the owner
(``create_battle`` refuses a player's battle that would seat another
account). In a Game Master's battle the coordinator's ruling of 2026-12-13
gives his player's character to its owner by default, which seats the owner
when the battle starts; he may give it to the AI, or play it himself,
instead, and either leaves it unseated. That default is a reading of #337
over point 3's words for a Game Master's table, and is Spencer's to confirm.
"""

from importlib import import_module

from django.apps import apps as installed_apps
from django.urls import reverse

from battle import control
from battle.access import Actor, decides_for, plays
from battle.generation import ARCHETYPES
from battle.models import Battle, BattleCombatant, BattleDraft
from battle.persistence import TARMAR_PROFILE
from battle.refusal_words import refusal_words
from battle.services import (
    add_draft_entry,
    advance_turn,
    claim_seat,
    create_battle,
    draft_create_kwargs,
    manual_controllers,
    quick_start,
    start_draft,
)
from battle.views import seat_summaries
from battle.wording import words
from common.test_helpers import BaseTestCase, create_character
from gm.fight import start_fight
from gm.models import GMSession

MIGRATION = import_module("battle.migrations.0022_setup_seats_its_maker")


def actor(user) -> Actor:
    """The signed-in ``user`` as an :class:`Actor`."""
    return Actor.for_user_or_guest(user, "")


def card(battle: Battle, user, combatant: BattleCombatant) -> dict:
    """``combatant``'s seat summary as ``user`` is sent it."""
    (summary,) = [
        summary
        for summary in seat_summaries(battle, actor(user))
        if summary["combatant_id"] == combatant.pk
    ]
    return summary


class SeatAndModeAreSeparateTest(BaseTestCase):
    """``create_battle`` seats a figure and sets it to hand-play separately."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="seatsplit252")
        self.character = create_character(self.player, name="Ilse Varrow")

    def figure(self, **seating) -> BattleCombatant:
        """The character's figure in a battle built with ``seating``."""
        battle = create_battle(
            self.player,
            name="Split",
            count=1,
            character_ids=(self.character.pk,),
            **seating,
        )
        return battle.combatants.get(character=self.character)

    def test_a_seat_alone_is_the_ais_to_play(self):
        """Was: a seat alone followed the battle. It is the AI's (#337)."""
        figure = self.figure(seated_character_ids=(self.character.pk,))
        self.assertEqual(figure.player, self.player)
        self.assertEqual(figure.control_mode, control.AUTOMATIC)

    def test_hand_play_alone_seats_nobody(self):
        figure = self.figure(manual_character_ids=(self.character.pk,))
        self.assertIsNone(figure.player)
        self.assertEqual(figure.control_mode, control.MANUAL)

    def test_both_together_are_the_quick_start_s_seat(self):
        figure = self.figure(
            seated_character_ids=(self.character.pk,),
            manual_character_ids=(self.character.pk,),
        )
        self.assertEqual(figure.player, self.player)
        self.assertEqual(figure.control_mode, control.MANUAL)

    def test_neither_leaves_the_figure_unseated_and_the_ais(self):
        """Was: neither left it unseated and following the battle."""
        figure = self.figure()
        self.assertIsNone(figure.player)
        self.assertEqual(figure.control_mode, control.AUTOMATIC)

    def test_a_hand_played_character_must_be_on_the_roster(self):
        other = create_character(self.player, name="Elsewhere")
        with self.assertRaises(ValueError):
            create_battle(
                self.player,
                name="Odd",
                count=1,
                character_ids=(self.character.pk,),
                manual_character_ids=(other.pk,),
            )

    def test_the_quick_start_still_seats_and_hand_plays_its_character(self):
        """#237 as it was: the seat and hand-play, both, now each asked for."""
        battle = quick_start(
            self.player, character_id=self.character.pk, rules_profile=TARMAR_PROFILE
        )
        figure = battle.combatants.get(character=self.character)
        self.assertEqual(figure.player, self.player)
        self.assertEqual(figure.control_mode, control.MANUAL)


class PlayerSetupSeatsTheMakerTest(BaseTestCase):
    """A player's setup with their own character and another owner's."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="setupmaker252")
        self.other_owner = self.create_player(username="setupother252")
        self.game_master = self.create_dm(username="setupmaster252")
        self.own = create_character(self.player, name="Ilse Varrow")
        self.borrowed = create_character(
            self.other_owner, name="Tamsin Reed", is_public=True
        )

    def built(self, own_plays: str, borrowed_plays: str = "") -> Battle:
        """The two characters' battle, each line's player as named (#337);
        an empty name leaves the line's default."""
        draft = BattleDraft.objects.create(
            created_by=self.player, name="Two owners", seed=5
        )
        add_draft_entry(
            draft,
            self.player,
            kind="character",
            character_id=self.own.pk,
            plays=own_plays,
        )
        add_draft_entry(
            draft,
            self.player,
            kind="character",
            character_id=self.borrowed.pk,
            plays=borrowed_plays,
        )
        return start_draft(draft)

    def figures(self, battle: Battle) -> tuple[BattleCombatant, BattleCombatant]:
        rows = battle.combatants.select_related("player")
        return rows.get(character=self.own), rows.get(character=self.borrowed)

    def test_the_draft_compiles_each_line_s_player(self):
        """Was: only the maker's own was seated and nobody was played by
        hand. Each line's player compiles now (#337): the maker's own, left
        with its owner, is seated and played by hand; the other owner's,
        given to the AI, is neither."""
        draft = BattleDraft.objects.create(created_by=self.player, name="Compile")
        add_draft_entry(
            draft,
            self.player,
            kind="character",
            character_id=self.borrowed.pk,
            plays=control.PLAYS_AI,
        )
        add_draft_entry(draft, self.player, kind="character", character_id=self.own.pk)
        kwargs = draft_create_kwargs(draft)
        self.assertEqual(kwargs["character_ids"], (self.borrowed.pk, self.own.pk))
        self.assertEqual(kwargs["seated_character_ids"], (self.own.pk,))
        self.assertEqual(kwargs["manual_character_ids"], (self.own.pk,))

    def test_a_guest_s_draft_seats_nobody(self):
        draft = BattleDraft.objects.create(guest_key="guest-252", name="Guest")
        add_draft_entry(draft, None, kind="fighter", archetype=ARCHETYPES[0])
        self.assertEqual(draft_create_kwargs(draft)["seated_character_ids"], ())

    def test_the_maker_sits_in_their_own_and_the_mode_is_theirs(self):
        """The maker sits in their own whoever plays it; the line's player
        is the figure's mode (#337, was the battle's)."""
        for line_player, mode in (
            (control.PLAYS_AI, control.AUTOMATIC),
            (control.PLAYS_OWNER, control.MANUAL),
        ):
            with self.subTest(plays=line_player):
                battle = self.built(line_player)
                own, borrowed = self.figures(battle)
                self.assertEqual(own.player, self.player)
                self.assertEqual(own.control_mode, mode)
                self.assertIsNone(borrowed.player)
                self.assertEqual(borrowed.control_mode, control.AUTOMATIC)

    def test_the_seat_rules_answer_for_the_maker_s_own(self):
        """The player plays it; a Game Master may act for it but does not."""
        battle = self.built(control.PLAYS_AI)
        own, borrowed = self.figures(battle)
        for user, plays_it, acts_for in (
            (self.player, True, True),
            (self.game_master, False, True),
            (self.other_owner, False, False),
        ):
            with self.subTest(user=user.username):
                self.assertEqual(plays(actor(user), battle, own), plays_it)
                self.assertEqual(decides_for(actor(user), battle, own), acts_for)
        # The other owner's character, given to the AI, is unseated: whoever
        # runs the battle would play it by hand, and its owner does not.
        self.assertTrue(plays(actor(self.player), battle, borrowed))
        self.assertFalse(plays(actor(self.other_owner), battle, borrowed))

    def test_an_automatic_battle_names_the_maker_on_a_game_master_s_card(self):
        said = words().control
        battle = self.built(control.PLAYS_AI)
        own, borrowed = self.figures(battle)

        theirs = card(battle, self.game_master, own)
        self.assertFalse(theirs["you_decide"])
        self.assertFalse(theirs["is_you"])
        self.assertEqual(theirs["player"], self.player.username)
        self.assertEqual(
            theirs["control_line"],
            said.automatic_seated_line.format(
                ai=said.ai_owner, holder=self.player.username
            ),
        )

        mine = card(battle, self.player, own)
        self.assertTrue(mine["is_you"])
        self.assertEqual(
            mine["own_control_line"],
            said.automatic_seated_line.format(ai=said.ai_owner, holder=said.you),
        )

        unseated = card(battle, self.game_master, borrowed)
        self.assertEqual(unseated["player"], "")
        self.assertEqual(
            unseated["control_line"], said.automatic_line.format(ai=said.ai_owner)
        )

    def test_a_manual_battle_names_the_maker_on_a_game_master_s_card(self):
        said = words().control
        battle = self.built(control.PLAYS_OWNER)
        own, _borrowed = self.figures(battle)

        theirs = card(battle, self.game_master, own)
        self.assertFalse(theirs["you_decide"])
        self.assertEqual(
            theirs["control_line"],
            said.manual_line.format(owner=self.player.username),
        )
        mine = card(battle, self.player, own)
        self.assertTrue(mine["you_decide"])
        self.assertEqual(
            mine["own_control_line"], said.manual_line.format(owner=said.you)
        )

    def test_a_seat_given_to_the_ai_is_played_by_the_ai(self):
        """Was: a seat under an automatic battle was still the AI's."""
        battle = self.built(control.PLAYS_AI)
        self.assertEqual(manual_controllers(battle), {})
        battle, _events = advance_turn(battle.pk)
        self.assertNotEqual(battle.status, Battle.STATUS_AWAITING)
        self.assertEqual(battle.turn_number, 1)

    def test_another_player_s_character_is_never_seated_here(self):
        """Was: each line left with its owner waited on that owner, so the
        player's battle seated the other owner and stalled on an account the
        player could not act for (Opuslark's review). Point 3 holds in a
        player's battle: the other owner's character arrives with the AI, its
        owner is not offered, and the player may play the copy by hand."""
        own, borrowed = self.figures(self.built(control.PLAYS_OWNER))
        self.assertIsNone(borrowed.player)
        self.assertEqual(borrowed.control_mode, control.AUTOMATIC)

        draft = BattleDraft.objects.create(created_by=self.player, name="Refused")
        with self.assertRaisesMessage(
            ValueError, refusal_words().services.not_a_player_choice
        ):
            add_draft_entry(
                draft,
                self.player,
                kind="character",
                character_id=self.borrowed.pk,
                plays=control.PLAYS_OWNER,
            )

        battle = self.built(control.PLAYS_OWNER, control.PLAYS_RUNNER)
        own, borrowed = self.figures(battle)
        self.assertIsNone(borrowed.player)
        self.assertEqual(borrowed.control_mode, control.MANUAL)
        self.assertFalse(borrowed.is_saved_character, "a copy, writing no record")
        self.assertEqual(
            manual_controllers(battle),
            {own.pk: self.player.username, borrowed.pk: self.player.username},
        )


class GeneratedFightersStayUnseatedTest(BaseTestCase):
    """A generated fighter is saved as a character of the maker's, and is
    still nobody's seat: only a character picked onto the roster is."""

    def test_the_setup_seats_the_picked_character_and_not_the_fighter(self):
        player = self.create_player(username="setupfighter252")
        own = create_character(player, name="Ilse Varrow")
        draft = BattleDraft.objects.create(created_by=player, name="With a fighter")
        add_draft_entry(draft, player, kind="character", character_id=own.pk)
        add_draft_entry(draft, player, kind="fighter", archetype=ARCHETYPES[0])
        battle = start_draft(draft)
        fighter = battle.combatants.get(is_saved_character=False)
        assert fighter.character is not None
        self.assertEqual(fighter.character.user, player, "saved as the maker's")
        self.assertIsNone(fighter.player)
        self.assertEqual(battle.combatants.get(character=own).player, player)


class GameMasterSetupSeatsOnlyHisOwnTest(BaseTestCase):
    """A Game Master's table: his own seated to him (point 1); his player's
    to its owner by default, or unseated if he gives it to the AI or plays it
    himself (the coordinator's reading of #337 over point 3, see above)."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm(username="setupwarden252")
        self.player = self.create_player(username="setupplayer252")
        self.his = create_character(self.game_master, name="Brand")
        self.theirs = create_character(self.player, name="Aldwin")

    def built(self, theirs_plays: str = "") -> Battle:
        """His table: his character and his player's, the player's line as named."""
        draft = BattleDraft.objects.create(created_by=self.game_master, name="Table")
        add_draft_entry(
            draft, self.game_master, kind="character", character_id=self.his.pk
        )
        add_draft_entry(
            draft,
            self.game_master,
            kind="character",
            character_id=self.theirs.pk,
            plays=theirs_plays,
        )
        return start_draft(draft)

    def test_his_own_is_seated_and_his_player_s_goes_to_its_owner(self):
        """Was: his player's was left unseated until its owner joined (point
        3). Left with its owner, the default a Game Master's table gives it
        under #337, it seats the owner, who plays it by hand."""
        battle = self.built()
        self.assertEqual(
            battle.combatants.get(character=self.his).player, self.game_master
        )
        theirs = battle.combatants.get(character=self.theirs)
        self.assertEqual(theirs.player, self.player)
        self.assertEqual(theirs.control_mode, control.MANUAL)

    def test_he_may_play_his_player_s_by_hand_or_give_it_to_the_ai(self):
        """The Game Master's override (#337): either leaves his player's
        character unseated, as point 3 has it."""
        for line_player, mode in (
            (control.PLAYS_RUNNER, control.MANUAL),
            (control.PLAYS_AI, control.AUTOMATIC),
        ):
            with self.subTest(plays=line_player):
                theirs = self.built(line_player).combatants.get(character=self.theirs)
                self.assertIsNone(theirs.player)
                self.assertEqual(theirs.control_mode, mode)


class LobbyWithTheMakersCharacterTest(BaseTestCase):
    """A setup with open seats is a lobby; the maker's own figure is on its
    roster, not in its queue of seats."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="lobbymaker252")
        self.own = create_character(self.player, name="Ilse Varrow")
        draft = BattleDraft.objects.create(created_by=self.player, name="Lobby")
        add_draft_entry(draft, self.player, kind="character", character_id=self.own.pk)
        add_draft_entry(draft, self.player, kind="open_seat")
        self.battle = start_draft(draft)
        self.open_seat = self.battle.combatants.get(is_open_seat=True)

    def test_the_maker_sits_in_their_own_character(self):
        self.assertEqual(self.battle.status, Battle.STATUS_LOBBY)
        self.assertEqual(
            self.battle.combatants.get(character=self.own).player, self.player
        )

    def test_the_maker_may_still_claim_an_open_seat(self):
        seat = claim_seat(
            self.battle.pk, self.open_seat.pk, self.player, archetype=ARCHETYPES[0]
        )
        self.assertEqual(seat.player, self.player)

    def test_the_maker_may_not_mark_their_roster_figure_ready(self):
        """Ready belongs to a lobby seat; the roster figure is not in the
        queue to start, so a post for it is refused."""
        roster_figure = self.battle.combatants.get(character=self.own)
        self.login_as(self.player)
        response = self.client.post(
            reverse("battle:seat-ready", args=[self.battle.pk, roster_figure.pk]),
            {"ready": "true"},
        )
        self.assertContains(
            response, refusal_words().services.not_your_seat, status_code=400
        )
        roster_figure.refresh_from_db()
        self.assertFalse(roster_figure.is_ready)

    def test_the_lobby_still_offers_the_maker_a_seat_and_no_ready_for_the_roster(
        self,
    ):
        self.login_as(self.player)
        response = self.client.get(reverse("battle:detail", args=[self.battle.pk]))
        self.assertContains(response, words().lobby.take_place)
        roster_figure = self.battle.combatants.get(character=self.own)
        self.assertNotContains(
            response,
            reverse("battle:seat-ready", args=[self.battle.pk, roster_figure.pk]),
        )


class SeatMakersMigrationTest(BaseTestCase):
    """The data migration seats the maker in battles built before the fix."""

    def setUp(self):
        super().setUp()
        self.player = self.create_player(username="oldsetup252")
        self.other_owner = self.create_player(username="oldother252")
        self.own = create_character(self.player, name="Ilse Varrow")
        self.borrowed = create_character(
            self.other_owner, name="Tamsin Reed", is_public=True
        )

    def built_before_the_fix(self, **changes) -> Battle:
        """A setup battle as the code before #252 left it: nobody seated."""
        battle = create_battle(
            self.player,
            name="Before",
            count=0,
            character_ids=(self.own.pk, self.borrowed.pk),
        )
        if changes:
            Battle.objects.filter(pk=battle.pk).update(**changes)
        return battle

    def test_the_maker_s_own_character_is_seated_and_keeps_its_mode(self):
        battle = self.built_before_the_fix()
        BattleCombatant.objects.filter(battle=battle, character=self.own).update(
            control_mode=control.AUTOMATIC
        )

        MIGRATION.seat_makers(installed_apps, None)

        own = battle.combatants.get(character=self.own)
        self.assertEqual(own.player, self.player)
        self.assertEqual(own.control_mode, control.AUTOMATIC)
        self.assertIsNone(battle.combatants.get(character=self.borrowed).player)

    def test_a_generated_fighter_of_the_maker_s_stays_unseated(self):
        """The setup saves each generated fighter as a Character owned by the
        maker; it is no seat of theirs, on either side."""
        battle = create_battle(
            self.player,
            name="Before",
            count=2,
            character_ids=(self.own.pk,),
        )
        fighters = battle.combatants.filter(is_saved_character=False)
        self.assertEqual(fighters.count(), 2)
        for fighter in fighters:
            assert fighter.character is not None
            self.assertEqual(fighter.character.user, self.player)

        MIGRATION.seat_makers(installed_apps, None)

        self.assertEqual(battle.combatants.get(character=self.own).player, self.player)
        for fighter in fighters.all():
            with self.subTest(fighter=fighter.display_name):
                self.assertIsNone(fighter.player)

    def test_finished_battles_and_session_fights_are_left(self):
        finished = self.built_before_the_fix(status=Battle.STATUS_FINISHED)
        # A Game Master's typed foes are built as named; no model is asked.
        game_master = self.create_dm(username="oldwarden252")
        his = create_character(game_master, name="Brand")
        session = GMSession.objects.create(name="The Wolf Road", user=game_master)
        session.characters.add(his)
        fight = start_fight(session, foes_text="a gray wolf", seed=3).battle
        # A session fight seats its party itself (#853); one emptied by hand
        # is the session's business, not this migration's.
        BattleCombatant.objects.filter(battle=fight).update(player=None)

        MIGRATION.seat_makers(installed_apps, None)

        self.assertIsNone(finished.combatants.get(character=self.own).player)
        self.assertIsNone(fight.combatants.get(character=his).player)
