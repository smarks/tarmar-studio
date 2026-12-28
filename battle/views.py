"""Battle simulator views.

Since issue #250 authenticated players get in beside the DM — to find open
lobbies on the list page, claim and ready a seat in an open battle, and,
once seated, follow the battle and choose their own combatant's turn
actions. The spectator flow completes the picture: every battle is
*readable* by every signed-in user — arena, roster, event log, who the turn
waits on — while what a viewer may *change* is enforced endpoint by
endpoint and never by hiding buttons alone.

Issue #305 takes the last door off: the arena is playable with no account
at all. Two things changed in this module for it, and neither is a
loosening of who may touch what.

First, control moved from *role* to *ownership*. Creation and battle
control (advance, restart, rename, start) used to test ``can_manage_users``
— which, once anyone can start a battle, would have meant nobody could run
the battle they had just made. They now ask ``battle.access.can_control``:
the DM runs everything, and everyone else runs what they made. Nobody
gained a say over anybody else's battle.

Second, identity is an ``Actor`` rather than a ``User``, because half of
the visitors no longer have one. Every ownership comparison goes through
``battle.access`` for a reason worth remembering: ``seat.player_id ==
user.pk`` is ``None == None`` for an anonymous viewer looking at an
unclaimed seat.

What a guest may not do — seat a saved character, import a party, keep a
character — is refused here *and* said on the page, at the control it
applies to, with the way out (``guest_notes`` below). A limit a visitor
discovers by a control quietly not being there is a bug.
"""

import functools
import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import groupby

from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.db.models import BooleanField, Count, Exists, Max, OuterRef, Q, Value
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import conditional_escape, format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import capfirst
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import DetailView, ListView

from bestiary.generation import DIFFICULTY_BANDS
from bestiary.models import CATEGORY_CHOICES, Beast
from characters.constants import CHARACTER_NAME_CHARACTERS, too_long
from common.breadcrumbs import BreadcrumbMixin, step, trail
from common.decorators import internal_errors_logged
from common.helpers import (
    _json_error,
    _parse_json_body,
    column_length,
    database_integer,
    request_theme,
    wants_json,
    whole_number,
)
from common.mixins import ActivePageMixin
from common.pagination import PAGE_SIZE, query_without
from common.pickers import NO_SUCH_PICKER, asked_for, picker_body_response
from common.rate_limit import too_many_requests_json
from common.refusal_words import refusal_words as common_refusal_words
from common.seeds import InvalidSeed, parse_seed
from common.templatetags.page_address import PAGE_ADDRESS

from . import (
    agreement,
    battle_result,
    control,
    magic_bounds,
    profiles,
    push_menu,
    turn_menu,
    working_grants,
)
from .access import (
    Actor,
    actor_of,
    can_control,
    claimed_seat_q,
    commands_foes,
    decides_for,
    default_battle_name,
    deletable_battles,
    deleted_battles,
    detail_visible_ids,
    listable_battles,
    own_drafts,
    plays,
    readable_battles,
    seat_is_held,
)
from .adaptation import NO_MODELLED_ATTACK_NOTE, beast_attack
from .engine import hexes
from .figure_rulings import FigureRuling
from .generation import ARCHETYPES
from .limits import (
    charge_guest_creation,
    guest_creation_blocker,
    guest_restore_blocker,
)
from .log_lines import phases_newest_first, readable_log, turn_so_far
from .magic_rules import magic_rules
from .models import SEED_RANGE, Battle, BattleCombatant, BattleDraft, BattleEvent
from .persistence import (
    CLASSIC_PROFILE,
    PROFILE_CHOICES,
    TARMAR_PROFILE,
    storable_profile,
)
from .pickers import SETUP_PICKER_KINDS, claim_picker, setup_picker
from .refusal_words import refusal_words
from .refusals import BattleRefusal, RosterChanged
from .return_links import battle_address, dashboard_way_back, expedition_left
from .services import (
    BARE_HANDED_KEY,
    BEAST_ENTRY,
    CHARACTER_ENTRY,
    FIGHTER_ENTRY,
    MAX_COMBATANTS,
    MAX_TEAM_NAME,
    MENU_TOKEN_KEY,
    MIN_COMBATANTS,
    NO_MENU_SENT,
    OPEN_SEAT_ENTRY,
    RANDOM_BEAST_ENTRY,
    DraftPlayers,
    StalePools,
    add_draft_entry,
    add_draft_team,
    advance_turn,
    bare_handed_line,
    claim_seat,
    claimable_characters,
    dead_seats,
    held_by_another,
    import_party_into_draft,
    may_surrender,
    quick_start,
    quick_start_missing_character,
    record_player_action,
    release_seat,
    remove_draft_entry,
    remove_draft_team,
    rename_combatant,
    resnapshot_pools,
    restart_battle,
    results_recorded,
    return_seat,
    runs_the_seats,
    seatable_characters,
    set_combatant_control_mode,
    set_draft_entry_player,
    set_entry_team,
    set_hth_agreement,
    set_magic_bounds_lifted,
    set_seat_ready,
    set_working_granted,
    stale_pools,
    stale_pools_refusal,
    start_battle,
    start_draft,
    surrender,
    surrender_ends_battle,
    take_seat,
    take_up_refusal,
    take_up_seat,
    with_stored_shift_readings,
    withdrawn_from_session,
)
from .wording import (
    HthAgreementWords,
    MagicBoundsWords,
    WorkingGrantsWords,
    battle_list_lede,
    game_master_name,
    listed,
    listed_markup,
    name_of,
    words,
)

#: The setup form's seed bound: the battle's own range (``SEED_RANGE``).
MAX_SEED = SEED_RANGE

#: The battle page's template, named once. ``BattleDetailView`` renders it
#: and so does :func:`_detail_with_error`, which re-renders the page under a
#: refused post (#339, item 2).
BATTLE_DETAIL_TEMPLATE = "battle/battle_detail.html"

#: The spellings a checkbox or a form-posted flag arrives as. A browser sends
#: "on" for a checked box, script tends to send "1" or "true", and all three
#: mean the same thing to every endpoint that reads one.
TRUTHY_FORM_VALUES = frozenset({"1", "true", "on"})


def _form_flag(value) -> bool:
    """Whether a form or JSON field carries a yes.

    Args:
        value: The raw field, of any type; ``None`` and absent both read as
            no.
    """
    return str(value or "").strip().lower() in TRUTHY_FORM_VALUES


def _actor_and_readable_battle(
    request, pk, *, claim: bool = False
) -> tuple[Actor, Battle]:
    """This request's actor and the battle at ``pk``, or raise ``Http404``.

    Every battle endpoint starts here: identify the viewer, then look the
    battle up *through* what that viewer may read, so a battle they may not
    open is indistinguishable from one that does not exist.

    Args:
        request: The request.
        pk: The battle's primary key, from the URL.
        claim: Passed to :func:`battle.access.actor_of` -- mint a guest key
            for a visitor who does not have one yet. Only the endpoints that
            let a guest take an action need it.

    Returns:
        The actor, and the battle they may read.
    """
    actor = actor_of(request, claim=claim)
    return actor, get_object_or_404(readable_battles(actor), pk=pk)


def _figure_refusal(
    actor: Actor, battle: Battle, combatant: BattleCombatant
) -> str | None:
    """Why ``actor`` may not act for ``combatant``, or ``None`` when they may.

    The one rule is :func:`battle.access.decides_for` (#308, #180); this
    only picks the sentence. A held seat belongs to its holder, and a Game
    Master may override; an unseated figure is the runner's, except in a
    Games Master session's fight, whose foes are a Game Master's (#762).

    Args:
        actor: Who is acting.
        battle: The battle.
        combatant: The figure acted for.

    Returns:
        The configured refusal, or ``None``.
    """
    if decides_for(actor, battle, combatant):
        return None
    if seat_is_held(combatant):
        return refusal_words().views.seat_belongs_to_holder
    if can_control(actor, battle):
        return refusal_words().views.foes_belong_to_game_master
    return refusal_words().views.combatant_control_denied


def _control_denied(actor: Actor, battle: Battle) -> JsonResponse | None:
    """The 403 to return when ``actor`` may not run ``battle``, else ``None``.

    The rule is :func:`battle.access.can_control` -- the DM runs everything,
    everyone else runs what they made -- which this does not restate.
    """
    if can_control(actor, battle):
        return None
    return _json_error(refusal_words().views.control_denied, status=403)


logger = logging.getLogger(__name__)


class BattleListView(
    BreadcrumbMixin,
    ActivePageMixin,
    ListView,
):
    """Everyone's way in — now including people with no account (#305).

    Every row carries the action its viewer has a right to: Join an open
    lobby, Play a battle they hold a seat in, Watch anything else. The seat
    annotations feed the lobby rows' "N of M seats claimed" state;
    ``viewer_seated`` picks the verb.

    What a viewer is *offered* here is narrower than what they may open
    (``battle.access.listable_battles`` says why: battle names are free
    text and creation is now an unauthenticated write, so the list is not a
    public wall). A guest sees the battles they made; a link still opens
    anything ``readable_battles`` allows.
    """

    breadcrumb_label = "Battles"

    def get_breadcrumb(self, context):
        # On a classic-arena host this list IS the front page, and a front
        # page shows no trail -- the convention the studio home already
        # follows. The check reads the theme, never the hostname (#269).
        if request_theme(self.request).landing_url_name == "battle:list":
            return []
        return super().get_breadcrumb(context)

    model = Battle
    template_name = "battle/battle_list.html"
    context_object_name = "battles"
    active_page = "battles"
    # Paged like the other lists (#795): every battle ever made, deleted
    # ones aside, is on this list.
    paginate_by = PAGE_SIZE

    #: ``?show=`` values the status filter offers, and the queryset each
    #: names. One table, so the links, the <select> and the filter itself
    #: cannot drift apart (#339, item 5).
    SHOW_ALL = "all"
    SHOW_LOBBY = "lobby"
    SHOW_RUNNING = "running"
    SHOW_OVER = "over"
    SHOW_DELETED = "deleted"
    SHOW_CHOICES = [
        (SHOW_ALL, "All battles"),
        (SHOW_LOBBY, "Open lobbies"),
        (SHOW_RUNNING, "Under way"),
        (SHOW_OVER, "Finished"),
        (SHOW_DELETED, "Deleted"),
    ]
    SHOW_FILTERS = {
        SHOW_LOBBY: Q(status=Battle.STATUS_LOBBY),
        SHOW_RUNNING: Q(
            status__in=[
                Battle.STATUS_SETUP,
                Battle.STATUS_PAUSED,
                Battle.STATUS_AWAITING,
            ]
        ),
        SHOW_OVER: Q(status__in=[Battle.STATUS_FINISHED, Battle.STATUS_STALEMATE]),
    }

    def show_filter(self) -> str:
        """Which ``?show=`` bucket this request asked for, defaulting to all."""
        requested = (self.request.GET.get("show") or "").strip().lower()
        valid = {value for value, _label in self.SHOW_CHOICES}
        return requested if requested in valid else self.SHOW_ALL

    def get_queryset(self):
        actor = actor_of(self.request)
        open_seats = Q(combatants__is_open_seat=True)
        show = self.show_filter()
        # The deleted bucket is a different queryset, not a filter over the
        # live one: a soft-deleted battle is off the list by construction,
        # and only whoever may put it back is shown it.
        battles = (
            deleted_battles(actor)
            if show == self.SHOW_DELETED
            else listable_battles(actor)
        )
        status_filter = self.SHOW_FILTERS.get(show)
        if status_filter is not None:
            battles = battles.filter(status_filter)
        return battles.annotate(
            seat_total=Count("combatants", filter=open_seats),
            seat_claimed=Count(
                "combatants", filter=open_seats & claimed_seat_q("combatants__")
            ),
            viewer_seated=Exists(
                BattleCombatant.objects.filter(
                    actor.seat_filter(), battle=OuterRef("pk")
                )
            ),
            # Whether this viewer runs the row's battle (#339, item 6). The
            # verb column used to ask ``user.can_manage_users`` alone, so a
            # player looking at the battle they made themselves was offered
            # "Watch" — the one verb that is never true of an owner.
            viewer_owns=Exists(deletable_battles(actor).filter(pk=OuterRef("pk")))
            if actor.user is not None or actor.guest_key
            else Value(False, output_field=BooleanField()),
        ).order_by("-created_at", "-pk")
        # Stated, not left to Meta.ordering: the Count annotations group the
        # query, and a grouped query drops the model's default order, so the
        # paged list came back in no order at all -- the newest battle could
        # land on the last page, and a row could repeat or go missing
        # between pages (#795).

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        actor = actor_of(self.request)
        # The status filter (#339, item 5): which bucket is showing, and the
        # links to the others. Part of the page, read back off the URL, so a
        # reload and a shared link land on the same list.
        context["show"] = self.show_filter()
        context["show_choices"] = self.SHOW_CHOICES
        # The pager's links keep the status filter (#795).
        context["list_query"] = query_without(self.request, "page")
        # The list page carries only the way in (#271): a New battle button
        # and any drafts still on the desk — the setup itself has a page of
        # its own. Everyone gets both now, guests included (#305).
        context["drafts"] = own_drafts(actor)
        context["is_guest"] = actor.is_guest
        context["guest_keep_note"] = refusal_words().guest_notes.keep
        # What a battle is, and the empty list's words (tarmar-studio #200).
        context["list_words"] = words().battle_list
        context["list_lede"] = battle_list_lede()
        context["setup_words"] = words().battle_setup
        # Why the New battle button is disabled, when it is. Rendered from
        # the same sentence the create endpoint refuses on, so the page
        # cannot promise something the server will decline.
        creation_block = (
            guest_creation_blocker(self.request, actor.guest_key)
            if actor.is_guest
            else None
        )
        context["creation_blocker"] = (
            creation_block.sentence if creation_block is not None else None
        )
        # Which deleted battles a guest at the cap may not put back (#396),
        # and why: the Restore buttons are disabled from the same answer the
        # restore endpoint refuses on.
        restore_block = (
            guest_restore_blocker(actor.guest_key)
            if actor.is_guest and context["show"] == self.SHOW_DELETED
            else None
        )
        context["restore_blocked_ids"] = (
            restore_block.battle_ids if restore_block is not None else frozenset()
        )
        context["restore_refusal"] = (
            restore_block.refusal.sentence
            if restore_block is not None and restore_block.battle_ids
            else ""
        )
        return context


# ------------------------------------------------------------------- setup


def _own_draft_or_404(request, pk) -> BattleDraft:
    """This actor's draft, or 404 — drafts are private to whoever opened one.

    Ownership, not role (#305): a draft belongs to the account that opened
    it, or to the guest session that did. A DM has no special read here —
    somebody else's half-built muster is nobody's business.
    """
    actor = actor_of(request)
    return get_object_or_404(own_drafts(actor), pk=pk)


#: How long a battle's name may be: its column's own length, which the terms
#: field's maxlength and the refusal below both read (issue #938).
BATTLE_NAME_MAX_LENGTH = column_length(Battle, "name")


def _clean_draft_name(value) -> str:
    name = str(value or "").strip()
    refusal = too_long("Name", name, BATTLE_NAME_MAX_LENGTH)
    if refusal:
        raise BattleRefusal(refusal)
    return name


def _clean_draft_seed(value) -> int | None:
    try:
        seed = parse_seed(value or "")
    except InvalidSeed as invalid:
        raise BattleRefusal(str(invalid)) from None
    if seed is None:
        return None
    if not 0 <= seed < MAX_SEED:
        raise BattleRefusal(
            refusal_words().views.seed_out_of_range.format(highest=MAX_SEED - 1)
        )
    return seed


def _clean_draft_profile(value) -> str:
    profile = str(value or TARMAR_PROFILE).strip()
    if profile not in dict(PROFILE_CHOICES):
        raise BattleRefusal(refusal_words().views.unknown_rules_profile)
    return profile


#: The draft fields the terms stage edits, with their validators. Each
#: validator returns the value to store, raising BattleRefusal with a
#: user-facing message otherwise. One table serves both writers — the
#: autosave endpoint and the start-time merge — so they cannot drift.
DRAFT_FIELD_CLEANERS = {
    "name": _clean_draft_name,
    "seed": _clean_draft_seed,
    "rules_profile": _clean_draft_profile,
    "auto_start": _form_flag,
    # A Game Master's choice that the battle counts (#750, #751); stored for a
    # player too, and ignored when their battle is made (draft_create_kwargs).
    "writes_to_records": _form_flag,
}


