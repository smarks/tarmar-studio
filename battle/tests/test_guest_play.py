"""A guest plays the arena, and stops exactly where a guest should (#305).

Three things are being pinned here, in order of how much they matter.

**Security first.** Opening the arena to the anonymous internet is a read
widening, and two ways it could have gone wrong are covered in their own
classes: a battle must not become a way to read somebody's private
character (``GuestReadBoundaryTest``, guarding issue #273's rule), and an
anonymous visitor must never be mistaken for the holder of an unclaimed
seat (``AnonymousIsNobodyTest`` — the ``None == None`` shape that
``battle.access.Actor`` exists to prevent).

**Then the limits**, because a limit that is not enforced server-side is
decoration: what a guest cannot do is refused by the endpoint, and said on
the page at the control it applies to.

**Then the journey**, end to end: land, muster, start, fight, and — if the
visitor takes the offer — sign in and find the battle still there.
"""

import re
from datetime import timedelta

from django.contrib.auth.models import AnonymousUser
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from battle.access import Actor, listable_battles, readable_battles
from battle.limits import (
    GUEST_BATTLES_PER_WINDOW,
    GUEST_LIVE_BATTLE_CAP,
    GUEST_LIVE_WINDOW_HOURS,
    charge_guest_creation,
    guest_restore_blocker,
)
from battle.models import Battle, BattleCombatant, BattleDraft
from battle.refusal_words import refusal_words
from battle.services import claim_seat, create_battle, seatable_characters
from battle.wording import words
from characters.models import Character, characters_visible_to
from common.guest import GUEST_KEY_SESSION_FIELD
from common.rate_limit import RETRY_AFTER_HEADER
from common.test_helpers import TEST_PASSWORD, BaseTestCase, create_character


def cap_sentence() -> str:
    """The live cap's refusal, as configured (``[limits] cap``)."""
    return refusal_words().limits.cap.format(cap=GUEST_LIVE_BATTLE_CAP)


def rate_sentence() -> str:
    """The rate's refusal, as configured (``[limits] rate``)."""
    return refusal_words().limits.rate.format(count=GUEST_BATTLES_PER_WINDOW)


#: What a Restore button refused by the cap carries, by the id of the line
#: that says why (#396): the guest standing's own line, or a second one when
#: the New battle line gives the rate's sentence instead.
REFUSED_RESTORE = 'disabled aria-describedby="{id}"'


class GuestClientMixin(BaseTestCase):
    """A client that has answered no passphrase and holds no account."""

    def setUp(self):
        super().setUp()
        self.client = Client()

    def guest_key(self, client=None):
        return (client or self.client).session.get(GUEST_KEY_SESSION_FIELD, "")

    def open_draft(self, client=None):
        client = client or self.client
        response = client.post(reverse("battle:setup-create"))
        self.assertEqual(response.status_code, 302)
        return BattleDraft.objects.get(pk=response.url.rstrip("/").split("/")[-1])

    def muster_two_fighters(self, draft, client=None):
        client = client or self.client
        for archetype in ("armoured fighter", "archer"):
            response = client.post(
                reverse("battle:setup-add", args=[draft.pk]),
                {"kind": "fighter", "archetype": archetype},
            )
            self.assertEqual(response.status_code, 302)

    def start_draft_as_guest(self, name="Guest Bout", client=None):
        client = client or self.client
        draft = self.open_draft(client)
        self.muster_two_fighters(draft, client)
        response = client.post(
            reverse("battle:setup-start", args=[draft.pk]), {"name": name}
        )
        self.assertEqual(response.status_code, 302, response.content[:400])
        return Battle.objects.get(name=name)


# ------------------------------------------------------------- security


