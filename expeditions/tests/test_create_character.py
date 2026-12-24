"""The party panel's one-press "Create a character" (issue #427, 2026-12-23).

Spencer: "The Create a Character button should automatically generate a
random character and put it in the party." One press rolls a character with
the battle generator, an archetype drawn with the site's dice, the Game
Master's own and unprefixed; seats it in the party; and logs it. Undo takes it
out and retires it, asking first.
"""

from __future__ import annotations

from django.core.exceptions import PermissionDenied

from battle.generation import ARCHETYPES
from characters.models import Character
from common.rolling import pinned_dice
from expeditions import combat, services, undo
from expeditions.combat import figure_ref, member_ref
from expeditions.encounters import PAYLOAD_ROLLS, PERSON_NAME_PURPOSE
from expeditions.models import KIND_CHARACTER_CREATED, KIND_UNDONE, Seat
from expeditions.new_character import (
    ARCHETYPE_PURPOSE,
    PAYLOAD_ARCHETYPE,
    PAYLOAD_NAME,
    create_character,
)
from expeditions.services import PAYLOAD_CHARACTER, ExpeditionRefusal
from expeditions.views import PANEL_PARTY, PARTY_CHANGE_PANELS
from expeditions.wording import words
from parties.models import Party, PartyMembership

from .helpers import ExpeditionTestCase

#: A seed the made character's dice are pinned to, so a run is repeatable.
A_SEED = 4271


class CreateCharacterTestCase(ExpeditionTestCase):
    def make(self, actor=None):
        with pinned_dice(A_SEED):
            return create_character(self.expedition.pk, actor or self.game_master)

    def made(self, event) -> Character:
        return Character.objects.get(pk=event.payload[PAYLOAD_CHARACTER])

    def undo(self):
        """Undo the line the page would say Undo takes back."""
        offered, _why = undo.next_undo(self.expedition)
        assert offered is not None
        return undo.undo(self.expedition.pk, self.game_master, offered.sequence)


class OnePressTest(CreateCharacterTestCase):
    def test_one_press_makes_the_game_master_s_character_and_seats_it(self):
        characters_before = Character.objects.count()

        event = self.make()

        character = self.made(event)
        self.assertEqual(Character.objects.count(), characters_before + 1)
        self.assertEqual(character.user, self.game_master)
        self.assertFalse(character.is_deleted)
        self.assertFalse(character.is_played)
        # A real, finished character: its pools are known.
        self.assertIsNotNone(character.fatigue_roll)
        self.assertIsNotNone(character.pools())
        # No battle's or expedition's name in front of it.
        self.assertFalse(character.name.startswith(self.expedition.name))
        self.assertEqual(character.name, character.name.strip())
        membership = PartyMembership.objects.get(party=self.party, character=character)
        self.assertEqual(membership.added_by, self.game_master)
        # The two who were there are there still.
        self.assertEqual(
            set(self.party.memberships.values_list("character_id", flat=True)),
            {self.kael.pk, self.mira.pk, character.pk},
        )

    def test_the_line_names_the_character_and_its_archetype_and_keeps_every_die(self):
        event = self.make()
        character = self.made(event)
        archetype = event.payload[PAYLOAD_ARCHETYPE]
        self.assertEqual(event.kind, KIND_CHARACTER_CREATED)
        self.assertTrue(event.undoable)
        self.assertEqual(event.created_by, self.game_master)
        self.assertEqual(
            event.message,
            words().create_character.character_created.format(
                name=character.name, archetype=archetype
            ),
        )
        self.assertEqual(event.payload[PAYLOAD_NAME], character.name)
        rolls = event.payload[PAYLOAD_ROLLS]
        # The archetype is the site's die, one face for each, and the die
        # that came up is the archetype taken.
        (drawn,) = [roll for roll in rolls if roll["purpose"] == ARCHETYPE_PURPOSE]
        self.assertEqual(drawn["specification"], f"1d{len(ARCHETYPES)}")
        self.assertEqual(archetype, ARCHETYPES[drawn["total"] - 1])
        # The name and the attributes are the same dice's.
        purposes = {roll["purpose"] for roll in rolls}
        self.assertIn(PERSON_NAME_PURPOSE, purposes)
        self.assertGreater(len(purposes - {ARCHETYPE_PURPOSE, PERSON_NAME_PURPOSE}), 0)

    def test_every_archetype_can_be_drawn(self):
        drawn = set()
        for seed in range(60):
            with pinned_dice(seed):
                event = create_character(self.expedition.pk, self.game_master)
            drawn.add(event.payload[PAYLOAD_ARCHETYPE])
            if drawn == set(ARCHETYPES):
                break
        self.assertEqual(drawn, set(ARCHETYPES))

    def test_a_name_already_in_the_party_is_not_given_again(self):
        # The same dice twice: the first press's name, given to Kael before
        # the second, is in the party, so the second draws another.
        first = self.made(self.make())
        PartyMembership.objects.filter(character=first).delete()
        Character.objects.filter(pk=self.kael.pk).update(name=first.name)
        second = self.made(self.make())
        self.assertNotEqual(second.name, first.name)

    def test_a_player_an_ended_expedition_and_no_party_make_nothing(self):
        characters_before = Character.objects.count()
        lines_before = self.expedition.events.count()
        with self.assertRaises(PermissionDenied):
            self.make(actor=self.player)
        services.end_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal) as ended:
            self.make()
        self.assertEqual(str(ended.exception), words().refusals.ended)
        self.assertEqual(Character.objects.count(), characters_before)
        # The end's own line, and nothing else.
        self.assertEqual(self.expedition.events.count(), lines_before + 1)

        # A disbanded party takes nobody.
        Party.objects.filter(pk=self.party.pk).update(is_deleted=True)
        services.reopen_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal) as disbanded:
            self.make()
        self.assertEqual(str(disbanded.exception), words().refusals.no_party)
        self.assertEqual(Character.objects.count(), characters_before)