def _apply_draft_terms(draft: BattleDraft, data) -> None:
    """Store the terms fields present in ``data`` on the draft.

    Raises:
        BattleRefusal: with the first field's user-facing message.
    """
    changed = []
    for field, cleaner in DRAFT_FIELD_CLEANERS.items():
        if field in data:
            setattr(draft, field, cleaner(data.get(field)))
            changed.append(field)
    if changed:
        # Its own savepoint: a save that finds the row gone raises NotUpdated,
        # and inside a caller's transaction that failed write would otherwise
        # leave the whole transaction unusable (#832).
        with transaction.atomic():
            draft.save(update_fields=[*changed, "updated_at"])


def _beast_muster_note(beast: Beast) -> str:
    """The muster row's one line about a beast: what it is, and how it fights.

    A beast whose catalog entry names no rollable damage is fought with the
    published Bare-Handed Damage table instead, and the muster says so
    (#645). It used to print only the category and the ST, so a DM adding a
    Troll had nothing on screen telling them the figure they were about to
    seat would not hit like the Troll on the catalog page.
    """
    line = f"{beast.get_category_display()} — ST {beast.strength}"
    if beast_attack(beast).substituted:
        return f"{line} — {NO_MODELLED_ATTACK_NOTE}"
    return line


#: Between a random beast's filters in its roster note.
RANDOM_BEAST_FILTER_SEPARATOR = ", "


def _player_choices(
    players: DraftPlayers, entry: dict, owner_name: str, viewer_id: int | None
) -> list[dict]:
    """A roster line's "Played by" menu: exactly what it is offered (#338).

    Args:
        players: The draft's :class:`battle.services.DraftPlayers`.
        entry: The roster line.
        owner_name: The saved character's owner's username, for a character
            line; ``""`` otherwise.
        viewer_id: The account reading the page; the draft's maker.

    Returns:
        One ``{"value", "label", "selected"}`` per choice, in the order
        :func:`battle.services.offered_plays` gives them. The AI and the
        maker are named as the battle page's menus name them
        (:func:`battle.control.ai_choice_label`,
        :func:`battle.control.you_choice_label`), the owner too when that is
        the maker; any other owner is named.
    """
    you = control.you_choice_label()
    owner_is_viewer = (
        viewer_id is not None
        and players.owners.get(entry.get("character_id")) == viewer_id
    )
    labels = {
        control.PLAYS_AI: control.ai_choice_label(),
        control.PLAYS_RUNNER: you,
        control.PLAYS_OWNER: you if owner_is_viewer else owner_name,
    }
    chosen = players.plays(entry)
    return [
        {"value": plays, "label": labels[plays], "selected": plays == chosen}
        for plays in players.offered(entry)
    ]


def _muster_rows(draft: BattleDraft, actor: Actor) -> list[dict]:
    """The draft's roster entries dressed for the muster-roll ledger.

    Character entries resolve to live rows *as this user may currently see
    them* — one that died or was deleted since it was added comes back
    flagged ``stale`` so the page can say why the battle will not start.
    Every line but an open place carries its "Played by" menu
    (``player_choices``, #338); an open place is played by whoever takes it,
    and a stale character's line, which blocks the start, has none.
    """
    roster = draft.roster_json or []
    players = DraftPlayers.of(draft, roster)
    viewer_id = actor.user.pk if actor.user is not None else None
    slugs = [entry.get("slug") for entry in roster if entry.get("kind") == BEAST_ENTRY]
    beasts = {beast.slug: beast for beast in Beast.objects.filter(slug__in=slugs)}
    character_ids = [
        entry.get("character_id")
        for entry in roster
        if entry.get("kind") == CHARACTER_ENTRY
    ]
    seatable = (
        seatable_characters(actor.user).select_related("user").in_bulk(character_ids)
    )
    rows = []
    for index, entry in enumerate(roster):
        kind = entry.get("kind")
        row = {
            "index": index,
            "kind": kind,
            "stale": False,
            "edit_target": None,
            "team": entry.get("team", ""),
            "player_choices": [],
        }
        if kind == FIGHTER_ENTRY:
            row["label"] = entry.get("archetype", "").title()
            row["note"] = words().battle_setup.fighter_note
        elif kind == BEAST_ENTRY:
            beast = beasts.get(entry.get("slug"))
            row["label"] = beast.name if beast else entry.get("slug", "?")
            row["note"] = (
                _beast_muster_note(beast)
                if beast
                else words().battle_setup.beast_gone_note
            )
            row["stale"] = beast is None
        elif kind == RANDOM_BEAST_ENTRY:
            row["label"] = words().battle_setup.random_beast_entry
            filters = [
                label
                for label in (
                    dict(CATEGORY_CHOICES).get(entry.get("category", "")),
                    entry.get("difficulty", "").title() or "",
                )
                if label
            ]
            row["note"] = (
                words().battle_setup.random_beast_note.format(
                    filters=RANDOM_BEAST_FILTER_SEPARATOR.join(filters)
                )
                if filters
                else words().battle_setup.random_beast_any_note
            )
        elif kind == CHARACTER_ENTRY:
            character = seatable.get(entry.get("character_id"))
            if character is None:
                row["label"] = words().battle_setup.unavailable_entry
                row["note"] = words().battle_setup.unavailable_note
                row["stale"] = True
            else:
                row["label"] = character.name
                row["note"] = (
                    words().battle_setup.saved_own_note
                    if actor.user is not None and character.user_id == actor.user.pk
                    else words().battle_setup.saved_other_note.format(
                        owner=character.user.username
                    )
                )
                row["edit_target"] = character.pk
                row["player_choices"] = _player_choices(
                    players, entry, character.user.username, viewer_id
                )
        else:
            row["label"] = words().battle_setup.open_place_entry
            row["note"] = words().battle_setup.open_place_note
        if kind in (FIGHTER_ENTRY, BEAST_ENTRY, RANDOM_BEAST_ENTRY):
            row["player_choices"] = _player_choices(players, entry, "", viewer_id)
        rows.append(row)
    return rows


@dataclass(frozen=True)
class CatalogBeastGroup:
    """One ``<optgroup>`` of the muster's beast picker (issue #706).

    Attributes:
        label: The category's display name.
        beasts: Its beasts, alphabetical.
    """

    label: str
    beasts: list[Beast]


def _catalog_beast_groups() -> list[CatalogBeastGroup]:
    """The catalog's beasts grouped by category, categories alphabetical.

    The picker was a single flat ``<select>`` of all 239, so choosing a beast
    you already had in mind meant scrolling past every ant. Grouping is the
    whole fix: a browser's own dropdown lets you jump between optgroups, and
    it costs no JavaScript and no second request (issue #706).

    Returns:
        One group per category that has at least one catalog beast.
    """
    grouped: dict[str, list[Beast]] = {}
    for beast in Beast.objects.filter(is_generated=False).order_by("name"):
        grouped.setdefault(beast.get_category_display(), []).append(beast)
    return [
        CatalogBeastGroup(label=label, beasts=beasts)
        for label, beasts in sorted(grouped.items())
    ]


#: The id of the line that says the roster is full, which every add button
#: greyed for it is described by (tarmar-studio #405).
ROSTER_FULL_ID = "setup-roster-full"


def _roster_full_context(total: int) -> dict:
    """Whether the roster is full, and what the page says while it is.

    The setup page and the shelf's picker body both grey their add buttons
    once the roster is full (#405): each button is described by one line,
    the refusal an add would meet with the way out after it, so the reason
    is on the page and not only in the count.

    Args:
        total: How many entries the roster holds.
    """
    full = total >= MAX_COMBATANTS
    line = (
        words().battle_setup.roster_full.format(
            full=refusal_words().services.muster_full.format(most=MAX_COMBATANTS)
        )
        if full
        else ""
    )
    return {"muster_full": full, "roster_full": line, "roster_full_id": ROSTER_FULL_ID}


def _setup_context(
    request,
    draft: BattleDraft,
    error: str | None = None,
    notice: str | None = None,
    error_field: str | None = None,
) -> dict:
    """Everything the setup page renders.

    Args:
        request: The request being answered.
        draft: The battle draft being set up.
        error: A refusal to show, or None.
        notice: A notice to show, or None.
        error_field: The terms field ``error`` belongs beside, when it is
            about one field rather than the page (issue #711). The template
            renders the sentence under that field and focuses it, instead of
            leaving the reader to find an empty box a screen and a half
            further down.

    Returns:
        The template context.
    """
    actor = actor_of(request)
    rows = _muster_rows(draft, actor)
    total = len(rows)
    teams = list(draft.teams_json or [])
    # The muster roll grouped for display (#275): one section per team in
    # ledger order, then the free-for-all pool. With no teams the pool is
    # the whole roll and renders headerless, exactly as before teams.
    muster_groups = [
        {
            "team": team,
            "rows": [row for row in rows if row["team"] == team],
        }
        for team in teams
    ]
    free_rows = [row for row in rows if row["team"] not in teams or not row["team"]]
    setup_words = words().battle_setup
    blockers = []
    if total < MIN_COMBATANTS:
        too_small = (
            setup_words.roster_too_small_one
            if total == 1
            else setup_words.roster_too_small
        )
        blockers.append(too_small.format(fewest=MIN_COMBATANTS, total=total))
    if any(row["stale"] for row in rows):
        blockers.append(setup_words.remove_unavailable)
    setup_url = reverse("battle:setup", args=[draft.pk])
    return {
        "setup_words": setup_words,
        "free_for_all": words().turn_panel.free_for_all,
        "error_field": error_field,
        # A resumed draft that already has a name is called by it (issue
        # #339, item 27); only an unnamed one is still a "New battle".
        "breadcrumb": trail(
            step("Battles", reverse("battle:list")), step(draft.name or "New battle")
        ),
        "active_page": "battles",
        "draft": draft,
        "muster_rows": rows,
        "teams": teams,
        "muster_groups": muster_groups,
        "free_rows": free_rows,
        # Parties are public objects (#274): every party is offered, and the
        # import itself skips the members this user cannot see. A guest is
        # offered none — a party is a saved team, and saving needs an
        # account (#305) — and is told so rather than shown an empty shelf.
        # A page at a time, newest first, with a search that reaches every
        # page (#864).
        "party_picker": setup_picker(draft, actor, "parties"),
        "is_guest": actor.is_guest,
        # The "This battle counts" choice is a Game Master's (#750, #751).
        "is_dm": actor.is_dm,
        "guest_notes": refusal_words().guest_notes,
        "notice": notice,
        "muster_total": total,
        # The count is styled on its own, so the sentence is filled with
        # its markup; the sentence itself is escaped first.
        "capacity_html": format_html(
            conditional_escape(setup_words.capacity),
            count=format_html(CAPACITY_COUNT_MARKUP, total),
            most=MAX_COMBATANTS,
        ),
        "capacity_label": setup_words.capacity.format(count=total, most=MAX_COMBATANTS),
        "min_combatants": MIN_COMBATANTS,
        "max_combatants": MAX_COMBATANTS,
        # The two text inputs' maxlength, the server's own (issue #938).
        "battle_name_max_length": BATTLE_NAME_MAX_LENGTH,
        "team_name_max_length": MAX_TEAM_NAME,
        **_roster_full_context(total),
        "blockers": blockers,
        "error": error,
        "archetypes": ARCHETYPES,
        "catalog_beast_groups": _catalog_beast_groups(),
        "beast_categories": CATEGORY_CHOICES,
        "difficulty_bands": list(DIFFICULTY_BANDS),
        "rules_profiles": PROFILE_CHOICES,
        # The saved-character shelf, a page at a time, newest first, with a
        # search that reaches every page (#864).
        "shelf_picker": setup_picker(draft, actor, "characters"),
        "setup_url": setup_url,
        # The page's own address, for its sign-in links: the request's is the
        # endpoint's on a page answering a refused post (#573).
        PAGE_ADDRESS: setup_url,
        "max_seed": MAX_SEED - 1,
        "has_open_seats": any(row["kind"] == OPEN_SEAT_ENTRY for row in rows),
        # Each line's "Played by" menu (#338): what it saves as, and the
        # line kind that has none.
        "plays_key": control.PLAYS_KEY,
        "played_by_label": words().setup_labels.played_by,
        # Where the page runs no script, the menu's button: the battle
        # page's own word and per-figure name for setting a figure's player.
        "control_words": words().control,
        "open_seat_kind": OPEN_SEAT_ENTRY,
        # Every write naming a line by position carries the roster version
        # the page was drawn at, under this name (#349).
        "roster_version_field": ROSTER_VERSION_FIELD,
    }


SETUP_TEMPLATE = "battle/battle_setup.html"
#: The form and autosave field carrying the roster version a setup page was
#: drawn at, beside every line's position (issue #349).
ROSTER_VERSION_FIELD = "roster_version"
#: The status a write from a page drawn before the roster moved is refused
#: with: the request was sound, the page behind it out of date.
ROSTER_CHANGED_STATUS = 409


def _sent_roster_version(raw: object) -> int | None:
    """The roster version a setup write says its page was drawn at, or
    ``None`` when it sends none a draft could hold (issue #349).

    A page that sends none, or a garbled one, cannot show it is current, so
    the views refuse it as a page drawn before the roster changed.
    """
    try:
        return database_integer(raw)
    except ValueError:
        return None


def _roster_changed_page(request, draft: BattleDraft) -> HttpResponse:
    """The setup page drawn afresh with the roster-changed refusal (#349)."""
    return render(
        request,
        SETUP_TEMPLATE,
        _setup_context(request, draft, refusal_words().services.roster_changed),
        status=ROSTER_CHANGED_STATUS,
    )


#: The roster's count inside its capacity sentence, styled on its own.
CAPACITY_COUNT_MARKUP = '<span class="setup-capacity-count">{}</span>'

# Where a setup action leaves the notice it wants shown on the page it
# redirects to (issue #339, item 20). Keyed by draft, so two drafts open in
# one browser never show each other's notices; read once by battle_setup.
SETUP_NOTICE_SESSION_KEY = "battle_setup_notice:{pk}"


@require_POST
def battle_setup_create(request):
    """Open a fresh draft and land the visitor on its setup page.

    Open to everyone since #305, which makes this the app's one
    unauthenticated write. ``battle.limits`` bounds it — a per-IP rate and
    a cap on how many unfinished battles one guest session may hold — and
    refuses with the same sentence the list page renders on the disabled
    button, so the page and the server always agree about why.

    The draft opens on the rules the *door* stands for (#332): the arena
    host proposes classic Melee, every other host proposes Tarmar. Which
    host is which is decided once, in ``THEME_HOSTS``, and read here through
    the theme rather than by parsing the hostname a second time. It is only
    the starting value of the setup page's dropdown -- a DM still picks
    either profile at either door.
    """
    actor = actor_of(request, claim=True)
    if actor.is_guest:
        block = guest_creation_blocker(request, actor.guest_key)
        if block is not None:
            return too_many_requests_json(block.sentence, block.wait_seconds)
        charge_guest_creation(request)
    draft = BattleDraft.objects.create(
        created_by=actor.user,
        guest_key=actor.guest_key,
        rules_profile=storable_profile(request_theme(request).default_rules_profile),
        name=default_battle_name(actor),
    )
    return redirect("battle:setup", pk=draft.pk)


QUICK_START_TEMPLATE = "battle/quick_start.html"
#: The quick start form's field naming the character (tarmar-studio #202).
QUICK_START_CHARACTER_FIELD = "character_id"


def _quick_start_page(request, *, error: str = "", status: int = 200):
    """The quick start page: one of your characters against one beast.

    A guest, and a player with no finished character, read the refusal the
    start would give them (``refusal`` in the context), with the way out of
    it, rather than a form that cannot work. ``error`` is a refused start's
    reason, kept on the page (house rule: nothing transient).
    """
    actor = actor_of(request)
    services_refusals = refusal_words().services
    characters = (
        list(claimable_characters(actor.user).order_by("name", "pk"))
        if actor.user is not None
        else []
    )
    if actor.user is None:
        refusal = services_refusals.quick_start_guest
    elif not characters:
        refusal = quick_start_missing_character(actor.user)
    else:
        refusal = ""
    profile = storable_profile(request_theme(request).default_rules_profile)
    quick_words = words().quick_start
    context = {
        "quick_words": quick_words,
        "lede": quick_words.lede.format(
            profile=dict(PROFILE_CHOICES)[profile], ai=words().control.ai_owner
        ),
        "characters": characters,
        "character_field": QUICK_START_CHARACTER_FIELD,
        "refusal": refusal,
        # Unfinished or dead characters of their own: finish one first.
        "offers_own_characters": (
            refusal == services_refusals.quick_start_unfinished_character
        ),
        "is_guest": actor.is_guest,
        "error": error,
    }
    return render(request, QUICK_START_TEMPLATE, context, status=status)