class GuestReadBoundaryTest(GuestClientMixin):
    """The read widening stops where issue #273 does.

    The arena page prints a combatant's strength, dexterity, weapon, armour
    and wounds. So "any signed-in user may watch any battle" cannot simply
    become "anyone may", or a private character's sheet would be readable
    to the internet by way of a battle it was seated in.
    """

    def setUp(self):
        super().setUp()
        self.dm = self.create_dm()
        self.owner = self.create_user("keeper")

    def battle_with(self, character):
        return create_battle(
            self.dm,
            name=f"With {character.name}",
            count=1,
            character_ids=(character.pk,),
            seed=3,
        )

    def test_a_battle_holding_a_private_character_is_invisible_to_a_guest(self):
        private = create_character(self.owner, name="Hidden Hero")
        battle = self.battle_with(private)
        # The page sends a signed-out guest to sign in (issue #339, item 32);
        # nothing of the battle is rendered, and its JSON state is a 404.
        detail = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(detail.status_code, 302)
        self.assertIn(reverse("login"), detail["Location"])
        self.assertNotContains(detail, private.name, status_code=302)
        state = self.client.get(reverse("battle:state", args=[battle.pk]))
        self.assertEqual(state.status_code, 404)
        self.assertNotIn(battle, readable_battles(Actor(user=None, guest_key="k")))

    def test_a_battle_of_public_characters_only_is_readable_by_a_guest(self):
        public = create_character(self.owner, name="Famous Hero", is_public=True)
        second = create_character(self.owner, name="Famous Friend", is_public=True)
        battle = create_battle(
            self.dm,
            name="All Public",
            count=0,
            character_ids=(public.pk, second.pk),
            seed=4,
        )
        response = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(response.status_code, 200)

    def test_a_guests_own_battle_is_readable_because_it_holds_no_characters(self):
        battle = self.start_draft_as_guest()
        self.assertFalse(
            BattleCombatant.objects.filter(
                battle=battle, character__isnull=False
            ).exists()
        )
        stranger = Client()
        self.assertEqual(
            stranger.get(reverse("battle:detail", args=[battle.pk])).status_code, 200
        )

    def test_characters_visible_to_an_anonymous_viewer_is_empty(self):
        create_character(self.owner, name="Famous Hero", is_public=True)
        self.assertEqual(list(characters_visible_to(AnonymousUser())), [])
        self.assertEqual(list(seatable_characters(None)), [])


class AnonymousIsNobodyTest(GuestClientMixin):
    """An anonymous visitor holds nothing, and must never appear to.

    ``seat.player_id == user.pk`` is ``None == None`` when an anonymous
    viewer looks at an unclaimed seat. Every ownership question therefore
    goes through ``battle.access.Actor``; these are the assertions that
    would fail if it ever stopped.
    """

    def test_a_keyless_guest_owns_no_battle_and_holds_no_seat(self):
        dm = self.create_dm()
        battle = create_battle(dm, name="Not Yours", count=2, seed=5, player_seats=1)
        seat = battle.combatants.get(is_open_seat=True)
        nobody = Actor(user=None, guest_key="")
        self.assertFalse(nobody.owns(battle))
        self.assertFalse(nobody.holds_seat(seat))
        self.assertEqual(list(BattleCombatant.objects.filter(nobody.seat_filter())), [])
        self.assertEqual(list(listable_battles(nobody)), [])

    def test_a_guest_key_matches_only_its_own_rows(self):
        battle = self.start_draft_as_guest()
        mine = Actor(user=None, guest_key=self.guest_key())
        theirs = Actor(user=None, guest_key="someone-else")
        self.assertTrue(mine.owns(battle))
        self.assertFalse(theirs.owns(battle))

    def test_one_guest_cannot_run_another_guests_battle(self):
        battle = self.start_draft_as_guest()
        other = Client()
        response = other.post(reverse("battle:advance", args=[battle.pk]))
        self.assertEqual(response.status_code, 403)
        battle.refresh_from_db()
        self.assertEqual(battle.turn_number, 0)

    def test_one_guest_cannot_act_for_another_guests_seat(self):
        battle = self.start_draft_as_guest()
        seat = battle.combatants.first()
        other = Client()
        response = other.post(
            reverse("battle:seat-ready", args=[battle.pk, seat.pk]), {"ready": "1"}
        )
        self.assertEqual(response.status_code, 400)


# --------------------------------------------------------------- limits