class UndoTest(CreateCharacterTestCase):
    def test_undo_asks_first_naming_the_line_and_the_character(self):
        event = self.make()
        would = undo.offer(self.expedition)
        self.assertEqual(would.event, event)
        self.assertEqual(
            would.question,
            words().create_character.undo_confirm.format(
                line=event.message, name=self.made(event).name
            ),
        )

    def test_undo_takes_the_member_out_and_retires_the_character(self):
        # A monster stood first, whose line is older than the character's.
        (wolf,) = self.stand()
        event = self.make()
        character = self.made(event)
        # Set against it, so a seat stands for them at the table.
        combat.pair(
            self.expedition.pk,
            self.game_master,
            member_ref(character.pk),
            figure_ref(wolf.pk),
        )
        self.assertTrue(self.expedition.seats.filter(member=character).exists())

        line = self.undo()

        self.assertEqual(line.kind, KIND_UNDONE)
        self.assertEqual(line.lines, [])
        character.refresh_from_db()
        self.assertTrue(character.is_deleted)
        self.assertFalse(PartyMembership.objects.filter(character=character).exists())
        self.assertFalse(Seat.objects.filter(member=character).exists())
        self.assertEqual(
            set(self.party.memberships.values_list("character_id", flat=True)),
            {self.kael.pk, self.mira.pk},
        )
        event.refresh_from_db()
        self.assertIsNotNone(event.undone_at)

    def test_a_character_somebody_has_taken_up_is_kept(self):
        event = self.make()
        character = self.made(event)
        elsewhere = Party.objects.create(name="Elsewhere", owner=self.game_master)
        PartyMembership.objects.create(party=elsewhere, character=character)

        line = self.undo()

        character.refresh_from_db()
        self.assertFalse(character.is_deleted)
        self.assertFalse(self.party.memberships.filter(character=character).exists())
        self.assertEqual(
            line.lines,
            [words().create_character.undo_kept.format(name=character.name)],
        )

    def test_a_member_already_taken_out_is_set_aside_and_nothing_changes(self):
        event = self.make()
        character = self.made(event)
        PartyMembership.objects.filter(character=character).delete()
        with self.assertRaises(undo.SetAside) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)
        character.refresh_from_db()
        self.assertFalse(character.is_deleted)
        event.refresh_from_db()
        self.assertFalse(event.undoable)


class EndpointTest(CreateCharacterTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)
        self.endpoint = self.url("expedition_create_character")

    def test_the_panel_s_button_posts_one_press(self):
        panel = self.client.get(self.url("dashboard")).content.decode()
        self.assertIn(f'action="{self.endpoint}" data-expedition-action', panel)
        self.assertIn('id="expedition-create-character"', panel)

    def test_a_press_answers_with_the_party_panel_holding_the_new_member(self):
        with pinned_dice(A_SEED):
            response = self.post_json(self.endpoint, {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        event = self.expedition.events.get(kind=KIND_CHARACTER_CREATED)
        self.assertEqual(answer["said"], event.message)
        self.assertEqual(tuple(answer["panels"]), PARTY_CHANGE_PANELS)
        self.assertIn(
            f'data-expedition-card="member-{event.payload[PAYLOAD_CHARACTER]}"',
            answer["panels"][PANEL_PARTY],
        )

    def test_a_player_and_a_get_are_refused(self):
        self.assertEqual(self.client.get(self.endpoint).status_code, 405)
        self.switch_to(self.player)
        response = self.post_json(self.endpoint, {})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            self.expedition.events.filter(kind=KIND_CHARACTER_CREATED).exists()
        )

    def test_an_ended_expedition_is_refused_in_its_words(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        response = self.post_json(self.endpoint, {})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.ended)