@internal_errors_logged()
def battle_quick_start(request):
    """Start one of your characters against one beast (tarmar-studio #202).

    GET shows the page; POST starts the fight (:func:`battle.services.
    quick_start`) on the rules the door proposes for a new battle, and goes
    to it. A refusal is shown on the page.
    """
    if request.method != "POST":
        return _quick_start_page(request)
    actor = actor_of(request)
    try:
        character_id = int(request.POST.get(QUICK_START_CHARACTER_FIELD) or "")
    except ValueError:
        return _quick_start_page(
            request,
            error=refusal_words().services.quick_start_no_character,
            status=400,
        )
    try:
        battle = quick_start(
            actor.user,
            character_id=character_id,
            rules_profile=storable_profile(
                request_theme(request).default_rules_profile
            ),
        )
    except BattleRefusal as refusal:
        return _quick_start_page(request, error=str(refusal), status=400)
    return redirect("battle:detail", pk=battle.pk)


def battle_setup(request, pk):
    """The staged setup page: terms, muster roll, march (#270/#271)."""
    draft = _own_draft_or_404(request, pk)
    notice = request.session.pop(SETUP_NOTICE_SESSION_KEY.format(pk=draft.pk), None)
    return render(
        request, SETUP_TEMPLATE, _setup_context(request, draft, notice=notice)
    )


@require_GET
def battle_setup_picker(request, pk, kind: str) -> HttpResponse:
    """One page of the setup page's shelf or party picker (issue #864).

    What ``picker.js`` asks for as the reader types or turns a page: the
    picker's body for ``?q=`` and ``?page=``, from the same rows the setup
    page offers and its add and import endpoints accept. The draft is the
    asker's own or a 404, as on the page.
    """
    draft = _own_draft_or_404(request, pk)
    if kind not in SETUP_PICKER_KINDS:
        raise Http404(NO_SUCH_PICKER)
    query, page_number = asked_for(request)
    actor = actor_of(request)
    picker = setup_picker(draft, actor, kind, query=query, page_number=page_number)
    rows = _muster_rows(draft, actor)
    return picker_body_response(
        request,
        picker,
        {
            "draft": draft,
            "setup_words": words().battle_setup,
            "setup_url": reverse("battle:setup", args=[draft.pk]),
            **_roster_full_context(len(rows)),
            "user": request.user,
        },
    )


def _draft_gone_is_404(view):
    """Answer 404 when the draft goes while the request is under way (#832).

    A request that found its draft, then lost it to an overlapping press of
    "Begin the battle" or "Discard", hears what one arriving after it would:
    the draft is not there. The draft services raise ``DoesNotExist`` once
    they reload the row (``battle.services.holds_draft``); saving the terms
    onto a row already deleted raises ``NotUpdated``.
    """

    @functools.wraps(view)
    def guarded(request, pk):
        try:
            return view(request, pk)
        except (BattleDraft.DoesNotExist, BattleDraft.NotUpdated):
            raise Http404(refusal_words().views.draft_gone) from None

    return guarded


@require_POST
@internal_errors_logged(json_only=True)
def battle_setup_update(request, pk):
    """Autosave one terms field (name, seed, rules profile, auto-start), or
    one roster line's "Played by" menu (#338).

    A draft that is not this visitor's, or no longer exists, is a JSON 404
    rather than the HTML one, so the autosave can say why the save failed.
    That includes a draft deleted between loading and saving it (#465).
    """
    try:
        draft = _own_draft_or_404(request, pk)
    except Http404:
        return _json_error(refusal_words().views.draft_gone, status=404)
    data, err = _parse_json_body(request)
    if err:
        return err
    field = data.get("field")
    if field == control.PLAYS_KEY:
        return _autosave_entry_player(draft, data)
    # A list is unhashable, so ``in`` the dict raised TypeError (#767).
    if not isinstance(field, str) or field not in DRAFT_FIELD_CLEANERS:
        return _json_error(refusal_words().views.unknown_setup_field)
    try:
        _apply_draft_terms(draft, {field: data.get("value")})
    except BattleRefusal as field_error:
        return _json_error(str(field_error))
    except BattleDraft.NotUpdated:
        return _json_error(refusal_words().views.draft_gone, status=404)
    return JsonResponse({"success": True, "value": getattr(draft, field)})


def _autosave_entry_player(draft: BattleDraft, data: dict) -> JsonResponse:
    """The autosave of one roster line's "Played by" menu (#338).

    The body names the line by roster position (``index``) and the roster
    version its page was drawn at (:data:`ROSTER_VERSION_FIELD`, #349)
    beside the choice (``value``); :func:`battle.services.set_draft_entry_player`
    holds it to that version and to what the line is offered, as the
    no-script form's post is.

    Args:
        draft: The maker's draft, already checked.
        data: The parsed body.

    Returns:
        The autosave's answer: the choice kept, or the refusal.
    """
    index = data.get("index")
    if isinstance(index, bool) or not isinstance(index, int):
        return _json_error(refusal_words().views.numeric_entry_index)
    value = data.get("value")
    roster_version = _sent_roster_version(data.get(ROSTER_VERSION_FIELD))
    try:
        if roster_version is None:
            raise RosterChanged(refusal_words().services.roster_changed)
        set_draft_entry_player(
            draft,
            index,
            value if isinstance(value, str) else "",
            roster_version=roster_version,
        )
    except RosterChanged:
        # The page cannot be redrawn from here, so it is told to reload.
        return _json_error(
            refusal_words().services.roster_changed_reload,
            status=ROSTER_CHANGED_STATUS,
        )
    except BattleRefusal as player_error:
        return _json_error(str(player_error))
    except BattleDraft.DoesNotExist:
        # Begun or discarded while the save was on its way (#832).
        return _json_error(refusal_words().views.draft_gone, status=404)
    return JsonResponse({"success": True, "value": value})


@require_POST
@internal_errors_logged()
@_draft_gone_is_404
def battle_setup_add(request, pk):
    """Add one muster entry (fighter, beast, random beast, character, seat)."""
    draft = _own_draft_or_404(request, pk)
    character_id_raw = (request.POST.get("character_id") or "").strip()
    character_id = None
    if character_id_raw:
        try:
            character_id = int(character_id_raw)
        except ValueError:
            return render(
                request,
                SETUP_TEMPLATE,
                _setup_context(
                    request, draft, common_refusal_words().requests.numeric_character_id
                ),
                status=400,
            )
    actor = actor_of(request)
    if actor.is_guest and (request.POST.get("kind") or "").strip() == CHARACTER_ENTRY:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(
                request, draft, refusal_words().guest_notes.saved_characters
            ),
            status=403,
        )
    try:
        add_draft_entry(
            draft,
            actor.user,
            kind=(request.POST.get("kind") or "").strip(),
            archetype=(request.POST.get("archetype") or "").strip(),
            slug=(request.POST.get("slug") or "").strip(),
            category=(request.POST.get("category") or "").strip(),
            difficulty=(request.POST.get("difficulty") or "").strip(),
            character_id=character_id,
            team=(request.POST.get("team") or "").strip(),
        )
    except BattleRefusal as add_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, str(add_error)),
            status=400,
        )
    return redirect("battle:setup", pk=draft.pk)


@require_POST
@internal_errors_logged()
@_draft_gone_is_404
def battle_setup_remove(request, pk):
    """Strike one muster entry, by roster position."""
    draft = _own_draft_or_404(request, pk)
    try:
        index = int(request.POST.get("index") or "")
    except ValueError:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, refusal_words().views.numeric_entry_index),
            status=400,
        )
    roster_version = _sent_roster_version(request.POST.get(ROSTER_VERSION_FIELD))
    if roster_version is None:
        return _roster_changed_page(request, draft)
    try:
        remove_draft_entry(draft, index, roster_version=roster_version)
    except RosterChanged:
        return _roster_changed_page(request, draft)
    except BattleRefusal as remove_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, str(remove_error)),
            status=400,
        )
    return redirect("battle:setup", pk=draft.pk)


@require_POST
@internal_errors_logged()
@_draft_gone_is_404
def battle_setup_import_party(request, pk):
    """Import a party as a new team seeded with its visible members (#275).

    What could not join is said in a notice that stays on the page (house
    rule: nothing transient) — members hidden from this user, dead ones,
    and ones already on the muster are skipped and counted, never smuggled.
    """
    draft = _own_draft_or_404(request, pk)
    actor = actor_of(request)
    if actor.is_guest:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, refusal_words().guest_notes.parties),
            status=403,
        )
    try:
        party_id = int(request.POST.get("party_id") or "")
    except ValueError:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, refusal_words().views.numeric_party_id),
            status=400,
        )
    try:
        result = import_party_into_draft(draft, actor.user, party_id)
    except BattleRefusal as import_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, str(import_error)),
            status=400,
        )
    setup_words = words().battle_setup
    skipped = [
        sentence.format(count=result[key])
        for key, sentence in (
            ("hidden", setup_words.skipped_hidden),
            ("fallen", setup_words.skipped_fallen),
            ("already_mustered", setup_words.skipped_already),
        )
        if result[key]
    ]
    joined = (
        setup_words.party_joined_one
        if result["imported"] == 1
        else setup_words.party_joined
    )
    notice = joined.format(team=result["team"], count=result["imported"])
    if skipped:
        notice = setup_words.party_skipped.format(
            notice=notice, skipped=", ".join(skipped)
        )
    # Redirect like every other setup action (issue #339, item 20). Rendering
    # the page at this POST address meant a refresh offered to post the
    # import again. The notice rides the session to the page it lands on.
    request.session[SETUP_NOTICE_SESSION_KEY.format(pk=draft.pk)] = notice
    return redirect("battle:setup", pk=draft.pk)


@require_POST
@internal_errors_logged()
@_draft_gone_is_404
def battle_setup_team_add(request, pk):
    """Name a new, empty team on the draft's ledger."""
    draft = _own_draft_or_404(request, pk)
    try:
        # team_name, not name: the setup page's terms form owns "name" for
        # the battle itself, and the two must not shadow each other.
        add_draft_team(draft, request.POST.get("team_name") or "")
    except BattleRefusal as team_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, str(team_error)),
            status=400,
        )
    return redirect("battle:setup", pk=draft.pk)


@require_POST
@internal_errors_logged()
@_draft_gone_is_404
def battle_setup_team_remove(request, pk):
    """Disband one team; its entries return to the free-for-all pool."""
    draft = _own_draft_or_404(request, pk)
    try:
        remove_draft_team(draft, request.POST.get("team_name") or "")
    except BattleRefusal as team_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, str(team_error)),
            status=400,
        )
    return redirect("battle:setup", pk=draft.pk)


@require_POST
@internal_errors_logged()
@_draft_gone_is_404
def battle_setup_entry_team(request, pk):
    """Move one muster entry onto a team (or back to the free pool)."""
    draft = _own_draft_or_404(request, pk)
    try:
        index = int(request.POST.get("index") or "")
    except ValueError:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, refusal_words().views.numeric_entry_index),
            status=400,
        )
    roster_version = _sent_roster_version(request.POST.get(ROSTER_VERSION_FIELD))
    if roster_version is None:
        return _roster_changed_page(request, draft)
    try:
        set_entry_team(
            draft,
            index,
            (request.POST.get("team") or "").strip(),
            roster_version=roster_version,
        )
    except RosterChanged:
        return _roster_changed_page(request, draft)
    except BattleRefusal as move_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, str(move_error)),
            status=400,
        )
    return redirect("battle:setup", pk=draft.pk)


@require_POST
@internal_errors_logged()
@_draft_gone_is_404
def battle_setup_entry_player(request, pk):
    """Name who plays one roster entry, by roster position (#337, #338).

    The draft's maker only (``_own_draft_or_404``); what they may name is
    :func:`battle.services.offered_plays`, which the service enforces.
    """
    draft = _own_draft_or_404(request, pk)
    try:
        index = int(request.POST.get("index") or "")
    except ValueError:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, refusal_words().views.numeric_entry_index),
            status=400,
        )
    roster_version = _sent_roster_version(request.POST.get(ROSTER_VERSION_FIELD))
    if roster_version is None:
        return _roster_changed_page(request, draft)
    try:
        set_draft_entry_player(
            draft,
            index,
            (request.POST.get(control.PLAYS_KEY) or "").strip(),
            roster_version=roster_version,
        )
    except RosterChanged:
        return _roster_changed_page(request, draft)
    except BattleRefusal as player_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, str(player_error)),
            status=400,
        )
    return redirect("battle:setup", pk=draft.pk)


@require_POST
@internal_errors_logged()
def battle_setup_start(request, pk):
    """Compile the draft into a battle and go to it.

    The terms inputs belong to this form (the ``form`` attribute), so the
    submitted values are merged into the draft first — a name typed and
    immediately followed by the Begin press is never lost to an autosave
    race, and the flow works before any JavaScript runs.
    """
    draft = _own_draft_or_404(request, pk)
    terms = request.POST.dict()
    # An unchecked checkbox submits nothing; at start time absence IS the
    # value, so make it explicit rather than keeping a stale True.
    terms.setdefault("auto_start", "")
    terms.setdefault("writes_to_records", "")
    try:
        _apply_draft_terms(draft, terms)
        battle = start_draft(draft)
    except (BattleDraft.DoesNotExist, BattleDraft.NotUpdated):
        # The overlapping press (#832): another press of "Begin the battle"
        # started this draft while this one waited on it. That press built
        # the battle; this one goes to the list the battle is on, newest
        # first, rather than to a 404 about a setup that did what was asked.
        return redirect("battle:list")
    except BattleRefusal as start_error:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(
                request,
                draft,
                str(start_error),
                error_field=getattr(start_error, "field", None),
            ),
            status=400,
        )
    except Beast.DoesNotExist:
        return render(
            request,
            SETUP_TEMPLATE,
            _setup_context(request, draft, refusal_words().services.no_such_beast),
            status=400,
        )
    return redirect("battle:detail", pk=battle.pk)


@require_POST
def battle_setup_discard(request, pk):
    """Throw the draft away and go back to the battles list."""
    draft = _own_draft_or_404(request, pk)
    draft.delete()
    return redirect("battle:list")


def event_turns(events) -> list[dict]:
    """Events grouped by turn, the latest turn first:
    ``[{turn, heading, phases}, ...]``.

    The one grouping the battle page's log and the endpoints' turn fragments
    are both rendered from (#504). The events are the log's as a player reads
    them (:func:`battle.log_lines.readable_log`, tarmar-studio #205): each
    decision and phase banner carries the line it reads as, and a banner for
    a phase in which nothing happened is left out. Each group's heading is
    :func:`turn_heading`'s.

    The log reads newest first (tarmar-studio #364): the turns here, and
    within each its ``phases``, as :func:`battle.log_lines.phases_newest_first`
    lays them out. That is the order shown and no more; the events are stored,
    and handed here, oldest first.

    Args:
        events: One battle's events, in log order.
    """
    return [
        {
            "turn": turn,
            "heading": turn_heading(turn),
            "phases": phases_newest_first(list(turn_events)),
        }
        for turn, turn_events in groupby(
            readable_log(list(events)), key=lambda event: event.turn
        )
    ][::-1]


def turn_heading(turn: int) -> str:
    """The heading over one turn's lines in the log.

    The lines filed before the first turn was played, under
    :attr:`BattleEvent.SETUP_TURN`, are the battle's setup, not a turn, and
    are headed so (tarmar-studio #351): a classic battle's crossing notes
    used to sit under a "Turn 1" of their own above the turn 1 so far, and a
    control change made before the first Advance under a "Turn 0".

    Args:
        turn: The group's turn.

    Returns:
        The heading, in [battle_log]'s words.
    """
    said = words().battle_log
    if turn == BattleEvent.SETUP_TURN:
        return said.setup_heading
    return said.turn_heading.format(turn=turn)


