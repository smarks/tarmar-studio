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
        sources = {}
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
            sources[str(relative)] = path.read_text()
        found = membership_writers(sources)
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0].startswith("parties/models.py:"), found)


#: Every way the code could write a membership row: on the model's own
#: manager or any queryset of it, however the call is broken over lines;
#: through either related manager (a party's ``memberships``, a character's
#: ``party_memberships``); and by building a row to save.
_WRITES = r"a?(?:create|get_or_create|bulk_create|update_or_create)"
MEMBERSHIP_WRITERS = (
    re.compile(rf"PartyMembership\b(?!\()[^;]{{0,400}}?\.{_WRITES}\("),
    re.compile(rf"\b(?:memberships|party_memberships)\b[^;]{{0,400}}?\.{_WRITES}\("),
    re.compile(r"\bPartyMembership\("),
)


def membership_writers(sources: dict[str, str]) -> list[str]:
    """Where a membership row is written, as ``path:line`` of each write.

    Args:
        sources: Python source by path.

    Returns:
        One entry for each line a write ends on, in path order.
    """
    found: set[tuple[str, int]] = set()
    for path, text in sorted(sources.items()):
        for pattern in MEMBERSHIP_WRITERS:
            for match in pattern.finditer(text):
                if text[match.start() :].startswith("PartyMembership(models.Model)"):
                    continue
                found.add((path, text.count("\n", 0, match.end()) + 1))
    return [f"{path}:{line}" for path, line in sorted(found)]


class TheScanFindsEveryFormTest(BaseTestCase):
    """The scan above is only as good as the forms it knows: each way of
    writing a membership, planted in a file of its own, is found."""

    PLANTED = {
        "on the model's manager": "PartyMembership.objects.create(party=p, character=c)",
        "get_or_create on the manager": (
            "PartyMembership.objects.get_or_create(party=p, character=c)"
        ),
        "get_or_create on a queryset of it": (
            "PartyMembership.objects.filter(party=p).get_or_create(character=c)"
        ),
        "a queryset broken over lines": (
            "PartyMembership.objects.filter(\n    party=p\n).update_or_create(\n"
            "    character=c\n)"
        ),
        "bulk_create": "PartyMembership.objects.bulk_create(rows)",
        "a party's related manager": "party.memberships.create(character=c)",
        "get_or_create on it": "party.memberships.get_or_create(character=c)",
        "a queryset of it": "party.memberships.filter(x=1).get_or_create(character=c)",
        "a character's related manager": "c.party_memberships.create(party=p)",
        "get_or_create on that": "c.party_memberships.get_or_create(party=p)",
        "the async forms": "await party.memberships.acreate(character=c)",
        "a row built to save": "row = PartyMembership(party=p, character=c)\nrow.save()",
    }

    def test_each_way_of_writing_a_membership_is_found(self):
        for form, source in self.PLANTED.items():
            with self.subTest(form=form):
                self.assertEqual(len(membership_writers({"planted.py": source})), 1)

    def test_a_read_and_the_model_itself_are_not_writes(self):
        for source in (
            "PartyMembership.objects.filter(party=p).exists()",
            "party.memberships.select_related('character')",
            "character.party_memberships.exists()",
            "class PartyMembership(models.Model):\n    pass",
            "except PartyMembership.DoesNotExist:\n    pass",
            "membership: PartyMembership",
            "from .models import Party, PartyMembership, seat_character",
        ):
            with self.subTest(source=source):
                self.assertEqual(membership_writers({"read.py": source}), [])