class GuestCannotSaveOrChooseTest(GuestClientMixin):
    """Spencer's three prohibitions, refused at the server."""

    def setUp(self):
        super().setUp()
        self.owner = self.create_user("keeper")
        self.public_character = create_character(
            self.owner, name="Famous Hero", is_public=True
        )

    def test_a_guests_battle_saves_no_characters(self):
        before = Character.objects.count()
        battle = self.start_draft_as_guest()
        self.assertEqual(Character.objects.count(), before)
        self.assertEqual(battle.combatants.count(), 2)
        self.assertTrue(
            all(row.character_id is None for row in battle.combatants.all())
        )

    def test_a_guest_cannot_seat_a_saved_character_through_the_page(self):
        draft = self.open_draft()
        response = self.client.post(
            reverse("battle:setup-add", args=[draft.pk]),
            {"kind": "character", "character_id": self.public_character.pk},
        )
        self.assertEqual(response.status_code, 403)
        draft.refresh_from_db()
        self.assertEqual(draft.roster_json, [])

    def test_the_setup_page_says_why_rather_than_hiding_the_control(self):
        draft = self.open_draft()
        response = self.client.get(reverse("battle:setup", args=[draft.pk]))
        self.assertContains(response, words().battle_setup.add_saved_character)
        self.assertContains(
            response, escape(refusal_words().guest_notes.saved_characters)
        )
        self.assertContains(response, "guest-limit-characters")
        self.assertContains(response, "Import as a team")
        self.assertContains(response, escape(refusal_words().guest_notes.parties))
        # The picker itself is offered to nobody it would not work for.
        self.assertNotContains(response, self.public_character.name)

    def test_a_guest_cannot_import_a_party(self):
        from parties.models import Party

        party = Party.objects.create(name="The Company", owner=self.owner)
        draft = self.open_draft()
        response = self.client.post(
            reverse("battle:setup-import-party", args=[draft.pk]),
            {"party_id": party.pk},
        )
        self.assertEqual(response.status_code, 403)
        draft.refresh_from_db()
        self.assertEqual(draft.teams_json, [])

    def test_a_guest_may_still_name_a_team_that_lasts_one_battle(self):
        """The prohibition is on teams that *persist between battles* — a
        party. A team named on this muster dies with the battle, so it is
        ordinary arena play and stays open."""
        draft = self.open_draft()
        response = self.client.post(
            reverse("battle:setup-team-add", args=[draft.pk]), {"team_name": "Reds"}
        )
        self.assertEqual(response.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual(draft.teams_json, ["Reds"])

    def test_the_service_refuses_a_saved_character_even_without_the_view(self):
        with self.assertRaises(ValueError) as caught:
            create_battle(
                None,
                guest_key="k",
                name="Sneaky",
                count=1,
                character_ids=(self.public_character.pk,),
                seed=7,
            )
        self.assertIn(
            refusal_words().services.guest_saved_characters, str(caught.exception)
        )

    def test_a_guest_claiming_a_seat_may_only_generate(self):
        dm = self.create_dm()
        battle = create_battle(dm, name="Open", count=1, seed=8, player_seats=1)
        seat = battle.combatants.get(is_open_seat=True)
        with self.assertRaises(ValueError) as caught:
            claim_seat(
                battle.pk,
                seat.pk,
                None,
                guest_key="k",
                character_id=self.public_character.pk,
            )
        self.assertIn(
            refusal_words().services.guest_own_character, str(caught.exception)
        )


class GuestAbuseBoundsTest(GuestClientMixin):
    """Public battle creation is an unauthenticated write, and is bounded."""

    def test_the_live_cap_stops_the_next_battle_and_says_so(self):
        for index in range(GUEST_LIVE_BATTLE_CAP):
            self.start_draft_as_guest(name=f"Bout {index}")
        response = self.client.post(reverse("battle:setup-create"))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"], cap_sentence())

    def test_a_finished_battle_stops_counting_against_the_cap(self):
        battles = [
            self.start_draft_as_guest(name=f"Bout {index}")
            for index in range(GUEST_LIVE_BATTLE_CAP)
        ]
        battles[0].status = Battle.STATUS_FINISHED
        battles[0].save(update_fields=["status"])
        self.assertEqual(
            self.client.post(reverse("battle:setup-create")).status_code, 302
        )

    def test_the_rate_limit_stops_a_burst_from_one_address(self):
        response = self.client.post(reverse("battle:setup-create"))
        self.assertEqual(response.status_code, 302)
        # Spend the rest of the window without accumulating live battles.
        for _ in range(GUEST_BATTLES_PER_WINDOW):
            charge_guest_creation(response.wsgi_request)
        BattleDraft.objects.all().delete()
        blocked = self.client.post(reverse("battle:setup-create"))
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.json()["error"], rate_sentence())

    def test_the_list_page_disables_the_button_and_gives_the_reason(self):
        for index in range(GUEST_LIVE_BATTLE_CAP):
            self.start_draft_as_guest(name=f"Bout {index}")
        response = self.client.get(reverse("battle:list"))
        self.assertContains(response, escape(cap_sentence()))
        self.assertContains(response, "disabled")

    def test_a_signed_in_player_is_not_rate_limited_as_a_guest(self):
        self.login_as(self.create_player())
        for _ in range(GUEST_LIVE_BATTLE_CAP + 2):
            self.assertEqual(
                self.client.post(reverse("battle:setup-create")).status_code, 302
            )