def rendered_turns(battle, events) -> list[dict]:
    """Each turn these events touch, rendered by ``battle/_turn_group.html``.

    ``[{"turn": 3, "html": "<section class=\"turn-group\" ...>"}, ...]``,
    the latest turn first. battle.js inserts these rather than building event
    markup itself, so an event that arrives live is the markup a reload
    renders (#504).

    Each is the whole turn, not only the events given: a line filed after its
    turn was drawn (a Game Master's ruling between turns) goes above the
    turn's other lines and takes the number after theirs (tarmar-studio #364),
    so the page puts the turn in place of the one it holds.

    Args:
        battle: The battle.
        events: The events a response brings, whose turns are rendered.
    """
    if not events:
        return []
    touched = battle.events.filter(turn__in={event.turn for event in events})
    return [
        {
            "turn": group["turn"],
            "html": render_to_string("battle/_turn_group.html", {"group": group}),
        }
        for group in event_turns(touched)
    ]


#: The payload's key for the turn-so-far fragment (tarmar-studio #330),
#: which battle.js puts in the log in place of the one it holds.
TURN_SO_FAR_KEY = "turn_so_far_html"
#: The arena context's name for the turn so far, which battle/_arena.html
#: renders at the top of the log.
TURN_SO_FAR_CONTEXT = "turn_so_far"


def turn_so_far_group(battle) -> dict | None:
    """The turn so far, while a person is awaited partway through it (#330).

    What the figures that acted before the awaited one did this turn: their
    declared choices, the dice and their moves, as the log shows saved lines
    (:func:`battle.log_lines.turn_so_far`), under a heading of its own that
    says the lines are not yet the turn's record. Rendered by
    ``battle/_turn_so_far.html``, above the log's saved turns, its lines
    newest first as theirs are (tarmar-studio #364).

    Returns:
        ``{"turn", "heading", "note", "phases"}``; None when nobody is
        awaited, or the turn stopped before anything happened.
    """
    events = turn_so_far(battle)
    if not events:
        return None
    said = words().battle_log
    turn = (battle.pending_input_json or {}).get("turn", battle.turn_number + 1)
    return {
        "turn": turn,
        "heading": said.so_far_heading.format(turn=turn),
        "note": said.so_far_note,
        "phases": phases_newest_first(events),
    }


def rendered_turn_so_far(battle) -> str:
    """:func:`turn_so_far_group` as ``battle/_turn_so_far.html`` renders it,
    for battle.js to put in place; "" when there is none, which takes the
    one on the page away."""
    group = turn_so_far_group(battle)
    if group is None:
        return ""
    return render_to_string("battle/_turn_so_far.html", {TURN_SO_FAR_CONTEXT: group})


#: The battle page's name for how the battle came out, and the payload's for
#: the same thing rendered (tarmar-studio #366).
BATTLE_RESULT_CONTEXT = "battle_result"
BATTLE_RESULT_HTML_KEY = "result_html"


def rendered_result(battle) -> str:
    """How the battle came out, as ``battle/_battle_result_lines.html`` renders
    it, for battle.js to put in place; "" while it is still being fought,
    which takes the one on the page away after a restart."""
    result = battle_result.result_of(battle)
    if result is None:
        return ""
    return render_to_string(
        "battle/_battle_result_lines.html", {BATTLE_RESULT_CONTEXT: result}
    )


def serialize_event(event) -> dict:
    return {
        "turn": event.turn,
        "phase": event.phase,
        BattleEvent.SEQUENCE: event.sequence,
        "event_type": event.event_type,
        "actor": event.actor,
        "payload": event.public_payload,
        "message": event.message,
    }


def seat_summaries(battle, actor: Actor) -> list[dict]:
    """Every combatant's seat-facing facts, as the lobby and roster show them.

    ``is_you`` is relative to the requesting actor, so the browser can
    render "your" affordances (ready toggle, action prompt) without knowing
    ids.

    ``kind`` means "what sits here", and since #305 it cannot be read off
    ``character_id`` any more: a guest's fighter has no ``Character`` row,
    so the old fall-through would have called a claimed seat *open* and
    offered it to the next passer-by. It is decided by the claim itself —
    a seat is ``open`` only while genuinely unclaimed.
    """
    summaries = []
    able = may_surrender(battle)
    on_the_board = profiles.figures_on_the_board(battle)
    for combatant in battle.combatants.select_related("player", "character"):
        claimed = seat_is_held(combatant)
        # Who plays the figure is what the card says and the menu follows;
        # who may act for it, a Game Master included, is who gets the
        # controls (#180): the two are one answer except for a Game Master
        # looking at a player's seat.
        plays_it = plays(actor, battle, combatant)
        acts_for = decides_for(actor, battle, combatant)
        present = profiles.stands_on_the_board(on_the_board, combatant.pk)
        if combatant.beast_id:
            kind = "beast"
        elif combatant.is_open_seat and not claimed:
            kind = "open"
        else:
            kind = "character"
        summaries.append(
            {
                "combatant_id": combatant.pk,
                "display_name": combatant.display_name,
                "is_open_seat": combatant.is_open_seat,
                "kind": kind,
                "is_saved_character": combatant.is_saved_character,
                "player": control.seat_holder_label(combatant),
                "is_you": actor.holds_seat(combatant),
                "is_ready": combatant.is_ready,
                # Empty = free-for-all. A seat's team survives its claim
                # (#275), so the lobby can say which side a seat joins.
                "team": combatant.team,
                # Who plays the figure (#308, #337): ``manual`` for a person,
                # ``automatic`` for the AI, the row's one designated player,
                # and ``is_manual``, the same answer as a flag for the page
                # to choose by. ``control_line`` is the sentence the roster
                # card shows; ``you_decide`` says whether this viewer is the
                # one who would be asked; ``person_option`` is the person the
                # figure's player menu offers, as this viewer reads it.
                "control_mode": control.effective_mode(battle, combatant),
                "is_manual": control.is_manual(battle, combatant),
                "controller": control.controller_label(battle, combatant),
                "person_option": control.person_label(
                    battle,
                    combatant,
                    viewer_is_person=(
                        actor.holds_seat(combatant) if claimed else actor.owns(battle)
                    ),
                ),
                "control_line": control.mode_line(battle, combatant),
                # What the card says instead on this viewer's own figure: the
                # one they play by hand, or the seat they hold (#252).
                "own_control_line": control.own_control_line(battle, combatant),
                "you_decide": plays_it,
                # Who may change this combatant's mode and its name (#339
                # item 3, #762, #180): exactly who acts for it, the answer
                # ``combatant_control`` and ``battle_rename`` enforce
                # (``decides_for``) -- a held seat's own player or a Game
                # Master, an unseated figure's runner -- so the page offers
                # the click on exactly the figures the endpoint would take.
                "can_set_control": acts_for,
                "can_rename": acts_for,
                # Whether the figure stands on the board (tarmar-studio #412):
                # every seat in a lobby, which has none yet; once the fight
                # has one, a figure that surrendered or was withdrawn has
                # left it, and only its row stays.
                "on_the_board": present,
                # The figure's Surrender button, for a viewer who acts for it,
                # and what it asks while the figure may surrender (#411).
                "surrender_button": (
                    surrender_button(battle, combatant) if acts_for else None
                ),
                "surrender": (
                    surrender_question(battle, combatant)
                    if acts_for and combatant.pk in able
                    else None
                ),
                # A character's owner plays it; a Game Master takes an absent
                # owner's seat and the owner or he hands it back (#853).
                # Empty where this viewer has no such control.
                **seat_hand_offs(
                    battle,
                    combatant,
                    actor,
                    on_the_board=present,
                ),
            }
        )
    return summaries


def players_panel(seats: list[dict]) -> dict:
    """The battle page's panel of who plays each figure (#308, #337).

    Every figure has one designated player, a person or the AI; the panel
    lists the figures on the board this viewer may hand from one to the other
    (``can_set_control``, which is :func:`battle.access.decides_for`, the
    rule ``combatant_control`` enforces), each with a menu of the two. Read
    off stored state, so the panel says the same thing after a reload.

    Args:
        seats: The battle's :func:`seat_summaries` for this viewer.

    Returns:
        The panel's figures (``player_rows``), its lede (``players_lede``),
        its help (``players_help``), the menu's two modes and the AI's
        choice (``person_mode``, ``ai_mode``, ``ai_option``).
    """
    said = words().control
    # The figures on the board, not the rows: one that surrendered or was
    # withdrawn is neither waited on nor handed to anyone (tarmar-studio #412).
    figures = [seat for seat in seats if seat["on_the_board"]]
    waiting = sum(1 for seat in figures if seat["is_manual"])
    lede = (
        said.waiting_count.format(count=waiting, total=len(figures))
        if waiting
        else said.nothing_waits.format(advance=said.advance_turn)
    )
    return {
        "player_rows": [seat for seat in figures if seat["can_set_control"]],
        "players_lede": lede,
        "players_help": said.players_help.format(
            ai=said.ai_owner, advance=said.advance_turn
        ),
        "person_mode": control.MANUAL,
        "ai_mode": control.AUTOMATIC,
        "ai_option": control.ai_choice_label(),
    }


#: Each figure a sentence names in bold: the lobby's figures holding its
#: start, and the figures a player decides for.
BOLD_NAME_MARKUP = "<strong>{}</strong>"
#: The placeholder a bold-names sentence fills by default.
NAMES_PLACEHOLDER = "names"


def with_bold_names(
    sentence: str, names: list[str], placeholder: str = NAMES_PLACEHOLDER
) -> str:
    """``sentence`` with its ``placeholder`` filled by ``names``, each in bold.

    Args:
        sentence: A configured sentence naming ``placeholder``.
        names: What fills it.
        placeholder: The placeholder's name.

    Returns:
        The sentence as safe markup, its configured words escaped.
    """
    bold_names = listed_markup([format_html(BOLD_NAME_MARKUP, name) for name in names])
    return format_html(conditional_escape(sentence), **{placeholder: bold_names})


def lobby_blocked_line(blocking: list[BattleCombatant]) -> str:
    """The lobby's sentence naming the places that hold the start, or ``""``.

    A place whose character died after it was taken holds the start (#751
    review); the lobby says which, each name in bold, in ``[lobby]
    blocked_one`` or ``blocked_many`` (tarmar-studio #334).

    Args:
        blocking: The figures holding the start (``services.dead_seats``).

    Returns:
        The sentence as safe markup, the configured words escaped; ``""``
        when nothing holds the start.
    """
    if not blocking:
        return ""
    lobby_words = words().lobby
    sentence = (
        lobby_words.blocked_one if len(blocking) == 1 else lobby_words.blocked_many
    )
    return with_bold_names(sentence, [figure.display_name for figure in blocking])


def start_question(open_places: int) -> tuple[str, str]:
    """What the lobby asks before a start that would remove open places (#398).

    Args:
        open_places: How many places nobody has taken.

    Returns:
        The question and the words of the button that goes ahead, from
        ``[lobby] start_open_*``; two empty strings when every place is taken.
    """
    if not open_places:
        return "", ""
    lobby_words = words().lobby
    if open_places == 1:
        return lobby_words.start_open_one, lobby_words.start_open_one_button
    return (
        lobby_words.start_open_many.format(count=open_places),
        lobby_words.start_open_many_button,
    )


def surrender_button(battle: Battle, combatant: BattleCombatant) -> dict[str, str]:
    """One figure's Surrender button (#411): where it posts, and its words.

    The figure's row in the panel of who plays whom has the button hidden
    until the figure may surrender, so one handed to a person later gets it
    without a reload; what it asks then is :func:`surrender_question`.

    Args:
        battle: The battle.
        combatant: The figure.
    """
    said = words().surrender
    return {
        "url": reverse("battle:combatant-surrender", args=[battle.pk, combatant.pk]),
        "button": said.button,
        "label": said.button_label.format(name=combatant.display_name),
        "confirm": said.confirm,
    }


def surrender_question(battle: Battle, combatant: BattleCombatant) -> dict[str, str]:
    """What a figure's Surrender button asks before it posts (#411).

    Args:
        battle: The battle, under way.
        combatant: A figure that may surrender (``services.may_surrender``).
    """
    said = words().surrender
    ends = surrender_ends_battle(battle, combatant.pk)
    asked = said.question_ends if ends else said.question
    return {"question": asked.format(name=combatant.display_name)}


def surrender_offer(battle: Battle, seats: list[dict]) -> dict | None:
    """The figure the command bar's Surrender button gives up (#411), or None.

    One the viewer plays: the one the battle waits on, or else their only one.
    A viewer playing several has a button on each figure's own row.

    Args:
        battle: The battle.
        seats: Its :func:`seat_summaries` for this viewer.
    """
    mine = [seat for seat in seats if seat["you_decide"] and seat["surrender"]]
    awaited = (battle.pending_input_json or {}).get("combatant_id")
    asked = [seat for seat in mine if seat["combatant_id"] == awaited]
    if asked:
        return asked[0]
    return mine[0] if len(mine) == 1 else None


#: The payload's key for the command bar's Surrender button, rendered, and the
#: arena context's name for the seat it is drawn from.
SURRENDER_HTML_KEY = "surrender_html"
SURRENDER_CONTEXT = "surrender_offer"


def rendered_surrender(
    battle: Battle, seats: list[dict], request: HttpRequest | None
) -> str:
    """The command bar's Surrender button as the page renders it, or ``""``."""
    offer = surrender_offer(battle, seats)
    if offer is None:
        return ""
    return render_to_string("battle/_surrender.html", {"seat": offer}, request=request)


def seat_hand_offs(
    battle, combatant, actor: Actor, *, on_the_board: bool
) -> dict[str, str]:
    """The take-seat, return-seat and take-up endpoints this viewer may use.

    Worked out here, beside the seat summary, so ``battle.js`` renders a
    button only where :func:`battle.services.take_seat`,
    :func:`battle.services.return_seat` (#853) and
    :func:`battle.services.take_up_seat` (tarmar-studio #316) would accept
    the post; the services hold the same rule, so a hidden button is never
    the only guard.

    Args:
        battle: The battle.
        combatant: The figure's row.
        actor: The viewer.
        on_the_board: Whether the figure stands on the board: nobody stands
            in for one that has left it (tarmar-studio #412).

    Returns:
        ``take_seat_url``, ``return_seat_url``, ``take_up_url`` (the owner's)
        and ``hand_over_url`` (the Game Master's, to the same endpoint), each
        ``""`` when not offered. The buttons' words are the turn panel's, sent
        once per page (``[turn_panel] take_for_owner``, ``give_back``,
        ``take_up`` and ``hand_over``).
    """
    offered = {
        "take_seat_url": "",
        "return_seat_url": "",
        "take_up_url": "",
        "hand_over_url": "",
    }
    character = combatant.character if combatant.character_id else None
    if character is None or actor.user is None or battle.is_over:
        return offered
    owner_id = character.user_id
    # The fight's own Game Master only (the #853 review), and never for a
    # character its owner withdrew from the session (#871 review).
    runner = runs_the_seats(battle, actor.user)
    if (
        runner
        and on_the_board
        and seat_is_held(combatant)
        and combatant.player_id != actor.user.pk
        and not withdrawn_from_session(battle, character)
    ):
        offered["take_seat_url"] = reverse(
            "battle:seat-take", args=[battle.pk, combatant.pk]
        )
    if held_by_another(combatant) and (runner or actor.user.pk == owner_id):
        offered["return_seat_url"] = reverse(
            "battle:seat-return", args=[battle.pk, combatant.pk]
        )
    # A character nobody plays goes to its owner (#316): the owner takes it
    # up, or the fight's Game Master hands it over, each with a button of
    # their own words on the one endpoint. The service's rule is the only
    # one asked, so the button and the post never disagree.
    if (
        take_up_refusal(battle, combatant, actor.user, on_the_board=on_the_board)
        is None
    ):
        offered["take_up_url" if actor.user.pk == owner_id else "hand_over_url"] = (
            reverse("battle:seat-take-up", args=[battle.pk, combatant.pk])
        )
    return offered


