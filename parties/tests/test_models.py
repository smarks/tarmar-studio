"""Party model rules (issue #274): the permission chokepoints, membership
uniqueness, the addable-characters rule, and the experience summary.

The power matrix under test, per Spencer's rulings:

- Any registered user creates parties (view-level; see test_views).
- The party owner (or DM/admin) manages: edits the party, adds any
  character they can read, removes any member.
- A character's owner can ALWAYS withdraw their character — from any
  party, whatever the character's visibility or deletion state.
"""

from django.db import IntegrityError

from common.test_helpers import BaseTestCase, create_character
from parties.models import (
    Party,
    PartyMembership,
    addable_characters,
    can_manage_party,
    can_remove_membership,
    listed_parties,
    live_parties,
    parties_of,
)


class PartyPermissionMatrixTest(BaseTestCase):
    """can_manage_party / can_remove_membership across every role."""

    def setUp(self):
        super().setUp()
        self.party_owner = self.create_user("bandleader")
        self.character_owner = self.create_user("keeper")
        self.other = self.create_user("stranger")
        self.dm = self.create_dm("table-dm")
        self.admin = self.create_admin("table-admin")
        self.party = Party.objects.create(
            name="The Grey Company", owner=self.party_owner
        )
        self.character = create_character(
            self.character_owner, name="Famous Hero", is_public=True
        )
        self.membership = PartyMembership.objects.create(
            party=self.party, character=self.character, added_by=self.party_owner
        )

    def test_manage_matrix(self):
        self.assertTrue(can_manage_party(self.party_owner, self.party))
        self.assertTrue(can_manage_party(self.dm, self.party))
        self.assertTrue(can_manage_party(self.admin, self.party))
        self.assertFalse(can_manage_party(self.character_owner, self.party))
        self.assertFalse(can_manage_party(self.other, self.party))

    def test_remove_matrix(self):
        """Party manager or the character's owner; nobody else."""
        for allowed in (self.party_owner, self.dm, self.admin, self.character_owner):
            self.assertTrue(
                can_remove_membership(allowed, self.membership), allowed.username
            )
        self.assertFalse(can_remove_membership(self.other, self.membership))

    def test_withdraw_wins_for_a_private_and_even_deleted_character(self):
        """Ownership needs no visibility: the owner of a character that went
        private — or was soft-deleted — can still pull it out."""
        self.character.is_public = False
        self.character.is_deleted = True
        self.character.save()
        self.assertTrue(can_remove_membership(self.character_owner, self.membership))
        self.assertFalse(can_remove_membership(self.other, self.membership))

    def test_membership_is_unique_per_party_and_character(self):
        with self.assertRaises(IntegrityError):
            PartyMembership.objects.create(
                party=self.party, character=self.character, added_by=self.party_owner
            )

    def test_character_may_join_many_parties(self):
        second = Party.objects.create(name="The Red Band", owner=self.other)
        PartyMembership.objects.create(party=second, character=self.character)
        self.assertEqual(self.character.party_memberships.count(), 2)

    def test_membership_survives_privacy_flip_and_soft_delete(self):
        self.character.is_public = False
        self.character.is_deleted = True
        self.character.save()
        self.assertTrue(PartyMembership.objects.filter(pk=self.membership.pk).exists())