class GuestDeletedBattlesTest(GuestClientMixin):
    """A deleted battle gives its place back, and restoring cannot dodge the
    cap (issue #396)."""

    #: How close a Retry-After must be to the wait worked out by hand: the
    #: seconds the test itself takes.
    WAIT_LEEWAY_SECONDS = 30

    def start_up_to_the_cap(self) -> list[Battle]:
        return [
            self.start_draft_as_guest(name=f"Bout {index}")
            for index in range(GUEST_LIVE_BATTLE_CAP)
        ]

    def delete(self, battle: Battle) -> None:
        response = self.client.post(reverse("battle:delete", args=[battle.pk]))
        self.assertEqual(response.status_code, 302)

    def restore(self, battle: Battle, client=None):
        return (client or self.client).post(reverse("battle:restore", args=[battle.pk]))

    def opened_hours_ago(self, battle: Battle, hours: float) -> None:
        Battle.objects.filter(pk=battle.pk).update(
            created_at=timezone.now() - timedelta(hours=hours)
        )

    def test_a_deleted_battle_frees_its_place(self):
        battles = self.start_up_to_the_cap()
        self.delete(battles[0])
        listing = self.client.get(reverse("battle:list"))
        self.assertNotContains(listing, escape(cap_sentence()))
        self.assertEqual(
            self.client.post(reverse("battle:setup-create")).status_code, 302
        )

    def test_the_wait_is_counted_from_the_undeleted_battles(self):
        """The Retry-After is read from the same battles the cap counts: with
        a deleted one counted, the third-newest would set the wait."""
        oldest, middle, deleted = self.start_up_to_the_cap()
        self.delete(deleted)
        newest = self.start_draft_as_guest(name="Bout after the delete")
        for battle, hours in ((oldest, 23), (middle, 20), (deleted, 10), (newest, 1)):
            self.opened_hours_ago(battle, hours)
        refused = self.client.post(reverse("battle:setup-create"))
        self.assertEqual(refused.status_code, 429)
        # The oldest undeleted battle leaves the window in an hour.
        expected = (GUEST_LIVE_WINDOW_HOURS - 23) * 3600
        waited = int(refused[RETRY_AFTER_HEADER])
        self.assertLessEqual(waited, expected)
        self.assertGreater(waited, expected - self.WAIT_LEEWAY_SECONDS)
        self.assertEqual(refused.json()["retry_after"], waited)

    def test_a_guest_under_the_cap_restores_a_battle(self):
        battles = self.start_up_to_the_cap()
        self.delete(battles[0])
        self.assertIsNone(guest_restore_blocker(self.guest_key()))
        response = self.restore(battles[0])
        self.assertEqual(response.status_code, 302)
        battles[0].refresh_from_db()
        self.assertFalse(battles[0].is_deleted)

    def test_a_guest_at_the_cap_may_not_restore_a_battle_that_would_count(self):
        deleted = self.start_draft_as_guest(name="Deleted bout")
        self.delete(deleted)
        self.start_up_to_the_cap()
        response = self.restore(deleted)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"], cap_sentence())
        self.assertEqual(
            int(response[RETRY_AFTER_HEADER]), response.json()["retry_after"]
        )
        deleted.refresh_from_db()
        self.assertTrue(deleted.is_deleted)

    def pages(self, battle: Battle):
        """The deleted list and ``battle``'s own page, as the guest sees them."""
        return (
            self.client.get(reverse("battle:list"), {"show": "deleted"}),
            self.client.get(reverse("battle:detail", args=[battle.pk])),
        )

    def test_the_pages_offer_restore_under_the_cap(self):
        deleted = self.start_draft_as_guest(name="Deleted bout")
        self.delete(deleted)
        listing, detail = self.pages(deleted)
        self.assertNotContains(listing, "disabled aria-describedby")
        self.assertNotContains(detail, "disabled aria-describedby")
        self.assertNotContains(detail, 'id="battle-restore-limit"')

    def test_the_pages_disable_restore_and_say_why(self):
        deleted = self.start_draft_as_guest(name="Deleted bout")
        self.delete(deleted)
        self.start_up_to_the_cap()
        listing, detail = self.pages(deleted)
        self.assertIn(deleted.pk, listing.context["restore_blocked_ids"])
        self.assertContains(
            listing,
            f'<p class="guest-standing-limit" id="guest-standing-limit">'
            f"{escape(cap_sentence())}</p>",
            html=True,
        )
        # The Restore button and New battle beside it (tarmar-studio #405),
        # both greyed for the cap the line gives.
        self.assertContains(
            listing, REFUSED_RESTORE.format(id="guest-standing-limit"), count=2
        )
        self.assertNotContains(listing, 'id="guest-restore-limit"')
        self.assertContains(
            detail,
            f'<p class="battle-restore-limit" id="battle-restore-limit">'
            f"{escape(cap_sentence())}</p>",
            html=True,
        )
        self.assertContains(detail, REFUSED_RESTORE.format(id="battle-restore-limit"))

    def test_restore_points_at_its_own_line_when_new_battle_gives_the_rate(self):
        """The rate's wait is the longer, so the New battle line gives the
        rate's sentence; the Restore buttons point at a second line giving
        the cap's."""
        deleted = self.start_draft_as_guest(name="Deleted bout")
        self.delete(deleted)
        battles = self.start_up_to_the_cap()
        listing = self.client.get(reverse("battle:list"))
        for _ in range(GUEST_BATTLES_PER_WINDOW):
            charge_guest_creation(listing.wsgi_request)
        # The cap's places free in minutes; the rate's window in an hour.
        for battle in (deleted, *battles):
            self.opened_hours_ago(battle, GUEST_LIVE_WINDOW_HOURS - 0.05)
        listing, detail = self.pages(deleted)
        self.assertContains(
            listing,
            f'<p class="guest-standing-limit" id="guest-standing-limit">'
            f"{escape(rate_sentence())}</p>",
            html=True,
        )
        self.assertContains(
            listing,
            f'<p class="guest-standing-limit" id="guest-restore-limit">'
            f"{escape(cap_sentence())}</p>",
            html=True,
        )
        self.assertContains(listing, REFUSED_RESTORE.format(id="guest-restore-limit"))
        # Only New battle points at the rate's line (tarmar-studio #405);
        # no Restore does.
        self.assertContains(
            listing, REFUSED_RESTORE.format(id="guest-standing-limit"), count=1
        )
        self.assertContains(detail, REFUSED_RESTORE.format(id="battle-restore-limit"))

    def test_a_battle_the_cap_would_not_count_is_restored_at_the_cap(self):
        """A finished battle, or one older than the live window, never
        counted, so it comes back freely."""
        finished = self.start_draft_as_guest(name="Finished bout")
        Battle.objects.filter(pk=finished.pk).update(status=Battle.STATUS_FINISHED)
        self.delete(finished)
        old = self.start_draft_as_guest(name="Old bout")
        self.delete(old)
        self.opened_hours_ago(old, GUEST_LIVE_WINDOW_HOURS + 1)
        # Two starts so far; the rate allows the cap's worth more.
        self.start_up_to_the_cap()
        for battle in (finished, old):
            with self.subTest(battle=battle.name):
                self.assertEqual(self.restore(battle).status_code, 302)
                battle.refresh_from_db()
                self.assertFalse(battle.is_deleted)
        listing = self.client.get(reverse("battle:list"), {"show": "deleted"})
        self.assertEqual(listing.context["restore_blocked_ids"], frozenset())

    def test_a_game_master_restores_a_guest_s_battle_at_the_cap(self):
        """The cap holds guests; a Game Master may lift it."""
        deleted = self.start_draft_as_guest(name="Deleted bout")
        self.delete(deleted)
        self.start_up_to_the_cap()
        game_master = Client()
        game_master.login(username=self.create_dm().username, password=TEST_PASSWORD)
        self.assertEqual(self.restore(deleted, client=game_master).status_code, 302)
        deleted.refresh_from_db()
        self.assertFalse(deleted.is_deleted)

    def test_no_guest_session_is_never_refused_a_restore(self):
        self.assertIsNone(guest_restore_blocker(""))