def pending_payload(battle, actor: Actor) -> dict | None:
    """The awaited decision, dressed for display: who, for whom, the menu.

    ``candidates`` and ``magic`` are only included for the player being
    awaited (and the DM, who may hand the choice to the AI) — other viewers
    see who is up, not their options and not a caster's hand. ``magic`` is
    the cast stage's data (pool, known spells, why an unavailable one is
    unavailable, and for a True mage the True casts and crafts the menu
    offers, tarmar-studio #208) and is ``None`` for a combatant who neither
    knows a spell that can be cast nor is a True mage.
    """
    pending = battle.pending_input_json or {}
    if not pending:
        return None
    seat = (
        battle.combatants.select_related("player")
        .filter(pk=pending.get("combatant_id"))
        .first()
    )
    if seat is None:
        return None
    # Ownership, not seat-holding (#308): a manual combatant nobody is
    # sitting in belongs to whoever runs the battle, and they are the one
    # being asked. ``holds_seat`` alone would show them a prompt addressed
    # to nobody.
    is_you = plays(actor, battle, seat)
    profile = profiles.for_battle(battle)
    payload = {
        "combatant_id": seat.pk,
        "turn": pending.get("turn"),
        # The menu's token (#215 review), sent back with the choice, so one
        # made on a menu since rebuilt for the same figure and turn is
        # refused. Empty for a pause stored before the token existed.
        MENU_TOKEN_KEY: pending.get(MENU_TOKEN_KEY, ""),
        "display_name": seat.display_name,
        "player": control.seat_holder_label(seat),
        "is_you": is_you,
        "candidates": [],
        "magic": None,
        # Who engages the figure, over its menu (tarmar-studio #360): said
        # only to whoever sees the menu, and empty when nobody does.
        "engaged": "",
        # The pool's name for a stage with no caster's payload (#145 review).
        "pool_label": profile.pool_label(),
    }
    # The menu and a caster's hand go to whoever may act for the figure, and
    # to nobody else (#180): the player who sits in the seat, or a Game
    # Master; the maker of a battle sees who is up, not the options.
    if decides_for(actor, battle, seat):
        # The board the menu was built on (tarmar-studio #330), so the hex
        # picker, the pool and the castings the stage shows are the ones the
        # menu offers.
        state = profiles.shown_state(battle)
        # Each entry gains its rules letter for the badge, and a menu stored
        # before the hexes' bearings (tarmar-engine v0.9.31) gets them, so a
        # battle parked across the update still draws its hex picker.
        payload["candidates"] = turn_menu.stored_menu(
            pending.get("candidates", []),
            lambda: state.by_id(seat.pk).position,
            seat.pk,
        )
        # A menu stored before each Shift's hex was read (#382) is read
        # here, so the page and the log say the same of a picked hex.
        payload["candidates"] = with_stored_shift_readings(
            profile.name, state, seat.pk, payload["candidates"]
        )
        if push_menu.asks_about_a_push(payload["candidates"]):
            # The figure has acted: no cast or craft is open to it, and the
            # panel asks about the push in words of its own (#385), with no
            # engaged line over a menu that is not the engaged one (the #405
            # review).
            payload["panel_words"] = asdict(words().push_panel)
        else:
            payload["magic"] = profile.caster_magic(
                state, seat.pk, payload["candidates"]
            )
            engagement = profile.engagement(state, seat.pk)
            if engagement is not None:
                # The reason the menu was built from, in its own words (#360).
                payload["engaged"] = getattr(
                    words().turn_menu, engagement.way_out
                ).format(names=listed(list(engagement.names)))
    return payload


def advance_control(battle, actor: Actor) -> dict | None:
    """What the Advance button says and whether it may be pressed (#308).

    Computed here, from stored state, rather than worked out in the browser
    when something happens: in a mixed battle the button is not a plain
    "go" — it runs the automatic combatants and stops at each manual one,
    so between presses it has to say *whose* move the battle is sitting on.
    A viewer who cannot run the battle gets ``None``: there is no button.

    Two things follow from computing it server-side. A reload says exactly
    what the page said before it (the readout is state, not an event), and
    the label lives beside the rule that produces it instead of being
    reconstructed from a status string in ``battle.js``.
    """
    if not can_control(actor, battle) or battle.status == Battle.STATUS_LOBBY:
        return None
    control_words = words().control
    if battle.status == Battle.STATUS_FINISHED:
        return {"label": control_words.battle_over, "enabled": False, "waiting_on": ""}
    if battle.status == Battle.STATUS_STALEMATE:
        return {"label": control_words.stalemate, "enabled": False, "waiting_on": ""}
    moved = stale_pools(battle)
    if moved:
        # The records moved under an unfinished fight (issue #842): it does
        # not go on until a Game Master takes the pools from the records.
        # Said on the page from stored state, so a reload says it too.
        resnapshot_url = (
            reverse("battle:resnapshot", args=[battle.pk]) if actor.is_dm else ""
        )
        return {
            "label": control_words.pools_changed,
            "enabled": False,
            "waiting_on": "",
            "stale": stale_pools_refusal(moved),
            "resnapshot_url": resnapshot_url,
            # The control's words, and the question it asks before the board's
            # pools are overwritten (#406): it cannot be undone.
            "resnapshot_button": control_words.resnapshot_button,
            "resnapshot_confirm": control_words.resnapshot_confirm,
            "resnapshot_confirm_button": control_words.resnapshot_confirm_button,
            # The notice's key (#134): it changes only when what the notice
            # says or offers does, unlike its HTML, whose CSRF token Django
            # masks afresh on every render. battle.js compares this, as it
            # compares a ruling panel's record, before repainting the notice.
            "stale_record": json.dumps(
                {"moved": moved, "resnapshot_url": resnapshot_url}, sort_keys=True
            ),
        }
    if battle.status == Battle.STATUS_AWAITING:
        pending = battle.pending_input_json or {}
        awaited = battle.combatants.filter(pk=pending.get("combatant_id")).first()
        name = awaited.display_name if awaited else control_words.a_player
        return {
            "label": control_words.waiting_on_move.format(name=name),
            "enabled": False,
            "waiting_on": name,
        }
    return {"label": control_words.advance_turn, "enabled": True, "waiting_on": ""}


def battle_payload(
    battle, actor: Actor, events, request: HttpRequest | None = None
) -> dict:
    """The one response shape every battle mutation and poll answers in.

    The view model is built for *this* viewer (#302): which combatants'
    full attributes it carries is decided here, from the actor, so a poll
    can never hand a spectator numbers the page would not have rendered.
    """
    seats = seat_summaries(battle, actor)
    return {
        "status": battle.status,
        "turn": battle.turn_number,
        "view": profiles.view_of(battle, detail_ids=detail_visible_ids(actor, battle)),
        "events": [serialize_event(event) for event in events],
        # The same events as the log shows them, one fragment per turn (#504).
        "turns_html": rendered_turns(battle, events),
        # What the turn has done before the pause (tarmar-studio #330), in
        # place of what the page holds: "" once nobody is awaited, which the
        # saved turn's lines replace.
        TURN_SO_FAR_KEY: rendered_turn_so_far(battle),
        "seats": seats,
        "pending": pending_payload(battle, actor),
        SURRENDER_HTML_KEY: rendered_surrender(battle, seats, request),
        # The Advance readout and the stale-pools notice, rendered for every
        # response (#842): a poll while a player's move is awaited shows the
        # notice too, and "" clears it.
        **advance_readout(battle, actor, request),
        # Whether the fight is still on (#868): a Games Master panel's Fight
        # form repaints from this when the board applies a response.
        "live": not battle.is_over,
        BATTLE_RESULT_HTML_KEY: rendered_result(battle),
        # Who fights, or would fight, bare-handed (#844): the figures while
        # the fight is on, the session's attached characters once it is over,
        # repainted with the board so the line follows either.
        BARE_HANDED_KEY: bare_handed_line(battle),
        # A Game Master's rulings on the battle (#867, #37, tarmar-studio
        # #208): the records, so a JSON caller reads back what it changed,
        # and each panel rendered once, keyed by its element id, which
        # battle.js puts in its place.
        "rulings": {
            "hth_agreement": battle.hth_agreement_json,
            "magic_bounds_lifted": battle.magic_bounds_lifted_json,
            working_grants.RECORD: battle.workings_granted_json,
        },
        "rulings_html": ruling_panels_html(battle, actor, request),
    }


#: The ruling panels' element ids, named once for the templates (through
#: the panel dicts), the payload and battle.js (which reads them as the
#: payload's keys).
HTH_AGREEMENT_PANEL_ID = "battle-hth-agreement"
MAGIC_BOUNDS_PANEL_ID = "battle-magic-bounds"
WORKING_GRANTS_PANEL_ID = "battle-working-grants"

#: The names the ruling partials read their panel by.
HTH_AGREEMENT_CONTEXT = "hth_agreement"
MAGIC_BOUNDS_CONTEXT = "magic_bounds"
WORKING_GRANTS_CONTEXT = "working_grants"

#: The arena context's name for the turn panel's words (#94), which
#: battle/_arena.html renders as #battle-turn-panel-words.
TURN_PANEL_WORDS_CONTEXT = "turn_panel_words"

#: The arena context's name for the battle log's own words (tarmar-studio
#: #205): its switches' labels.
BATTLE_LOG_WORDS_CONTEXT = "battle_log_words"


def ruling_panels_html(
    battle, actor: Actor, request: HttpRequest | None
) -> dict[str, str]:
    """Each ruling's panel as the page renders it, keyed by its element id.

    ``""`` for a panel the battle does not show. The partials are the page's
    own, so the page carries one copy of their markup; a form's ``next`` is
    the endpoint's path here, and battle.js points it back at the page.
    """
    rendered = {}
    for panel_id, template, name, panel in (
        (
            HTH_AGREEMENT_PANEL_ID,
            "battle/_hth_agreement.html",
            HTH_AGREEMENT_CONTEXT,
            hth_agreement_panel(battle, actor),
        ),
        (
            MAGIC_BOUNDS_PANEL_ID,
            "battle/_magic_bounds.html",
            MAGIC_BOUNDS_CONTEXT,
            magic_bounds_panel(battle, actor),
        ),
        (
            WORKING_GRANTS_PANEL_ID,
            "battle/_working_grants.html",
            WORKING_GRANTS_CONTEXT,
            working_grants_panel(battle, actor),
        ),
    ):
        rendered[panel_id] = (
            ""
            if panel is None
            else render_to_string(
                template, {name: panel, "battle": battle}, request=request
            )
        )
    return rendered


def stale_pools_html(advance: dict | None, request: HttpRequest | None) -> str:
    """The stale-pools notice as the page renders it, or ``""`` (#842)."""
    if not advance or not advance.get("stale"):
        return ""
    return render_to_string(
        "battle/_stale_pools.html", {"advance": advance}, request=request
    )


def advance_readout(battle: Battle, actor: Actor, request: HttpRequest | None) -> dict:
    """The Advance button's readout and the stale-pools notice (#842).

    Every battle response carries both, and so does the refusal of a
    record-writing fight whose records moved (:func:`stale_pools_refused`),
    so the keys and their rendering live here once.

    Args:
        battle: The battle the readout is for.
        actor: Who is viewing; the readout is ``None`` for someone who
            cannot run the battle, and the notice then ``""``.
        request: The request, for the notice's form; ``None`` renders it
            without one.

    Returns:
        ``advance`` (:func:`advance_control`) and ``stale_html`` (why the
        fight will not go on, with the Game Master's control, or ``""``).
    """
    advance = advance_control(battle, actor)
    return {"advance": advance, "stale_html": stale_pools_html(advance, request)}


def stale_pools_refused(
    refusal: StalePools, battle: Battle, actor: Actor, request: HttpRequest
) -> JsonResponse:
    """Answer a :class:`~battle.services.StalePools` refusal (#842, #112).

    Not a failure: the rule refusing, in its own words, as a 409 with the
    readout and the notice the page would render on a reload -- the Game
    Master's control included -- so a page that was open when the records
    moved gets them without reloading. The advance and a player's action
    (which resumes the turn) both reach the refusal, and both answer it
    through here.

    Args:
        refusal: The refusal the service raised.
        battle: The battle refused.
        actor: Who asked.
        request: The refused request.

    Returns:
        The 409 response.
    """
    return JsonResponse(
        {"error": str(refusal), **advance_readout(battle, actor, request)},
        status=409,
    )


#: How many of a battle's most recent turns the log renders on load (#662).
#: A plain six-fighter battle run to its natural end took 83 turns and wrote
#: 1,834 events; a battle may hold twelve combatants, and STALEMATE_TURNS
#: only ends fights in which *nothing* happens, so the ceiling is several
#: times that. Every one of those rows used to be fetched and rendered for
#: every viewer on every load, including the spectators the replay is meant
#: to cost nothing.
LOG_TURN_WINDOW = 10


def windowed_events(battle, *, show_all: bool) -> tuple[list, int]:
    """The events the log renders, and how many earlier turns it held back.

    The window is the last :data:`LOG_TURN_WINDOW` turns. Which end of it a
    reader is on is a URL, not a button that forgets itself — ``?log=all``
    on the battle page opens the whole log and survives a reload, the way
    the rest of this page's state does.

    Args:
        battle: The battle whose log is being rendered.
        show_all: Render every event, however many turns that is.

    Returns:
        ``(events, earlier_turns)`` — the rows to render, and the number of
        distinct turns *before* the window, which is zero for a battle short
        enough to fit in it (and is reported whether or not the whole log is
        being shown, so the page can offer the way back). The setup's lines
        (:attr:`BattleEvent.SETUP_TURN`) are held back with the turns before
        the window but are not a turn, so they are not counted as one
        (tarmar-studio #351).
    """
    latest = battle.events.aggregate(latest=Max("turn"))["latest"]
    if latest is None:
        return [], 0
    first_shown = latest - LOG_TURN_WINDOW + 1
    earlier_turns = (
        battle.events.filter(turn__gt=BattleEvent.SETUP_TURN, turn__lt=first_shown)
        .values_list("turn", flat=True)
        .distinct()
        .count()
    )
    if show_all or not earlier_turns:
        return list(battle.events.all()), earlier_turns
    return list(battle.events.filter(turn__gte=first_shown)), earlier_turns


def arena_context(
    battle,
    actor: Actor,
    *,
    show_all_turns: bool = False,
    expedition_id: int | None = None,
) -> dict:
    """The template context the arena partial renders a started battle from.

    ``battle/_arena_advance.html``, ``battle/_arena_restart.html``,
    ``battle/_turn_panel.html`` and ``battle/_arena.html`` -- and the
    ``battle.js`` that drives them -- read exactly these names, so the one
    dict serves both the battle page and the GM chat's Battle tab (#345):
    the board beside the chat is built from the same view model, seats,
    pending menu and advance readout as the page, never a second copy.

    Args:
        battle: The battle to render.
        actor: The viewer, which decides whose attributes the view carries
            and whether the controls are offered at all.
        show_all_turns: Render the whole event log rather than the last
            :data:`LOG_TURN_WINDOW` turns of it (#662).
        expedition_id: The expedition whose dashboard the page was reached
            from, which the log's links keep (tarmar-studio #573).
    """
    events, earlier_turns = windowed_events(battle, show_all=show_all_turns)
    seats = seat_summaries(battle, actor)
    return {
        "battle": battle,
        "event_turns": event_turns(events),
        # The turn so far while a person is awaited (tarmar-studio #330).
        TURN_SO_FAR_CONTEXT: turn_so_far_group(battle),
        # The log window (#662), and the two links that move between its
        # ends. Both point at the battle page, because that is where a whole
        # log belongs — following one from the GM chat's Battle tab opens it
        # there rather than reloading the conversation.
        "log_turn_window": LOG_TURN_WINDOW,
        "earlier_turns": earlier_turns,
        "showing_all_turns": show_all_turns,
        "full_log_url": battle_address(battle.pk, expedition_id, log="all"),
        "windowed_log_url": battle_address(battle.pk, expedition_id),
        # What the arena and roster panels draw, in the one shape both rules
        # profiles answer in (#251). json_script serializes it, so the browser
        # parses exactly what the advance endpoint returns thereafter.
        "view_json": profiles.view_of(
            battle, detail_ids=detail_visible_ids(actor, battle)
        ),
        # Battles predating the turn-0 snapshot cannot be rewound (#188).
        "can_restart": bool(battle.initial_state_json),
        # The disabled Restart button says why, in the refusal's own words.
        "no_starting_snapshot": refusal_words().services.no_starting_snapshot,
        # Restart and the control desk command the side nobody sits in: in a
        # Games Master session's fight, a Game Master only (#762). Whether a
        # fight that has marked a record may be restarted is the endpoint's
        # to answer (``services.restart_battle``), and it says why.
        "commands_foes": commands_foes(actor, battle),
        # Restart is offered only to someone the endpoint would let restart:
        # a fight whose results are already on a character's record is a
        # Game Master's to restart (``services.results_recorded``, #750).
        "restart_offered": commands_foes(actor, battle)
        and (actor.is_dm or not results_recorded(battle)),
        # Who runs this battle (#305): its DM, or whoever made it. The
        # template agrees with the endpoints rather than deciding anything.
        "can_control": can_control(actor, battle),
        "seats": seats,
        # Whether this viewer acts for any figure at all (#180): the roster
        # carries its rename URL only then, and battle.js offers the click on
        # exactly the seats whose facts say so. A spectator's page has none.
        "can_rename_any": any(seat["can_rename"] for seat in seats),
        "pending": pending_payload(battle, actor),
        SURRENDER_CONTEXT: surrender_offer(battle, seats),
        # The turn panel's own words (#94): config/battle-rulings.toml's
        # [turn_panel], once per page, since they cannot change while the
        # server runs, so battle.js prints no wording of its own.
        TURN_PANEL_WORDS_CONTEXT: asdict(words().turn_panel),
        BATTLE_LOG_WORDS_CONTEXT: words().battle_log,
        "advance": advance_control(battle, actor),
        # Who won and what felled the rest, once it is over (#366).
        BATTLE_RESULT_CONTEXT: battle_result.result_of(battle),
        HTH_AGREEMENT_CONTEXT: hth_agreement_panel(battle, actor),
        MAGIC_BOUNDS_CONTEXT: magic_bounds_panel(battle, actor),
        WORKING_GRANTS_CONTEXT: working_grants_panel(battle, actor),
    }


