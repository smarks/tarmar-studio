"""Seating a character in a party under a lock on the character's row
(tarmar-studio #427).

A character can be soft-deleted while it is being added to a party: on its
sheet, or by the adventure dashboard retiring a person nobody has taken up.
Unlocked, the add could read the character a moment before the delete and
leave a membership on a deleted character. SQLite does nothing for ``SELECT
... FOR UPDATE``, so these tests hold the structure, as
``characters/tests/test_locking.py`` does: the character is read through
``select_for_update()`` inside the add's own transaction; and they hold what
each of the two orders then comes to.
"""

import re
from pathlib import Path

from django.db import connection
from django.urls import reverse

from characters import services as character_services
from characters.models import Character
from characters.tests.test_locking import record_locked_fetches
from common.test_helpers import BaseTestCase, create_character
from expeditions import services as expedition_services
from parties.models import Party, PartyMembership, seat_character


class SeatCharacterTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm("seating-gm")
        self.owner = self.create_player("seating-owner")
        self.party = Party.objects.create(name="The Seated", owner=self.owner)
        self.character = create_character(self.owner, name="Seated Wren")

    def assert_character_locked_inside(self, locked_fetches, outer_depth):
        depths = [depth for model, depth in locked_fetches if model is Character]
        self.assertTrue(depths, "the character was not read with select_for_update()")
        for depth in depths:
            self.assertGreater(
                depth, outer_depth, "the locked read ran outside the add's transaction"
            )

    def test_it_reads_the_character_under_a_lock_in_its_own_transaction(self):
        outer_depth = len(connection.savepoint_ids)
        with record_locked_fetches() as locked_fetches:
            character, created = seat_character(
                self.party, self.character.pk, by=self.owner
            )
        self.assertTrue(created)
        self.assertEqual(character, self.character)
        self.assert_character_locked_inside(locked_fetches, outer_depth)
        membership = PartyMembership.objects.get(
            party=self.party, character=self.character
        )
        self.assertEqual(membership.added_by, self.owner)

    def test_one_already_in_the_party_is_said_to_be_and_not_added_twice(self):
        seat_character(self.party, self.character.pk, by=self.owner)
        _character, created = seat_character(
            self.party, self.character.pk, by=self.owner
        )
        self.assertFalse(created)
        self.assertEqual(self.party.memberships.count(), 1)

    def test_a_character_deleted_first_is_not_there_to_add(self):
        """The delete won: the add finds no such character, and no
        membership is left on a deleted one."""
        character_services.soft_delete(self.character)
        with self.assertRaises(Character.DoesNotExist):
            seat_character(self.party, self.character.pk, by=self.owner)
        self.assertEqual(self.party.memberships.count(), 0)

    def test_a_character_added_first_is_not_the_dashboard_s_to_retire(self):
        """The add won: the dashboard, which locks the same row, finds the
        character in a party and leaves it."""
        seat_character(self.party, self.character.pk, by=self.owner)
        self.assertFalse(expedition_services.retire_generated(self.character.pk))
        self.assertFalse(Character.objects.get(pk=self.character.pk).is_deleted)

    def test_one_the_adder_may_not_add_is_not_found(self):
        stranger = self.create_player("seating-stranger")
        private = create_character(stranger, name="Not Yours", is_public=False)
        with self.assertRaises(Character.DoesNotExist):
            seat_character(self.party, private.pk, by=self.owner)

    def test_the_party_page_s_add_goes_through_it(self):
        self.login_as(self.owner)
        outer_depth = len(connection.savepoint_ids)
        with record_locked_fetches() as locked_fetches:
            response = self.client.post(
                reverse("parties:add_member", kwargs={"pk": self.party.pk}),
                {"character_id": self.character.pk},
            )
        self.assertEqual(response.status_code, 302)
        self.assert_character_locked_inside(locked_fetches, outer_depth)
        self.assertEqual(self.party.memberships.count(), 1)

    def test_the_party_page_answers_a_deleted_character_as_no_such_one(self):
        character_services.soft_delete(self.character)
        self.login_as(self.owner)
        response = self.client.post(
            reverse("parties:add_member", kwargs={"pk": self.party.pk}),
            {"character_id": self.character.pk},
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.party.memberships.count(), 0)

    def test_the_dashboard_s_add_goes_through_it(self):
        expedition = expedition_services.create_expedition(
            self.game_master, "Seating", self.party
        )
        outer_depth = len(connection.savepoint_ids)
        with record_locked_fetches() as locked_fetches:
            expedition_services.add_member(
                expedition.pk, self.game_master, self.character.pk
            )
        self.assert_character_locked_inside(locked_fetches, outer_depth)
        self.assertEqual(self.party.memberships.count(), 1)

    def test_nothing_else_makes_a_membership(self):
        """A second way to seat a character would be a second place to
        forget the lock: outside the tests, only ``seat_character`` writes a
        membership row."""
        root = Path(__file__).resolve().parents[2]
        writes = re.compile(
            r"PartyMembership\.objects\.(?:create|get_or_create|bulk_create|"
            r"update_or_create)\(|PartyMembership\("
        )
        found = []
        for path in root.rglob("*.py"):
            relative = path.relative_to(root)
            parts = relative.parts
            if (
                parts[0] in {".venv", "node_modules", "build"}
                or "tests" in parts
                or "migrations" in parts
                or path.name.startswith("test_")
                or path.name in {"test_helpers.py", "tests.py"}
            ):
                continue
            for number, line in enumerate(path.read_text().splitlines(), start=1):
                if writes.search(line) and "class PartyMembership(" not in line:
                    found.append(f"{relative}:{number}")
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0].startswith("parties/models.py:"), found)