# --------------------------------------------------------------- journey


class GuestJourneyTest(GuestClientMixin):
    """Land, muster, start, fight — with no account and no passphrase."""

    def test_a_guest_reaches_the_arena_and_is_told_where_they_stand(self):
        response = self.client.get(reverse("battle:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You are playing as a guest")
        self.assertContains(response, escape(refusal_words().guest_notes.keep))
        self.assertContains(response, reverse("login"))

    def test_browsing_the_list_issues_no_guest_key(self):
        """A key is minted where ownership begins, not where looking does."""
        self.client.get(reverse("battle:list"))
        self.assertEqual(self.guest_key(), "")

    def test_a_guest_starts_a_battle_and_runs_it(self):
        battle = self.start_draft_as_guest()
        self.assertIsNone(battle.created_by_id)
        self.assertEqual(battle.guest_key, self.guest_key())
        detail = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'id="advance-turn"')
        advanced = self.client.post(reverse("battle:advance", args=[battle.pk]))
        self.assertEqual(advanced.status_code, 200)
        battle.refresh_from_db()
        self.assertEqual(battle.turn_number, 1)
        self.assertTrue(battle.events.exists())

    def test_a_guest_may_restart_and_rename_in_their_own_battle(self):
        battle = self.start_draft_as_guest()
        self.client.post(reverse("battle:advance", args=[battle.pk]))
        row = battle.combatants.first()
        renamed = self.client.post(
            reverse("battle:rename", args=[battle.pk]),
            {"combatant_id": row.pk, "name": "Torin Blackbriar"},
            content_type="application/json",
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(
            self.client.post(reverse("battle:restart", args=[battle.pk])).status_code,
            200,
        )

    def test_a_guest_takes_a_seat_and_plays_the_figure_themselves(self):
        draft = self.open_draft()
        self.muster_two_fighters(draft)
        self.client.post(
            reverse("battle:setup-add", args=[draft.pk]), {"kind": "open_seat"}
        )
        self.client.post(
            reverse("battle:setup-start", args=[draft.pk]), {"name": "Seated Bout"}
        )
        battle = Battle.objects.get(name="Seated Bout")
        self.assertEqual(battle.status, Battle.STATUS_LOBBY)
        seat = battle.combatants.get(is_open_seat=True)
        lobby = self.client.get(reverse("battle:detail", args=[battle.pk]))
        self.assertContains(lobby, "Sign in")
        self.assertContains(lobby, escape(refusal_words().guest_notes.claim_character))
        # A refused claim is answered at the endpoint's address, which takes
        # only a post: signing in from it comes back to the lobby (#573).
        refused = self.client.post(
            reverse("battle:seat-claim", args=[battle.pk, seat.pk]),
            {"character_id": "1"},
        )
        lobby_address = reverse("battle:detail", args=[battle.pk])
        self.assertContains(
            refused, f"?next={lobby_address}&amp;chosen=1", status_code=400
        )
        self.assertNotContains(refused, f"?next={lobby_address}seats", status_code=400)
        claimed = self.client.post(
            reverse("battle:seat-claim", args=[battle.pk, seat.pk]),
            {"archetype": "archer"},
        )
        self.assertEqual(claimed.status_code, 302)
        seat.refresh_from_db()
        self.assertIsNone(seat.player_id)
        self.assertIsNone(seat.character_id)
        self.assertEqual(seat.guest_key, self.guest_key())
        self.assertTrue(seat.snapshot_json)
        # The claimed seat is no longer on offer to the next passer-by.
        stranger = Client()
        offered = stranger.get(reverse("battle:detail", args=[battle.pk]))
        self.assertNotContains(offered, words().lobby.take_place)
        # Ready, then start: the guest's own seat survives the lobby close.
        self.client.post(
            reverse("battle:seat-ready", args=[battle.pk, seat.pk]), {"ready": "1"}
        )
        self.client.post(reverse("battle:start", args=[battle.pk]))
        battle.refresh_from_db()
        self.assertEqual(battle.status, Battle.STATUS_SETUP)
        self.assertTrue(battle.combatants.filter(pk=seat.pk).exists())

    def test_an_unclaimed_seat_still_leaves_the_roster_at_the_start(self):
        draft = self.open_draft()
        self.muster_two_fighters(draft)
        self.client.post(
            reverse("battle:setup-add", args=[draft.pk]), {"kind": "open_seat"}
        )
        self.client.post(
            reverse("battle:setup-start", args=[draft.pk]), {"name": "Empty Seat"}
        )
        battle = Battle.objects.get(name="Empty Seat")
        self.client.post(
            reverse("battle:start", args=[battle.pk]), {"open_places": "1"}
        )
        self.assertFalse(battle.combatants.filter(is_open_seat=True).exists())

    def test_signing_in_from_a_refused_begin_comes_back_to_the_setup(self):
        """The answer to a refused Begin is drawn at an address that takes
        only a post (tarmar-studio #573)."""
        draft = self.open_draft()
        refused = self.client.post(reverse("battle:setup-start", args=[draft.pk]))
        self.assertEqual(refused.status_code, 400)
        setup = reverse("battle:setup", args=[draft.pk])
        came_back = re.findall(r'\?next=([^"&]*)&amp;chosen=1', refused.text)
        self.assertTrue(came_back)
        self.assertEqual(set(came_back), {setup})
        self.assertEqual(self.client.get(setup).status_code, 200)


class GuestListScopeTest(GuestClientMixin):
    """What a viewer is offered is narrower than what they may open."""

    def test_a_guest_is_offered_their_own_battles_only(self):
        mine = self.start_draft_as_guest(name="Mine")
        other_client = Client()
        theirs = self.start_draft_as_guest(name="Theirs", client=other_client)
        dm_battle = create_battle(self.create_dm(), name="DM Pit", count=2, seed=2)
        response = self.client.get(reverse("battle:list"))
        self.assertContains(response, mine.name)
        self.assertNotContains(response, theirs.name)
        self.assertNotContains(response, dm_battle.name)

    def test_a_signed_in_player_is_not_offered_a_guests_battle_but_may_open_it(self):
        guest_battle = self.start_draft_as_guest(name="Anon Bout")
        player_client = Client()
        player = self.create_player()
        player_client.force_login(player)
        listing = player_client.get(reverse("battle:list"))
        self.assertNotContains(listing, guest_battle.name)
        opened = player_client.get(reverse("battle:detail", args=[guest_battle.pk]))
        self.assertEqual(opened.status_code, 200)

    def test_a_dm_is_offered_everything_including_guest_battles(self):
        guest_battle = self.start_draft_as_guest(name="Anon Bout")
        dm_client = Client()
        dm_client.force_login(self.create_dm())
        listing = dm_client.get(reverse("battle:list"))
        self.assertContains(listing, guest_battle.name)


class GuestAdoptionTest(GuestClientMixin):
    """Registering keeps the battle you were already playing."""

    def test_registering_adopts_the_battle_the_seat_and_the_draft(self):
        battle = self.start_draft_as_guest(name="Kept Bout")
        draft = self.open_draft()
        self.assertNotEqual(self.guest_key(), "")
        response = self.client.post(
            reverse("register"),
            {
                "username": "newcomer",
                "password1": TEST_PASSWORD,
                "password2": TEST_PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 302)
        battle.refresh_from_db()
        draft.refresh_from_db()
        self.assertEqual(battle.created_by.username, "newcomer")
        self.assertEqual(battle.guest_key, "")
        self.assertEqual(draft.created_by.username, "newcomer")
        self.assertNotIn(GUEST_KEY_SESSION_FIELD, self.client.session)
        # And it is now on their list, where a guest battle would not be.
        listing = self.client.get(reverse("battle:list"))
        self.assertContains(listing, "Kept Bout")
        self.assertNotContains(listing, "You are playing as a guest")

    def test_signing_in_adopts_a_guest_seat(self):
        dm = self.create_dm()
        battle = create_battle(dm, name="Public Lobby", count=1, seed=9, player_seats=1)
        seat = battle.combatants.get(is_open_seat=True)
        claim_seat(battle.pk, seat.pk, None, guest_key="visitor", archetype="archer")
        session = self.client.session
        session[GUEST_KEY_SESSION_FIELD] = "visitor"
        session.save()
        player = self.create_player()
        self.client.post(
            reverse("login"),
            {"username": player.username, "password": TEST_PASSWORD},
        )
        seat.refresh_from_db()
        self.assertEqual(seat.player_id, player.pk)
        self.assertEqual(seat.guest_key, "")

    def test_adoption_never_gives_one_person_two_seats_in_a_battle(self):
        dm = self.create_dm()
        battle = create_battle(dm, name="Two Seats", count=1, seed=10, player_seats=2)
        first, second = list(battle.combatants.filter(is_open_seat=True))
        player = self.create_player()
        claim_seat(battle.pk, first.pk, player, archetype="archer")
        claim_seat(battle.pk, second.pk, None, guest_key="visitor", archetype="wizard")
        session = self.client.session
        session[GUEST_KEY_SESSION_FIELD] = "visitor"
        session.save()
        self.client.post(
            reverse("login"),
            {"username": player.username, "password": TEST_PASSWORD},
        )
        second.refresh_from_db()
        self.assertIsNone(second.player_id)
        self.assertEqual(second.guest_key, "visitor")

    def test_adoption_saves_no_characters(self):
        before = Character.objects.count()
        self.start_draft_as_guest(name="Kept Bout")
        self.client.post(
            reverse("register"),
            {
                "username": "newcomer",
                "password1": TEST_PASSWORD,
                "password2": TEST_PASSWORD,
            },
        )
        self.assertEqual(Character.objects.count(), before)


class ActorEdgeTest(BaseTestCase):
    """The small no-op paths, asserted rather than assumed."""

    def test_holds_seat_is_false_for_no_seat_at_all(self):
        player = self.create_player()
        self.assertFalse(Actor(user=player, guest_key="").holds_seat(None))
        self.assertFalse(Actor(user=None, guest_key="k").holds_seat(None))

    def test_adopting_with_no_guest_key_moves_nothing(self):
        from battle.adoption import adopt_guest_rows

        counts = adopt_guest_rows(self.create_player(), "")
        self.assertEqual(counts, {"battles": 0, "drafts": 0, "seats": 0})

    def test_a_login_without_a_request_is_ignored(self):
        """``user_logged_in`` carries ``request=None`` when something signs a
        user in outside a request (a management command, a test helper)."""
        from battle.adoption import adopt_on_login

        self.assertIsNone(
            adopt_on_login(sender=None, request=None, user=self.create_player())
        )

    def test_signing_in_with_no_guest_battles_is_a_no_op(self):
        player = self.create_player()
        response = self.client.post(
            reverse("login"),
            {"username": player.username, "password": TEST_PASSWORD},
        )
        self.assertEqual(response.status_code, 302)