def hth_agreement_panel(battle, actor: Actor) -> dict | None:
    """What the page shows of the "HTH by agreement" ruling (#867), or None.

    Rendered from the battle's record, the one source of truth: the line
    every viewer reads, and, for the fight's Game Master
    (:func:`battle.services.runs_the_seats`, the only one who may change it),
    the marked pairs and the combatants a new pair is chosen from. The words
    are configuration (``battle.wording``). A classic battle has no such
    ruling and gets nothing.

    Args:
        battle: The battle.
        actor: The viewer.
    """
    if battle.rules_profile != TARMAR_PROFILE:
        return None
    record = agreement.Agreement.of(battle)
    rows = list(battle.combatants.order_by("pk"))
    names = {row.pk: row.display_name for row in rows}
    offered = offered_figures(battle, rows)
    hth_words = words().hth_agreement
    return {
        "panel_id": HTH_AGREEMENT_PANEL_ID,
        "record": json.dumps(
            {RULING_RECORD: battle.hth_agreement_json, OFFERED_RECORD: offered},
            sort_keys=True,
        ),
        "words": hth_words,
        "and_word": words().common.and_word,
        "line": agreement.describe(record, names) or hth_words.none_marked,
        "whole_battle": record.whole_battle,
        "pairs": [
            {
                "first": first,
                "second": second,
                "names": agreement.pair_names((first, second), names),
            }
            for first, second in sorted(record.pairs)
        ],
        "can_rule": runs_the_seats(battle, actor.user),
        "combatants": offered,
    }


#: The keys of a ruling panel's ``data-record``, which battle.js compares
#: before it repaints the panel: the ruling, and the figures its form offers,
#: which change when one leaves the board (tarmar-studio #412).
RULING_RECORD = "ruling"
OFFERED_RECORD = "figures"


def offered_figures(battle, rows: list) -> list[dict]:
    """The figures a ruling panel's form offers: those on the board.

    Every seat in a lobby, which has no board yet; once the fight has one,
    not a figure that surrendered or was withdrawn, whose row stays and to
    which no ruling would reach (tarmar-studio #412).

    Args:
        battle: The battle.
        rows: Its ``BattleCombatant`` rows, in the order to offer them.

    Returns:
        ``{"id", "name"}`` for each figure offered.
    """
    on_the_board = profiles.figures_on_the_board(battle)
    return [
        {"id": row.pk, "name": row.display_name}
        for row in rows
        if profiles.stands_on_the_board(on_the_board, row.pk)
    ]


def recorded_ruling(entry: FigureRuling, *, line: str, undo_button: str) -> dict:
    """One recorded ruling for a single figure as its panel draws it
    (battle/_recorded_ruling.html): the figure, the line, when it was made,
    and what a screen reader calls the button that undoes it.

    The button's own word is the same on every entry of a panel, so its
    accessible name carries the entry's line too (``common.undo_named``) and
    no two of a panel's buttons are named alike.

    Args:
        entry: The ruling as the battle's record holds it.
        line: The panel's line for it: what was ruled, for whom and by whom.
        undo_button: The word on the panel's undo button.
    """
    return {
        "combatant_id": entry.combatant_id,
        "line": line,
        "at": datetime.fromisoformat(entry.at),
        "undo_label": words().common.undo_named.format(button=undo_button, line=line),
    }


def magic_bounds_help(
    offered: tuple[str, ...], record: magic_bounds.LiftedBounds
) -> str:
    """What the magic-bounds panel's (?) says (tarmar-studio #335).

    It names the bounds the loaded canon imposes, which the panel offers to
    lift. Under a canon that imposes none, the panel shows only liftings made
    under earlier rules, and the help says so rather than claim a bound the
    rules no longer hold a caster to.

    Args:
        offered: :func:`battle.magic_bounds.offered_bounds`.
        record: The battle's :class:`battle.magic_bounds.LiftedBounds`.

    Returns:
        The help, filled.
    """
    bounds_words = words().magic_bounds
    if offered:
        return bounds_words.help.format(
            bounds=magic_bounds.bound_words(offered),
            hold_again=bounds_words.hold_again,
        )
    return bounds_words.help_earlier_rules.format(
        bounds=magic_bounds.bound_words(
            lifting.subject for lifting in record.in_order()
        )
    )


def magic_bounds_panel(battle, actor: Actor) -> dict | None:
    """What the page shows of the magic-bounds ruling (#37), or None.

    Rendered from the battle's record, the one source of truth: every
    lifting, with who lifted it and when, for every viewer; and, for the
    fight's Game Master (:func:`battle.services.runs_the_seats`, the only one
    who may change it), the forms, offering only the bounds the loaded canon
    imposes (:func:`battle.magic_bounds.offered_bounds`). The words are
    configuration (``battle.wording``). A classic battle, and a Tarmar
    battle under a canon that imposes none of the bounds and with nothing
    lifted, get nothing.

    Args:
        battle: The battle.
        actor: The viewer.
    """
    if battle.rules_profile != TARMAR_PROFILE:
        return None
    record = magic_bounds.LiftedBounds.of(battle)
    offered = magic_bounds.offered_bounds()
    if not offered and not record.entries:
        return None
    rows = list(battle.combatants.order_by("pk"))
    names = {row.pk: row.display_name for row in rows}
    figures = offered_figures(battle, rows)
    bounds_words = words().magic_bounds
    return {
        "panel_id": MAGIC_BOUNDS_PANEL_ID,
        "record": json.dumps(
            {RULING_RECORD: battle.magic_bounds_lifted_json, OFFERED_RECORD: figures},
            sort_keys=True,
        ),
        "words": bounds_words,
        "none_lifted_line": magic_bounds.none_lifted_line(),
        # The (?) names the bounds this panel can lift (tarmar-studio #335):
        # the canon's, or, under a canon that imposes none, those still lifted.
        "help": magic_bounds_help(offered, record),
        "liftings": [
            {
                "bound": lifting.subject,
                **recorded_ruling(
                    lifting,
                    line=bounds_words.lifting_line.format(
                        bound=capfirst(magic_bounds.bound_label(lifting.subject)),
                        name=name_of(names, lifting.combatant_id),
                        by=game_master_name(lifting.by),
                    ),
                    undo_button=bounds_words.hold_again,
                ),
            }
            for lifting in record.in_order()
        ],
        "can_rule": bool(offered) and runs_the_seats(battle, actor.user),
        "combatants": figures,
        "bounds": [
            {"key": bound, "label": capfirst(magic_bounds.bound_label(bound))}
            for bound in offered
        ],
        "fields": {
            "combatant": magic_bounds.COMBATANT_FIELD,
            "bounds": magic_bounds.BOUNDS_FIELD,
            "lifted": magic_bounds.LIFTED_FIELD,
        },
    }


def working_grants_panel(battle, actor: Actor) -> dict | None:
    """What the page shows of the workings a Game Master has granted
    (tarmar-studio #208), or None.

    Rendered from the battle's record, the one source of truth: every grant,
    with who granted it and when, for every viewer, as the battle log
    already tells each of them; and, for the fight's Game Master
    (:func:`battle.services.runs_the_seats`, the only one who may change it),
    the forms. The grant form offers the figures who craft workings and the
    effects that need a grant, both the engine's answers
    (:func:`battle.working_grants.crafts_workings`, asked of
    :func:`battle.working_grants.engine_figures`;
    :func:`battle.working_grants.grantable_effects`), and takes any tier the
    effect is built at: a grant past the figure's tier cap is recorded, and
    its line says it waits on Channel being lifted
    (:func:`battle.working_grants.waits_on_channel`). The words are
    configuration (``battle.wording``).

    A classic battle gets nothing; nor does a Tarmar battle with no grant on
    its record and nothing to grant: one under a canon none of whose workings
    needs a grant, or with no figure who crafts workings. Under such a canon
    a recorded grant is still shown, with its withdrawal, and no form.

    ``record`` is what battle.js compares before it repaints the panel, so
    it carries everything the panel draws that can change under the page:
    the grants, each one's line and whether it waits (lifting Channel changes
    that and leaves the grants alone), and the figures the form offers.

    Args:
        battle: The battle.
        actor: The viewer.
    """
    if battle.rules_profile != TARMAR_PROFILE:
        return None
    record = working_grants.WorkingGrants.of(battle)
    effects = working_grants.grantable_effects()
    if not record.entries and not effects:
        return None
    rules = magic_rules()
    figures = working_grants.engine_figures(battle)
    rows = list(battle.combatants.order_by("pk"))
    names = {row.pk: row.display_name for row in rows}
    grantees = (
        [
            {"id": row.pk, "name": row.display_name}
            for row in rows
            if working_grants.crafts_workings(figures.get(row.pk))
        ]
        if effects
        else []
    )
    if not record.entries and not grantees:
        return None
    grant_words = words().working_grants
    grants = []
    for grant in record.in_order():
        figure = figures.get(grant.combatant_id)
        name = name_of(names, grant.combatant_id)
        waits = (
            figure is not None
            and working_grants.builds(grant.subject, rules)
            and working_grants.waits_on_channel(figure, grant.subject)
        )
        grants.append(
            {
                "working": grant.subject,
                **recorded_ruling(
                    grant,
                    line=grant_words.grant_line.format(
                        working=working_grants.working_label(grant.subject),
                        name=name,
                        by=game_master_name(grant.by),
                    ),
                    undo_button=grant_words.withdraw_button,
                ),
                "waits": (
                    working_grants.waiting_note(grant.subject, name) if waits else ""
                ),
            }
        )
    return {
        "panel_id": WORKING_GRANTS_PANEL_ID,
        "record": json.dumps(
            {
                working_grants.RECORD: battle.workings_granted_json,
                "lines": [[grant["line"], grant["waits"]] for grant in grants],
                OFFERED_RECORD: grantees,
            },
            sort_keys=True,
        ),
        "words": grant_words,
        "grants": grants,
        "can_rule": runs_the_seats(battle, actor.user),
        "figures": grantees,
        "effects": [{"key": effect.key, "label": effect.label} for effect in effects],
        "fields": {
            "combatant": working_grants.COMBATANT_FIELD,
            "working": working_grants.WORKING_FIELD,
            "effect": working_grants.EFFECT_FIELD,
            "tier": working_grants.TIER_FIELD,
            "granted": working_grants.GRANTED_FIELD,
        },
    }


class BattleDetailView(
    BreadcrumbMixin,
    ActivePageMixin,
    DetailView,
):
    """The battle page: lobby while open, arena and log once started.

    Visible to every signed-in user (#250). What the page *offers* depends
    on the viewer: the DM gets the controls, a seated player their own turn
    prompts, and everyone else watches — same arena, roster, and event log,
    no controls (each mutation endpoint enforces that server-side; the
    template merely agrees). A finished battle is the same page with its
    complete event log: the log is server-rendered from the ``BattleEvent``
    rows on every load, so the replay costs spectators nothing and is
    deliberately kept open to them.
    """

    def get_breadcrumb(self, context):
        return trail(
            step("Battles", reverse("battle:list")),
            step(context["battle"].name),
        )

    model = Battle
    template_name = BATTLE_DETAIL_TEMPLATE
    context_object_name = "battle"
    active_page = "battles"

    def get_queryset(self):
        return readable_battles(actor_of(self.request))

    def get(self, request, *args, **kwargs):
        """Send a signed-out visitor to sign in when that would let them in.

        A battle holding a private character is kept from anonymous viewers
        (``readable_battles``), but every signed-in user may read every
        battle (#250). So for a signed-out visitor, a battle that exists and
        is closed to them is a login redirect with ``?next=`` back here
        (issue #339, item 32), not a dead-end 404. The trade-off: the
        redirect tells an anonymous visitor that a battle with this id
        exists -- never its name, roster or anything on the page -- where a
        404 would not. A signed-in reader never hits this branch, and an id
        with no battle behind it is still a 404 for everyone.
        """
        try:
            return super().get(request, *args, **kwargs)
        except Http404:
            if (
                not request.user.is_authenticated
                and Battle.objects.filter(pk=kwargs.get("pk")).exists()
            ):
                return redirect_to_login(request.get_full_path())
            raise

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        battle = context["battle"]
        actor = actor_of(self.request)
        # The adventure dashboard it was reached from (tarmar-studio #573).
        way_back = dashboard_way_back(self.request)
        expedition_id = None if way_back is None else expedition_left(self.request)
        context["way_back"] = way_back
        # The arena's own context (#345): what the arena partial and
        # battle.js need, shared with the GM chat's Battle tab.
        # ``?log=all`` opens the whole event log rather than its last few
        # turns (#662) — a URL, so a reload shows what the reader chose.
        context.update(
            arena_context(
                battle,
                actor,
                show_all_turns=self.request.GET.get("log") == "all",
                expedition_id=expedition_id,
            )
        )
        # The page's own address, which its forms and its poll come back to:
        # the request's is the endpoint's on a page answering a refused post.
        context[PAGE_ADDRESS] = context[
            "full_log_url" if context["showing_all_turns"] else "windowed_log_url"
        ]
        context["combatants"] = battle.combatants.select_related("character", "beast")
        context["is_dm"] = actor.is_dm
        context["is_guest"] = actor.is_guest
        context["guest_notes"] = refusal_words().guest_notes
        context["lobby_words"] = words().lobby
        context["control_words"] = words().control
        context.update(players_panel(context["seats"]))
        # The lobby's own seat, the one this viewer claimed: what its lede,
        # its claim offer and its ready toggle ask about. A maker also sits
        # in their own characters from the setup (#252), which are on the
        # roster, not lobby seats, and hold no place in the queue to start.
        context["my_open_seat"] = battle.combatants.filter(
            actor.seat_filter(), is_open_seat=True
        ).first()
        # Whether the lobby can still offer anyone a seat (issue #339, item
        # 25): the lede used to invite a claim when none was left.
        context["has_open_seat"] = any(
            seat["kind"] == "open" for seat in context["seats"]
        )
        # The seat this viewer sits in, as the seat summary the page renders
        # every other seat from (#339, item 3) — so the "hand my figure to
        # the AI" control on a started battle reads its combatant's mode and
        # control line from the same source the DM's desk does.
        # Every seat this viewer sits in: a Games Master session's fight seats
        # the whole party to its player, who gets a card per figure (#762;
        # this used to take the first and drop the rest). Only figures on the
        # board: one that surrendered or was withdrawn has no player to
        # change (tarmar-studio #412).
        context["my_seat_summaries"] = [
            seat
            for seat in context["seats"]
            if seat["is_you"] and seat["can_set_control"] and seat["on_the_board"]
        ]
        said = words().control
        context["my_figures_lede"] = with_bold_names(
            said.my_figures_lede,
            [seat["display_name"] for seat in context["my_seat_summaries"]],
        )
        context["my_figures_heading"] = (
            said.my_figure_heading
            if len(context["my_seat_summaries"]) == 1
            else said.my_figures_heading
        )
        context["my_figures_help"] = said.my_figures_help.format(ai=said.ai_owner)
        # Deleting a battle (#339, item 5): the same people who may run it.
        context["can_delete"] = context["can_control"]
        # A guest at the cap may not put back a battle the cap would count
        # (#396): the button is disabled and says why, as the endpoint refuses.
        restore_block = (
            guest_restore_blocker(actor.guest_key)
            if battle.is_deleted and actor.is_guest
            else None
        )
        context["restore_refusal"] = (
            restore_block.refusal.sentence
            if restore_block is not None and restore_block.refuses(battle)
            else ""
        )
        # A viewer with no role in a started battle is watching (#250): the
        # header says so, and no control affordance renders for them.
        # A viewer whose only figures have left the board (surrendered or
        # withdrawn) is watching too: "on the board" is what a seat means once
        # the fight has one (tarmar-studio #412).
        context["is_spectator"] = (
            not context["can_control"]
            and not any(
                seat["is_you"] and seat["on_the_board"] for seat in context["seats"]
            )
            and battle.status != Battle.STATUS_LOBBY
        )
        if battle.status == Battle.STATUS_LOBBY:
            # The muster names the rules being joined (#251): under classic
            # rules what a player brings is rebuilt at the start, and the
            # lobby is the last point at which that is news they can act on.
            # Read from the constant rather than matched as a literal in the
            # template, so the profile name lives in one place.
            context["is_classic"] = battle.rules_profile == CLASSIC_PROFILE
            # Places whose characters have died since they were taken hold
            # the start; the lobby names them in one configured sentence.
            context["blocked_line"] = lobby_blocked_line(dead_seats(battle))
            # What starting now would cost (#398): the places still open.
            context["open_places"] = sum(
                seat["kind"] == "open" for seat in context["seats"]
            )
            context["start_question"], context["start_question_button"] = (
                start_question(context["open_places"])
            )
            context["archetypes"] = ARCHETYPES
            # What a claim may bring (#270): your own living, undeleted
            # characters — the same chokepoint claim_seat enforces — a page
            # at a time, newest first, with a search (#864).
            context["claim_picker"] = claim_picker(battle, actor)
        return context