class AddableCharactersTest(BaseTestCase):
    """The add rule IS the read rule: own + public for a regular user,
    everything undeleted for a DM/admin."""

    def setUp(self):
        super().setUp()
        self.party_owner = self.create_user("bandleader")
        self.other = self.create_user("stranger")
        self.admin = self.create_admin("table-admin")
        self.own_private = create_character(self.party_owner, name="My Secret")
        self.own_public = create_character(
            self.party_owner, name="My Star", is_public=True
        )
        self.foreign_public = create_character(
            self.other, name="Their Star", is_public=True
        )
        self.foreign_private = create_character(self.other, name="Their Secret")
        self.deleted_public = create_character(
            self.other, name="Gone Star", is_public=True, is_deleted=True
        )

    def _names(self, user):
        return set(addable_characters(user).values_list("name", flat=True))

    def test_regular_owner_may_add_own_plus_public(self):
        self.assertEqual(
            self._names(self.party_owner), {"My Secret", "My Star", "Their Star"}
        )

    def test_admin_may_add_anything_undeleted(self):
        self.assertEqual(
            self._names(self.admin),
            {"My Secret", "My Star", "Their Star", "Their Secret"},
        )

    def test_soft_deleted_characters_are_never_addable(self):
        for user in (self.party_owner, self.other, self.admin):
            self.assertNotIn("Gone Star", self._names(user))


class ExperienceSummaryTest(BaseTestCase):
    """The model property #276's hook generator will consume."""

    def setUp(self):
        super().setUp()
        self.owner = self.create_user("bandleader")
        self.party = Party.objects.create(name="The Grey Company", owner=self.owner)

    def _add(self, name, total_xp, **overrides):
        character = create_character(
            self.owner, name=name, total_xp=total_xp, **overrides
        )
        PartyMembership.objects.create(party=self.party, character=character)
        return character

    def test_empty_roster_summarizes_to_none(self):
        self.assertIsNone(self.party.experience_summary)

    def test_average_and_range_over_member_levels(self):
        self._add("Novice", 0)  # level 1
        self._add("Veteran", 4000)  # level 3
        self._add("Champion", 16000)  # level 5
        summary = self.party.experience_summary
        assert summary is not None
        self.assertEqual(summary["count"], 3)
        self.assertEqual(summary["min_level"], 1)
        self.assertEqual(summary["max_level"], 5)
        self.assertAlmostEqual(summary["average_level"], 3.0)

    def test_soft_deleted_members_do_not_count(self):
        self._add("Novice", 0)
        self._add("Ghost", 512000, is_deleted=True)  # level 10, out of play
        summary = self.party.experience_summary
        assert summary is not None
        self.assertEqual(summary["count"], 1)
        self.assertEqual(summary["max_level"], 1)

    def test_all_deleted_roster_summarizes_to_none(self):
        self._add("Ghost", 0, is_deleted=True)
        self.assertIsNone(self.party.experience_summary)

    def test_private_members_count_like_public_ones(self):
        self._add("Secret Champion", 32000, is_public=False)  # level 6
        summary = self.party.experience_summary
        assert summary is not None
        self.assertEqual(summary["max_level"], 6)


class PartyOrderingTest(BaseTestCase):
    def test_parties_list_newest_first(self):
        owner = self.create_user("bandleader")
        first = Party.objects.create(name="First", owner=owner)
        second = Party.objects.create(name="Second", owner=owner)
        self.assertEqual(list(Party.objects.all()), [second, first])

    def test_str_forms(self):
        owner = self.create_user("bandleader")
        party = Party.objects.create(name="The Grey Company", owner=owner)
        character = create_character(owner, name="Famous Hero")
        membership = PartyMembership.objects.create(party=party, character=character)
        self.assertEqual(str(party), "The Grey Company")
        self.assertEqual(str(membership), "Famous Hero in The Grey Company")


