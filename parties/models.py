"""Parties: characters band together (issue #274).

A ``Party`` is a public object — any registered user can see any party —
whose roster is a set of :class:`PartyMembership` rows pointing at Character
rows. The membership is deliberately looser than character visibility:

- The party OWNER adds members, drawn from the characters they can read
  (:func:`characters.models.characters_visible_to` — their own plus any
  public one; everything for a DM/admin). Added characters join
  immediately; there is no acceptance step (Spencer's ruling on #274).
- The party owner (or a DM/admin) removes any member.
- A character's OWNER can always withdraw their character from any party,
  whether or not they can otherwise touch the party (ruling: withdraw
  always wins).

Membership survives the member character going private or being
soft-deleted: the roster keeps the row, but every reader the character is
no longer visible to — the party owner included — sees it name-only (see
``PartyDetailView``). The rule has one statement: anything on a roster row
beyond the character's name goes through ``characters_visible_to``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models, transaction
from django.db.models import Count, Q, QuerySet
from django.urls import reverse

from common.helpers import is_owner_or_manager

from .refusal_words import refusal_words

if TYPE_CHECKING:
    from accounts.models import User
    from characters.models import Character


class Party(models.Model):
    """A named band of characters, owned by the user who formed it."""

    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="parties_owned",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Disbanding is a soft delete (issue #339, item 18), as it is for
    # characters and battles: the party and its roster rows stay, it drops
    # off the list and its page, and restore puts it back. The members'
    # characters are never touched either way.
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "parties"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("parties:detail", kwargs={"pk": self.pk})

    @property
    def experience_summary(self):
        """Aggregate of the roster's experience levels, for display and for
        #276's hook generator.

        Levels are ``Character.level`` (1–10, derived from ``total_xp``).
        Every non-soft-deleted member counts, private ones included — the
        aggregate names no character, so it leaks nothing a name-only
        roster row doesn't already show. Soft-deleted members are out of
        play and are skipped.

        Returns ``None`` for an empty (or all-deleted) roster, else a dict
        with ``count``, ``average_level`` (a float, one decimal's worth of
        precision left to the display layer), ``min_level``, and
        ``max_level``.
        """
        levels = [
            membership.character.level
            for membership in self.memberships.select_related("character")
            if not membership.character.is_deleted
        ]
        if not levels:
            return None
        return {
            "count": len(levels),
            "average_level": sum(levels) / len(levels),
            "min_level": min(levels),
            "max_level": max(levels),
        }


class PartyMembership(models.Model):
    """One character's seat in one party.

    A character may sit in any number of parties, but only once in each
    (the unique constraint). ``added_by`` is provenance — who put the
    character here — and survives that user's deletion as NULL rather than
    taking the membership with it.
    """

    party = models.ForeignKey(
        Party, on_delete=models.CASCADE, related_name="memberships"
    )
    character = models.ForeignKey(
        "characters.Character",
        on_delete=models.CASCADE,
        related_name="party_memberships",
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="party_members_added",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["added_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["party", "character"], name="unique_party_character"
            )
        ]

    def __str__(self):
        return f"{self.character.name} in {self.party.name}"


def can_manage_party(user, party) -> bool:
    """The one statement of party-management power: the party's owner, or a
    DM/admin (``common.helpers.is_owner_or_manager``, the same rule
    ``_can_edit_object`` applies to objects owned through ``user``).

    Managing covers editing the party's name/description, adding members,
    and removing any member. It does NOT gate withdrawal — see
    :func:`can_remove_membership`.
    """
    return is_owner_or_manager(user, party.owner)


def manageable_parties(user):
    """:func:`can_manage_party` as a queryset: every party for a DM/admin,
    otherwise the ones ``user`` owns. Edit, autosave, disband and restore
    fetch through it, so a party the reader may not manage is a 404."""
    if user.can_manage_users:
        return Party.objects.all()
    return Party.objects.filter(owner=user)


def can_remove_membership(user, membership) -> bool:
    """May ``user`` strike this roster row?

    Two doors: party management (:func:`can_manage_party`), and character
    ownership — a character's owner can always pull their character out of
    any party, even a private or soft-deleted character (the withdraw-
    always-wins ruling; ownership needs no visibility check).
    """
    return can_manage_party(user, membership.party) or (
        membership.character.user == user
    )


def addable_characters(user):
    """The Character rows ``user`` may seat in a party they manage.

    Exactly the characters they can read — their own (public or private)
    plus any public one; everything for a DM/admin — so the add rule is
    the read rule, stated once in ``characters_visible_to``. Soft-deleted
    characters are out with the rest of the invisible.
    """
    from characters.models import characters_visible_to

    # A party musters into battle, so an incomplete character -- one still
    # missing attributes or its Fatigue roll -- cannot join (issue #571).
    return characters_visible_to(user).playable()


def seat_character(
    party: Party, character_id: int, *, by: User
) -> tuple[Character, bool]:
    """Seat one character in a party: the one way a membership is made. (The
    adventure dashboard's Undo writes one it took away again as it was, holding
    the same lock: ``expeditions.kept``.)

    The character is one ``by`` may add (:func:`addable_characters`), and
    its row is locked from that read to the write. A character can be
    soft-deleted while it is being added: on its own sheet, or by the
    adventure dashboard when it retires a person nobody has taken up
    (``expeditions.services.retire_generated``, which locks the same row,
    tarmar-studio #427). Unlocked, an add that read the character a moment
    before such a delete left a membership on a deleted character. Locked,
    one waits for the other: the add finds the character gone, or the delete
    finds it in a party and leaves it.

    Args:
        party: The party.
        character_id: The character's primary key.
        by: The account adding, recorded on the membership.

    Returns:
        The character, and whether it was added now; False for one already
        in the party.

    Raises:
        Character.DoesNotExist: ``by`` may not add that character, or there
            is none: a deleted one among them.
    """
    with transaction.atomic():
        character = addable_characters(by).locked().get(pk=character_id)
        # get_or_create rather than create: it absorbs the duplicate-post
        # race atomically (its internal savepoint keeps an IntegrityError
        # from poisoning the surrounding transaction).
        _membership, created = PartyMembership.objects.get_or_create(
            party=party, character=character, defaults={"added_by": by}
        )
    return character, created


def live_parties():
    """Every party not disbanded (issue #971).

    What any list outside the parties pages offers, and what the endpoint
    behind it takes: battle setup's party picker and its import, and the hook
    generator's picker, page and command. A disbanded party is on none of
    them until it is restored; only its owner or a Game Master sees it, on the
    party list, to restore it.
    """
    return Party.objects.filter(is_deleted=False)


def listed_parties() -> QuerySet[Party]:
    """The live parties as a list shows them, newest first.

    Each carries ``member_count``, the number of rows on its roster: every
    membership, the ones a reader sees name-only included, as the roster
    itself shows them. The party list and the journal's box (issue #312) both
    read this, so the two count a roster alike and order parties alike. The pk
    breaks a tie in ``created_at``, so a row stays on one page (issue #950).

    Returns:
        :func:`live_parties`, annotated and ordered.
    """
    return (
        live_parties()
        .annotate(member_count=Count("memberships"))
        .order_by("-created_at", "-pk")
    )


def parties_of(user: User) -> QuerySet[Party]:
    """The live parties ``user`` formed or whose roster holds a character of
    theirs (#312).

    What the journal lists as the player's parties. A party is the player's
    when they formed it, even with none of their own characters on it yet, or
    when its roster holds one of their characters, whoever formed it (Spencer,
    on PR #323). The reader's role adds nothing, so a Game Master's journal
    lists the parties they formed or their own characters are in, as a
    player's does. Which parties anyone may open is the same for every
    signed-in account: every party not disbanded. :func:`live_parties` states
    it for this list and the party list, and the party pages apply the same
    test to the one party they fetch, so nothing listed here fails to open
    for its reader, and a disbanded party is not here.

    The membership counts whatever became of the character since: one that
    went private or was deleted keeps its roster row (the module's ruling),
    and its owner still withdraws it from the party's page, so the party
    stays among theirs.

    Args:
        user: The signed-in account.

    Returns:
        :func:`listed_parties`, narrowed to those parties. One query, with
        nothing read per party.
    """
    own_memberships = PartyMembership.objects.filter(character__user=user)
    return listed_parties().filter(
        Q(owner=user) | Q(pk__in=own_memberships.values("party_id"))
    )


def disbanded_refusal(party: Party) -> str:
    """Why a disbanded party chosen by hand (a crafted id) is refused (#971)."""
    return refusal_words().models.disbanded.format(party=party.name)