@require_GET
def battle_claim_picker(request, pk) -> HttpResponse:
    """One page of a lobby seat's claim picker (issue #864).

    The viewer's own living characters (``claimable_characters``, what
    ``claim_seat`` accepts), searched by name, for a battle the viewer may
    read. A guest has none.
    """
    actor = actor_of(request)
    battle = get_object_or_404(readable_battles(actor), pk=pk)
    query, page_number = asked_for(request)
    picker = claim_picker(battle, actor, query=query, page_number=page_number)
    return picker_body_response(request, picker, {"battle": battle})


def _detail_with_error(request, battle: Battle, message: str, *, status: int = 400):
    """Re-render the battle page with ``message`` standing on it (#339, item 2).

    Every lobby control — claim, release, ready, start — is a plain HTML
    form, so a refusal answered with ``_json_error`` replaced the whole page
    with a line of raw JSON and stranded the player there. The setup page
    already answers a refused post by re-rendering itself with the reason in
    context; the lobby now does the same. The message is part of the page,
    not a banner on a timer, so a reload shows the muster rather than the
    complaint and nothing vanishes while it is being read.

    Args:
        request: The refused POST.
        battle: The battle whose page to render.
        message: The reason, in the player's words.
        status: HTTP status for the response.

    Returns:
        The rendered battle page, carrying ``error``.
    """
    view = BattleDetailView()
    view.setup(request, pk=battle.pk)
    view.object = battle
    context = view.get_context_data(object=battle)
    context["error"] = message
    return render(request, BATTLE_DETAIL_TEMPLATE, context, status=status)


def _refuse(request, battle: Battle, message: str, *, status: int = 400):
    """Refuse a control post the way its caller asked to be answered.

    The control endpoints serve both the page's plain forms and script; a
    form post gets the page back with the reason on it, and an XHR caller
    keeps the JSON error shape it parses (#339, item 2).
    """
    if wants_json(request):
        return _json_error(message, status=status)
    return _detail_with_error(request, battle, message, status=status)


def _sent_json(request: HttpRequest) -> bool:
    """Whether a control post's body is JSON, rather than a form's fields."""
    return (request.content_type or "").startswith("application/json")


def _posted_fields(
    request: HttpRequest,
) -> tuple[QueryDict | dict, JsonResponse | None]:
    """The fields a control post carries, read the way it sent them.

    How the body is read follows what was sent, and how the post is answered
    follows who asks (``wants_json``): the battle page's scripts send JSON,
    and the GM chat's Battle tab posts the board's own ruling forms as a
    script caller (issue #89), fields and all, to be answered in JSON
    rather than with a redirect that reloads the chat.

    Returns:
        ``(fields, None)``, or ``({}, error_response)`` for a JSON body that
        is not an object.
    """
    return _parse_json_body(request) if _sent_json(request) else (request.POST, None)