class PartiesOfTest(BaseTestCase):
    """The parties the reader formed or a character of theirs is in (#312).

    What the journal lists. Who formed a party and whose characters are on its
    roster decide it, never the reader's role: every account may open every
    live party, so the only narrowing is to their own.
    """

    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user("joiner")
        self.other = self.create_user("bystander")
        self.hero = create_character(self.player, name="Hero")
        self.stranger = create_character(self.other, name="Stranger", is_public=True)

    def party(self, name: str, *characters) -> Party:
        party = Party.objects.create(name=name, owner=self.other)
        for character in characters:
            PartyMembership.objects.create(
                party=party, character=character, added_by=self.other
            )
        return party

    def test_only_parties_they_formed_or_hold_a_character_of_theirs(self) -> None:
        joined = self.party("Joined", self.hero, self.stranger)
        self.party("Not Joined", self.stranger)
        formed = Party.objects.create(name="Formed And Empty", owner=self.player)

        self.assertEqual(list(parties_of(self.player)), [formed, joined])

    def test_a_party_they_formed_is_theirs_without_a_character_of_theirs(
        self,
    ) -> None:
        formed = Party.objects.create(name="Formed", owner=self.player)
        PartyMembership.objects.create(
            party=formed, character=self.stranger, added_by=self.player
        )

        self.assertEqual(list(parties_of(self.player)), [formed])
        self.assertEqual(parties_of(self.player).get().member_count, 1)

    def test_a_party_they_formed_and_joined_is_listed_once(self) -> None:
        both = Party.objects.create(name="Both", owner=self.player)
        PartyMembership.objects.create(
            party=both, character=self.hero, added_by=self.player
        )
        PartyMembership.objects.create(
            party=both, character=self.stranger, added_by=self.player
        )

        listed = list(parties_of(self.player))

        self.assertEqual(listed, [both])
        self.assertEqual(listed[0].member_count, 2)

    def test_a_disbanded_party_they_formed_is_left_out(self) -> None:
        formed = Party.objects.create(name="Formed", owner=self.player)
        formed.is_deleted = True
        formed.save()

        self.assertEqual(list(parties_of(self.player)), [])

    def test_a_disbanded_party_is_left_out_as_live_parties_leaves_it(self) -> None:
        live = self.party("Live", self.hero)
        disbanded = self.party("Disbanded", self.hero)
        disbanded.is_deleted = True
        disbanded.save()

        joined = list(parties_of(self.player))

        self.assertEqual(joined, [live])
        self.assertNotIn(disbanded, live_parties())

    def test_a_role_adds_nothing(self) -> None:
        self.party("A Player's", self.hero)

        for manager in (self.create_dm("joiner-dm"), self.create_admin("joiner-admin")):
            self.assertEqual(list(parties_of(manager)), [], manager.username)

    def test_two_of_their_characters_in_a_party_list_it_once_with_its_whole_roster(
        self,
    ) -> None:
        second = create_character(self.player, name="Second")
        self.party("Crowded", self.hero, second, self.stranger)

        joined = list(parties_of(self.player))

        self.assertEqual([party.name for party in joined], ["Crowded"])
        self.assertEqual(joined[0].member_count, 3)

    def test_the_count_is_the_roster_whoever_reads_it(self) -> None:
        """A member the reader could not open still has a row on the roster."""
        hidden = create_character(self.other, name="Hidden", is_public=False)
        gone = create_character(self.other, name="Gone", is_deleted=True)
        self.party("Mixed", self.hero, hidden, gone)

        self.assertEqual(parties_of(self.player).get().member_count, 3)

    def test_their_own_hidden_or_deleted_character_still_counts_as_joined(
        self,
    ) -> None:
        party = self.party("Kept", self.hero)
        self.hero.is_deleted = True
        self.hero.save()

        self.assertEqual(list(parties_of(self.player)), [party])

    def test_newest_first_as_the_party_list_orders_them(self) -> None:
        first = self.party("First", self.hero)
        second = self.party("Second", self.hero)

        self.assertEqual(list(parties_of(self.player)), [second, first])
        self.assertEqual(list(listed_parties()), [second, first])

    def test_one_query_however_many_parties_and_members(self) -> None:
        for number in range(4):
            self.party(
                f"Band {number}",
                self.hero,
                *(
                    create_character(self.other, name=f"Member {number}-{member}")
                    for member in range(number)
                ),
            )

        with self.assertNumQueries(1):
            joined = list(parties_of(self.player))
            counts = [party.member_count for party in joined]
            names = [party.name for party in joined]

        self.assertEqual(counts, [4, 3, 2, 1])
        self.assertEqual(names, ["Band 3", "Band 2", "Band 1", "Band 0"])