def _back_or_detail(request, battle: Battle):
    """Where a form post on a battle lands: the ``next`` it names, when that
    is a page on this site (the GM chat's Battle tab posts from the chat),
    else the battle page."""
    back = str(request.POST.get("next") or "")
    if back and url_has_allowed_host_and_scheme(
        back, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(back)
    return redirect("battle:detail", pk=battle.pk)


@require_POST
@internal_errors_logged(json_only=True)
def battle_advance(request, pk):
    actor, battle = _actor_and_readable_battle(request, pk)
    denied = _control_denied(actor, battle)
    if denied is not None:
        return denied
    try:
        battle, events = advance_turn(battle.pk)
    except StalePools as stale:
        return stale_pools_refused(stale, battle, actor, request)
    except BattleRefusal as refusal:
        # A rule refusing, like the other battle views' refusals: its words,
        # as a 400 (the lobby's, BattleInLobby). Only refusals are caught
        # here; anything else the engine raises is internal text, which the
        # decorator logs and answers with the fixed sentence (#13, #39, #113).
        return _json_error(str(refusal))
    return JsonResponse(battle_payload(battle, actor, events, request))


#: The words of a ruling whose control posts to :func:`_game_masters_ruling`.
RulingWords = HthAgreementWords | MagicBoundsWords | WorkingGrantsWords

#: What a ruling's endpoint hands :func:`_game_masters_ruling`: the service
#: call, given the battle's pk, the actor and the post's fields.
MakesTheRuling = Callable[
    [int, Actor, QueryDict | dict], tuple[Battle, BattleEvent | None]
]


def _game_masters_ruling(
    request: HttpRequest, pk: int, ruling_words: RulingWords, rule: MakesTheRuling
) -> HttpResponse:
    """Answer the post of one of a Game Master's rulings on a battle: the
    steps the rulings' endpoints share (#867, #37, tarmar-studio #208).

    The fight's Game Master only (:func:`battle.services.runs_the_seats`),
    here and in the service ``rule`` calls. A form post lands back where it
    came from (the battle page, or the GM chat's Battle tab), whose panel
    renders from the battle's record; an XHR caller gets the battle payload,
    which carries the record. A refusal is answered the way the caller asked
    to be (:func:`_refuse`).

    Args:
        request: The post.
        pk: The battle's pk.
        ruling_words: The ruling's words; ``game_master_only`` refuses
            everyone else.
        rule: Reads the ruling off the post's fields and calls its service,
            raising ``BattleRefusal`` for a post that names it wrongly.
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    if not runs_the_seats(battle, actor.user):
        return _refuse(request, battle, ruling_words.game_master_only, status=403)
    data, err = _posted_fields(request)
    if err:
        return err
    try:
        battle, _event = rule(battle.pk, actor, data)
    except BattleRefusal as ruling_error:
        return _refuse(request, battle, str(ruling_error))
    if wants_json(request):
        return JsonResponse(battle_payload(battle, actor, [], request))
    return _back_or_detail(request, battle)


def _figure_asked_for(fields: QueryDict | dict, field: str, refusal: str) -> int:
    """The figure a ruling's post names, by its ``BattleCombatant`` pk.

    Args:
        fields: The post's fields.
        field: The field that names the figure.
        refusal: The ruling's words for a post that names none.

    Raises:
        BattleRefusal: With ``refusal``, when the field holds no whole number.
    """
    try:
        return whole_number(fields.get(field))
    except ValueError as unnamed:
        raise BattleRefusal(refusal) from unnamed


@require_POST
@internal_errors_logged()
def battle_hth_agreement(request, pk):
    """Mark or unmark the battle, or a pair, "HTH by agreement" (#867).

    One of the fight's Game Master's rulings (:func:`_game_masters_ruling`).
    ``scope`` is "battle" or "pair"; ``agreed`` marks or unmarks; a pair names
    ``first`` and ``second``.
    """
    hth_words = words().hth_agreement

    def mark_or_unmark(
        battle_pk: int, actor: Actor, data: QueryDict | dict
    ) -> tuple[Battle, BattleEvent | None]:
        scope = str(data.get("scope") or "")
        pair = None
        if scope == "pair":
            pair = (
                _figure_asked_for(data, "first", hth_words.refuse_pair_missing),
                _figure_asked_for(data, "second", hth_words.refuse_pair_missing),
            )
        elif scope != "battle":
            raise BattleRefusal(hth_words.refuse_scope)
        return set_hth_agreement(
            battle_pk,
            actor,
            agreed=_form_flag(data.get("agreed")),
            whole_battle=scope == "battle",
            pair=pair,
        )

    return _game_masters_ruling(request, pk, hth_words, mark_or_unmark)


@require_POST
@internal_errors_logged()
def battle_magic_bounds(request, pk):
    """Lift, or hold again, magic bounds for one figure (#37).

    One of the fight's Game Master's rulings (:func:`_game_masters_ruling`).
    The fields are :data:`battle.magic_bounds.COMBATANT_FIELD`,
    :data:`~battle.magic_bounds.BOUNDS_FIELD` (repeated in a form, a list in
    JSON) and :data:`~battle.magic_bounds.LIFTED_FIELD`.
    """
    bounds_words = words().magic_bounds

    def lift_or_hold(
        battle_pk: int, actor: Actor, data: QueryDict | dict
    ) -> tuple[Battle, BattleEvent | None]:
        if isinstance(data, QueryDict):
            bounds = data.getlist(magic_bounds.BOUNDS_FIELD)
        else:
            bounds = data.get(magic_bounds.BOUNDS_FIELD)
            if not isinstance(bounds, list):
                raise BattleRefusal(bounds_words.refuse_bounds_list)
        return set_magic_bounds_lifted(
            battle_pk,
            actor,
            combatant_id=_figure_asked_for(
                data, magic_bounds.COMBATANT_FIELD, bounds_words.refuse_combatant
            ),
            bounds=[str(bound) for bound in bounds],
            lifted=_form_flag(data.get(magic_bounds.LIFTED_FIELD)),
        )

    return _game_masters_ruling(request, pk, bounds_words, lift_or_hold)


@require_POST
@internal_errors_logged()
def battle_working_grants(request, pk):
    """Grant a figure a working, or withdraw the grant (tarmar-studio #208).

    One of the fight's Game Master's rulings (:func:`_game_masters_ruling`),
    as a lifted bound is. The fields are
    :data:`battle.working_grants.COMBATANT_FIELD`,
    :data:`~battle.working_grants.GRANTED_FIELD`, and the working, by its key
    (:data:`~battle.working_grants.WORKING_FIELD`) or by its effect and its
    tier (:data:`~battle.working_grants.EFFECT_FIELD`,
    :data:`~battle.working_grants.TIER_FIELD`;
    :func:`battle.working_grants.working_asked_for`).
    """
    grant_words = words().working_grants

    def grant_or_withdraw(
        battle_pk: int, actor: Actor, data: QueryDict | dict
    ) -> tuple[Battle, BattleEvent | None]:
        return set_working_granted(
            battle_pk,
            actor,
            combatant_id=_figure_asked_for(
                data, working_grants.COMBATANT_FIELD, grant_words.refuse_combatant
            ),
            working_key=working_grants.working_asked_for(data),
            granted=_form_flag(data.get(working_grants.GRANTED_FIELD)),
        )

    return _game_masters_ruling(request, pk, grant_words, grant_or_withdraw)


@require_POST
@internal_errors_logged()
def combatant_control(request, pk, combatant_id):
    """Name who plays one combatant: its person, or the AI (#308, #337).

    Mid-battle by design: a player who has had enough gives their figure to
    the AI without giving up the seat, and whoever runs the battle can take
    one back. The change lands in the battle log, because a figure that
    starts behaving differently mid-fight otherwise has nothing explaining
    why.
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    combatant = battle.combatants.filter(pk=combatant_id).first()
    if combatant is None:
        return _json_error(refusal_words().services.no_such_combatant, status=404)
    # Whoever acts for the figure sets its mode (decides_for, #308, #180): a
    # held seat's holder or a Game Master, never the battle's maker; an
    # unseated figure's runner, or in a Games Master session's fight a Game
    # Master only (#762).
    refusal = _figure_refusal(actor, battle, combatant)
    if refusal is not None:
        return _refuse(request, battle, refusal, status=403)
    data, err = _posted_fields(request)
    if err:
        return err
    try:
        battle, _combatant, _event = set_combatant_control_mode(
            battle.pk, combatant.pk, str(data.get("control_mode") or ""), by=actor
        )
    except BattleRefusal as mode_error:
        return _refuse(request, battle, str(mode_error))
    if wants_json(request):
        return JsonResponse(battle_payload(battle, actor, [], request))
    return _back_or_detail(request, battle)


@require_POST
@internal_errors_logged()
def combatant_surrender(request, pk, combatant_id):
    """A figure gives up the fight and leaves the board (tarmar-studio #411).

    Asked of whoever acts for the figure (:func:`battle.access.decides_for`):
    a held seat's own player or a Game Master, an unseated figure's runner.
    The page asks first; the post is the answer.
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    combatant = battle.combatants.filter(pk=combatant_id).first()
    if combatant is None:
        return _json_error(refusal_words().services.no_such_combatant, status=404)
    refusal = _figure_refusal(actor, battle, combatant)
    if refusal is not None:
        return _refuse(request, battle, refusal, status=403)
    try:
        battle, events = surrender(battle.pk, combatant.pk)
    except BattleRefusal as refused:
        return _refuse(request, battle, str(refused))
    if wants_json(request):
        return JsonResponse(battle_payload(battle, actor, events, request))
    return _back_or_detail(request, battle)


@require_POST
def battle_delete(request, pk):
    """Take a battle off the lists, keeping the fight itself (#339, item 5).

    A soft delete, exactly as ``characters.views.delete_character`` does it:
    the flag and the moment go on, the row and its whole event log stay, and
    :func:`battle_restore` puts it back. A battle is a replayable record and
    a GM session may point at one, so "clear this off my list" must not be
    the same act as destroying it.

    Whoever runs the battle may delete it (its DM, or the account or guest
    that made it). Deleting an already-deleted battle is a 404 rather than a
    second write, which is also what stops a double-submit from moving
    ``deleted_at``.

    Deleted from a page reached from an adventure dashboard, it goes back
    there (tarmar-studio #573); from anywhere else, to the battle list.
    """
    actor = actor_of(request)
    battle = get_object_or_404(deletable_battles(actor), pk=pk, is_deleted=False)
    battle.is_deleted = True
    battle.deleted_at = timezone.now()
    battle.save(update_fields=["is_deleted", "deleted_at", "updated_at"])
    logger.info(
        "BATTLE_DELETE: battle=%s (pk=%s) soft-deleted",
        battle.name,
        battle.pk,
    )
    way_back = dashboard_way_back(request)
    return redirect("battle:list" if way_back is None else way_back.url)


@require_POST
def battle_restore(request, pk):
    """Put a soft-deleted battle back on the lists (#339, item 5).

    The same people who may delete a battle may restore it. Deliberately
    wider than ``characters``' manager-only restore: a player who can hide
    their own battle and then cannot get it back has been handed a one-way
    door dressed as a tidy-up.

    A guest at the live cap is refused a battle the cap would count again
    (:func:`battle.limits.guest_restore_blocker`, issue #396), with the cap's
    sentence and its wait as ``Retry-After``, as the create endpoint refuses.
    """
    actor = actor_of(request)
    battle = get_object_or_404(deletable_battles(actor), pk=pk, is_deleted=True)
    if actor.is_guest:
        # A guest at the cap may not bring back one more battle going
        # (#396); a Game Master or a signed-in player has no cap.
        block = guest_restore_blocker(actor.guest_key)
        if block is not None and block.refuses(battle):
            return too_many_requests_json(
                block.refusal.sentence, block.refusal.wait_seconds
            )
    battle.is_deleted = False
    battle.deleted_at = None
    battle.save(update_fields=["is_deleted", "deleted_at", "updated_at"])
    return _back_or_detail(request, battle)


@require_POST
@internal_errors_logged(json_only=True)
def battle_restart(request, pk):
    """Replay from turn 0 with the same roster and seed (issue #188).

    Answers in the advance endpoint's shape — status, turn, state, events —
    so the page re-renders through exactly the path an advance takes. The
    event list is empty, because restart clears the log, but for the line
    naming who stays dead (#854).

    ``empty_log_html`` is the no-turns notice from ``battle/_log_empty.html``,
    the partial ``_arena.html`` renders for a battle with no events, so the
    log a restart leaves behind is the one a reload shows (#508).
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    denied = _control_denied(actor, battle)
    if denied is not None:
        return denied
    if not commands_foes(actor, battle):
        return _json_error(refusal_words().views.foes_belong_to_game_master, status=403)
    try:
        battle = restart_battle(battle.pk, is_game_master=actor.is_dm)
    except BattleRefusal as restart_error:
        return _json_error(str(restart_error))
    # The one line a restart writes -- who stays dead, because the record
    # says so (#854) -- comes back with it, so the log says why a figure is
    # still down without a reload.
    payload = battle_payload(
        battle,
        actor,
        list(
            battle.events.filter(
                payload__has_any_keys=["laid_dead", "withdrawn_kept_off"]
            ).order_by(BattleEvent.SEQUENCE)
        ),
        request,
    )
    payload["empty_log_html"] = render_to_string(
        "battle/_log_empty.html", {"can_control": can_control(actor, battle)}
    )
    return JsonResponse(payload)


@require_POST
@internal_errors_logged()
def battle_resnapshot(request, pk):
    """A Game Master takes a fight's pools from the character records (#842).

    The control the stale-pools notice offers. A form post goes back to the
    page it came from (the battle page, or the Games Master chat whose Battle
    tab holds the board) when that is a page of this site; an XHR caller
    gets the battle payload.
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    denied = _control_denied(actor, battle)
    if denied is not None:
        return denied
    try:
        battle = resnapshot_pools(battle.pk, is_game_master=actor.is_dm)
    except BattleRefusal as refusal:
        return _refuse(request, battle, str(refusal))
    if wants_json(request):
        return JsonResponse(battle_payload(battle, actor, [], request))
    return _back_or_detail(request, battle)


# Single source of truth for how long a combatant name may be: the model.
COMBATANT_NAME_MAX_LENGTH = column_length(BattleCombatant, "display_name")

# characters.constants.CHARACTER_NAME_PATTERN plus parentheses, which
# duplicated beast names ("Cougar (2)") already carry.
COMBATANT_NAME_PATTERN = re.compile(
    rf"\A[{CHARACTER_NAME_CHARACTERS}()]+\Z", re.UNICODE
)


@require_POST
@internal_errors_logged(json_only=True)
def battle_rename(request, pk):
    """Rename one combatant: row, state_json, future event names.

    Whoever acts for the figure (:func:`battle.access.decides_for`, #180): a
    held seat's own player or a Game Master, never the battle's maker; an
    unseated figure's runner. The figure is read before the name is, so a
    stranger's answer is the refusal, not a note on their spelling (#182).
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    data, err = _parse_json_body(request)
    if err:
        return err
    combatant_id_raw = data.get("combatant_id")
    if combatant_id_raw is None:
        return _json_error(refusal_words().views.numeric_combatant_id)
    try:
        combatant_id = whole_number(combatant_id_raw)
    except ValueError:
        return _json_error(refusal_words().views.numeric_combatant_id)
    combatant = battle.combatants.filter(pk=combatant_id).first()
    if combatant is None:
        return _json_error(refusal_words().services.no_such_combatant, status=404)
    refusal = _figure_refusal(actor, battle, combatant)
    if refusal is not None:
        return _json_error(refusal, status=403)
    name = data.get("name") or ""
    # A list has no strip(); it raised AttributeError, a 500 (#767).
    if not isinstance(name, str):
        return _json_error(refusal_words().views.combatant_needs_name)
    name = name.strip()
    if not name:
        return _json_error(refusal_words().views.combatant_needs_name)
    refusal = too_long("Name", name, COMBATANT_NAME_MAX_LENGTH)
    if refusal:
        return _json_error(refusal)
    if not COMBATANT_NAME_PATTERN.match(name):
        return _json_error(refusal_words().views.name_characters)
    try:
        battle, combatant = rename_combatant(battle.pk, combatant_id, name)
    except BattleRefusal as rename_error:
        return _json_error(str(rename_error))
    # The whole battle payload, as a poll answers: a rename while the battle
    # waits writes the pause's menu and turn so far again (tarmar-studio
    # #340), and the page that renamed repaints them from this answer at
    # once, rather than holding the old menu until its next poll.
    return JsonResponse(
        {
            "success": True,
            "name": combatant.display_name,
            **battle_payload(battle, actor, [], request),
        }
    )


@require_POST
@internal_errors_logged()
def battle_start(request, pk):
    """Close the lobby and start the battle: its DM or its maker (#305).

    The start removes every open place, so the form posts how many the page
    showed, and the start is refused if more are open now (#398).
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    if not can_control(actor, battle):
        return _detail_with_error(
            request,
            battle,
            refusal_words().views.start_denied,
            status=403,
        )
    # "²" passed isdecimal() and a 5,000-digit run reached int() (#442).
    try:
        open_places_seen = database_integer(request.POST.get("open_places", ""))
    except ValueError:
        open_places_seen = 0
    try:
        start_battle(battle.pk, open_places_seen=open_places_seen)
    except BattleRefusal as start_error:
        return _detail_with_error(request, battle, str(start_error))
    return _back_or_detail(request, battle)


@require_POST
@internal_errors_logged()
def seat_claim(request, pk, combatant_id):
    """Claim one open seat, bringing or generating a character.

    Open to anyone who can read the battle, guests included (#305) — a
    guest may only generate, which ``services.claim_seat`` refuses rather
    than silently ignores, and the lobby says so beside the control.
    """
    actor, battle = _actor_and_readable_battle(request, pk, claim=True)
    character_id_raw = (request.POST.get("character_id") or "").strip()
    character_id = None
    if character_id_raw:
        try:
            character_id = int(character_id_raw)
        except ValueError:
            return _detail_with_error(
                request, battle, common_refusal_words().requests.numeric_character_id
            )
    archetype = (request.POST.get("archetype") or "").strip()
    try:
        claim_seat(
            battle.pk,
            combatant_id,
            actor.user,
            guest_key=actor.guest_key,
            character_id=character_id,
            archetype=archetype,
        )
    except BattleRefusal as claim_error:
        return _detail_with_error(request, battle, str(claim_error))
    return _back_or_detail(request, battle)


@require_POST
@internal_errors_logged()
def seat_release(request, pk, combatant_id):
    """Give a claimed seat back to the lobby (its holder, or any DM)."""
    actor, battle = _actor_and_readable_battle(request, pk)
    try:
        release_seat(battle.pk, combatant_id, actor.user, guest_key=actor.guest_key)
    except BattleRefusal as release_error:
        return _detail_with_error(request, battle, str(release_error))
    return _back_or_detail(request, battle)


@require_POST
@internal_errors_logged()
def seat_ready(request, pk, combatant_id):
    """Set your seat's ready flag; may auto-start the battle (see services)."""
    actor, battle = _actor_and_readable_battle(request, pk)
    ready = _form_flag(request.POST.get("ready"))
    try:
        set_seat_ready(
            battle.pk,
            combatant_id,
            actor.user,
            guest_key=actor.guest_key,
            ready=ready,
        )
    except BattleRefusal as ready_error:
        return _detail_with_error(request, battle, str(ready_error))
    return _back_or_detail(request, battle)


def _seat_hand_off(
    request,
    pk: int,
    combatant_id: int,
    hand_off: Callable[..., tuple[BattleCombatant, BattleEvent | None]],
) -> HttpResponse:
    """Run a seat hand-off and answer in the battle payload's shape.

    Only ``battle.js`` posts these (the roster card's button), so the answer
    is always JSON, as the advance endpoint's is: the roster that comes back
    says who plays the figure now, and the log's line comes with it.
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    # A guest is refused by the service itself, in that service's words.
    try:
        _seat, event = hand_off(battle.pk, combatant_id, actor.user)
    except BattleRefusal as refusal:
        return _json_error(str(refusal), status=403)
    battle.refresh_from_db()
    return JsonResponse(
        battle_payload(battle, actor, [event] if event is not None else [], request)
    )


@require_POST
@internal_errors_logged(json_only=True)
def seat_take(request, pk, combatant_id):
    """A Game Master takes the seat of a character's absent owner (#853)."""
    return _seat_hand_off(
        request,
        pk,
        combatant_id,
        lambda battle_id, seat_id, user: take_seat(
            battle_id, seat_id, game_master=user
        ),
    )


@require_POST
@internal_errors_logged(json_only=True)
def seat_return(request, pk, combatant_id):
    """Hand a taken seat back to the character's owner (#853)."""
    return _seat_hand_off(
        request,
        pk,
        combatant_id,
        lambda battle_id, seat_id, user: return_seat(battle_id, seat_id, user=user),
    )


@require_POST
@internal_errors_logged(json_only=True)
def seat_take_up(request, pk, combatant_id):
    """A character nobody plays goes to its owner (tarmar-studio #316)."""
    return _seat_hand_off(
        request,
        pk,
        combatant_id,
        lambda battle_id, seat_id, user: take_up_seat(battle_id, seat_id, user=user),
    )


def _posted_hex(posted: object) -> tuple[int, int] | None:
    """A hex off a request's JSON, ``[q, r]``, or ``None`` when none was sent.

    Read by the engine's own rule for a hex a caller names, which converts
    nothing: ``[1.9, 0]``, ``["1", "0"]`` and ``[true, false]`` are no hexes,
    where rounding one would move or aim at a hex nobody named.

    Raises:
        ValueError: it is not a pair of whole numbers.
    """
    return None if posted is None else hexes.as_hex(posted)


@require_POST
@internal_errors_logged(json_only=True)
def battle_act(request, pk):
    """The awaited player's turn choice (or the DM handing it to the AI).

    Records the choice and resumes the paused turn; answers in the advance
    endpoint's shape so the page applies it exactly like an advance.

    ``combatant_id`` and ``turn`` are required and name the pause the choice
    was composed for (#644): the service refuses a submission that names a
    different one rather than applying it to whoever is awaited now.
    ``push_mana`` (optional, 0 when absent) picks a pushed cast the menu
    offered (#960), ``borrow`` (optional, false when absent) a borrowing
    cast (tarmar-engine #28), ``anchor_target`` (optional, null when
    absent) the combatant whose Runaway an anchor takes back (tarmar-engine
    #30), ``counter_mana`` (optional, null when absent) the mana a
    counter commits against the caster ``target_id`` names (tarmar-engine
    #31), and ``true_cast`` (optional, false when absent) a True cast
    (tarmar-engine #77). A craft is the craft letter with the working's key
    as ``spell_key``, and takes no field of its own. ``destination``
    (optional, null when absent) is the hex an option that places the figure
    moves it to (#819), and ``target_hex`` (optional, null when absent) the
    hex a spell is aimed at in place of a figure, sent with no ``target_id``
    (#365); each is ``[q, r]``, two whole numbers.
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    # Who may answer the pause is decided before the body is read (#182): a
    # viewer who does not act for the awaited figure (decides_for, #180) is
    # refused whatever they posted, and never learns what a good post looks
    # like. With no pause to answer, the service says so from the body.
    awaited = battle.combatants.filter(
        pk=(battle.pending_input_json or {}).get("combatant_id")
    ).first()
    if awaited is not None and not decides_for(actor, battle, awaited):
        return _json_error(refusal_words().services.not_your_combatant, status=403)
    data, err = _parse_json_body(request)
    if err:
        return err
    as_ai = bool(data.get("ai"))
    try:
        combatant_id = whole_number(data["combatant_id"])
    except (KeyError, ValueError):
        return _json_error(refusal_words().views.choice_combatant_id)
    try:
        turn = whole_number(data["turn"])
    except (KeyError, ValueError):
        return _json_error(refusal_words().views.choice_turn)
    target_id_raw = data.get("target_id")
    target_id = None
    if target_id_raw is not None:
        try:
            target_id = whole_number(target_id_raw)
        except ValueError:
            return _json_error(refusal_words().views.numeric_target_id)
    try:
        push_mana = whole_number(data.get("push_mana") or 0)
    except ValueError:
        return _json_error(refusal_words().views.numeric_push_mana)
    borrow = data.get("borrow", False)
    if not isinstance(borrow, bool):
        return _json_error(refusal_words().views.borrow_true_or_false)
    true_cast = data.get("true_cast", False)
    if not isinstance(true_cast, bool):
        return _json_error(refusal_words().views.true_cast_true_or_false)
    anchor_target_raw = data.get("anchor_target")
    anchor_target = None
    if anchor_target_raw is not None:
        try:
            anchor_target = whole_number(anchor_target_raw)
        except ValueError:
            return _json_error(refusal_words().views.numeric_anchor_target)
    counter_mana_raw = data.get("counter_mana")
    counter_mana = None
    if counter_mana_raw is not None:
        try:
            counter_mana = whole_number(counter_mana_raw)
        except ValueError:
            return _json_error(refusal_words().views.numeric_counter_mana)
    try:
        destination = _posted_hex(data.get("destination"))
    except ValueError:
        return _json_error(refusal_words().views.destination_is_hex)
    try:
        target_hex = _posted_hex(data.get("target_hex"))
    except ValueError:
        return _json_error(refusal_words().views.target_hex_is_hex)
    try:
        battle, events = record_player_action(
            battle.pk,
            actor.user,
            guest_key=actor.guest_key,
            combatant_id=combatant_id,
            turn=turn,
            letter=str(data.get("letter") or ""),
            target_id=target_id,
            spell_key=str(data.get("spell_key") or ""),
            push_mana=push_mana,
            borrow=borrow,
            anchor_target=anchor_target,
            counter_mana=counter_mana,
            true_cast=true_cast,
            destination=destination,
            target_hex=target_hex,
            as_ai=as_ai,
            # The menu the page composed the choice on (#215 review). A body
            # without one comes from a tab still running a battle.js from
            # before the token, which a pause carrying a token refuses and
            # asks to be reloaded. A pause stored before the token is held to
            # the figure and turn alone. The service, which scripts and tests
            # call with no menu, stays lenient; this is decided there, under
            # the battle's lock.
            menu=str(data[MENU_TOKEN_KEY]) if MENU_TOKEN_KEY in data else NO_MENU_SENT,
        )
    except StalePools as stale:
        # The choice resumes the turn, which a record-writing fight whose
        # records moved refuses as the advance does (#112).
        return stale_pools_refused(stale, battle, actor, request)
    except BattleRefusal as act_error:
        return _json_error(str(act_error))
    return JsonResponse(battle_payload(battle, actor, events, request))


@require_GET
@internal_errors_logged(json_only=True)
def battle_state(request, pk):
    """Poll endpoint: the battle's current shape, plus events after a marker.

    ``?after=<sequence>`` returns only events later than that battle-global
    sequence number, so followers append incrementally; omitted, no events
    are included (the page already rendered them server-side).
    """
    actor, battle = _actor_and_readable_battle(request, pk)
    after_raw = (request.GET.get("after") or "").strip()
    events = []
    if after_raw:
        try:
            after = database_integer(after_raw)
        except ValueError:
            return _json_error(refusal_words().views.numeric_after_marker)
        events = list(battle.events.filter(sequence__gt=after))
    return JsonResponse(battle_payload(battle, actor, events, request))
