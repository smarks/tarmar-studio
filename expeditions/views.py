"""The adventure dashboard's pages and endpoints (issue #427).

Every page and endpoint is a Game Master's or an admin's alone: the pages
through :class:`common.mixins.DMToolsAccessMixin`, as the other DM tools are,
and the endpoints through :func:`game_master_endpoint`. The services refuse
anyone else again (:func:`expeditions.services.require_game_master`), so a
view that forgot its gate still changes nothing.

No GET here writes or locks anything. A change is a POST that answers in
JSON with the panels it touched re-rendered from the database, and
``static/js/expedition.js`` puts them in place, so what is on screen is always
what the server drew from the records.
"""

from __future__ import annotations

import functools
import json
import logging
import re
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from http import HTTPStatus
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db.models import F
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.views import View
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import DetailView, FormView, ListView

from battle.generation import ARCHETYPES
from bestiary.generation import DIFFICULTY_BANDS, catalog_queryset
from bestiary.models import CATEGORY_CHOICES
from characters.attack import MAX_SITUATIONAL
from characters.constants import MAX_DEATH_CAUSE_LENGTH
from characters.models import Character
from characters.services import CharacterChangeError
from characters.views.characters import pool_value
from common.breadcrumbs import BreadcrumbMixin, step, trail
from common.decorators import internal_errors_logged
from common.framing import may_frame_own_pages
from common.helpers import _json_error, _parse_json_body, database_integer
from common.mixins import DMToolsAccessMixin
from common.pagination import PAGE_SIZE
from common.pickers import asked_for, picker_body_response
from common.refusal_words import refusal_words as common_refusal_words
from common.wording import fill_with_markup, link_markup
from encounters.generation import TERRAINS
from gm.foe_people import FOE_NAME_MAX_LENGTH, PERSON_ARCHETYPES
from parties.refusal_words import refusal_words as parties_refusal_words

from . import days as day_count
from . import initiative, person_tables, services
from .cards import CardFinder, member_cards
from .combat import (
    arc_choices,
    combat_table,
    in_the_turn_shown,
)
from .due import bench_drawn, take_the_others_initiative
from .encounters import (
    MAX_ADDED_AT_ONCE,
    MIN_ADDED_AT_ONCE,
    encounter_groups,
    random_picks_with_a_beast,
)
from .events import newest_events
from .forms import ExpeditionForm
from .log_entries import heading_of, said_together
from .models import (
    FIGURE_NAME_MAX_LENGTH,
    MAX_DAYS_IN_WILDERNESS,
    MAX_RANGE_HEXES,
    NOTES_MAX_LENGTH,
    Encounter,
    Expedition,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
)
from .new_character import create_character
from .panels import (
    DAYS_PANELS,
    HAPPENED_PANELS,
    PANEL_COMBAT,
    PANEL_DAYS,
    PANEL_ENCOUNTERS,
    PANEL_LOG,
    PANEL_MONSTERS,
    PANEL_PARTY,
    PANEL_PARTY_GONE,
    PANEL_SAVES,
    PANEL_TOP_BAR,
    drawn,
)
from .pickers import (
    OFFERS_NEW_PARAMETER,
    OFFERS_NEW_VALUE,
    PARTY_FIELD,
    addable_picker,
    chosen_party,
    has_addable,
    party_picker,
)
from .refine import refine_form
from .saves_waiting import WAITING_PLACES, WAITING_TEMPLATE, waiting_at
from .seating import figure_ref, member_ref
from .undo import offer
from .wording import words

logger = logging.getLogger(__name__)

#: The ``active_page`` every expedition page marks in the site menu.
ACTIVE_PAGE = "expeditions"

#: The query parameter that turns the list page's second list, the deleted
#: expeditions, which pages apart from the expeditions themselves.
DELETED_PAGE_PARAM = "deleted_page"
#: What a press sends back of the survival saves its page was showing
#: (:attr:`expeditions.due.RollSet.shown`; ``expedition.js`` adds it to every
#: post).
SAVES_SHOWN = "saves_shown"

#: When what an answer draws was read, in microseconds since 1970 by the
#: server's clock, which a number in JavaScript holds exactly.
READ_AT = "read_at"
#: ListView's own parameter, which turns the expeditions.
LIST_PAGE_PARAM = "page"

#: The panels an endpoint's answer carries, by the name the page's script
#: finds each one's element by (``data-expedition-panel``).
#: (:mod:`expeditions.panels` holds the names.)
DASHBOARD_TEMPLATE = "expeditions/dashboard.html"
PANEL_TEMPLATES = {
    PANEL_PARTY: "expeditions/_party_panel.html",
    PANEL_LOG: "expeditions/_log.html",
    PANEL_DAYS: "expeditions/_days_panel.html",
    PANEL_ENCOUNTERS: "expeditions/_encounters_panel.html",
    PANEL_MONSTERS: "expeditions/_monsters_panel.html",
    PANEL_COMBAT: "expeditions/_combat_panel.html",
    PANEL_SAVES: "expeditions/_saves_panel.html",
    PANEL_TOP_BAR: "expeditions/_top_bar_facts.html",
    PANEL_PARTY_GONE: "expeditions/_party_gone.html",
}
#: The panels each kind of change draws again: its own and the log, and no
#: other, so a figure being typed in another panel is never drawn over.
#:
#: The combat panel goes with every change to a fighter (who is in the party,
#: who stands, what anyone has left): each of its cards and each of its lines
#: is read from those records, and would otherwise say what was true a moment
#: ago. What is typed in it and not sent is kept, as in any panel.
PARTY_CHANGE_PANELS = drawn(PANEL_PARTY, PANEL_COMBAT, PANEL_LOG)
#: What goes with one card drawn again after a change that was logged.
CARD_CHANGE_PANELS = drawn(PANEL_COMBAT, PANEL_LOG)
DAYS_CHANGE_PANELS = drawn(PANEL_DAYS, PANEL_LOG)
#: Days whose checks met an encounter stood figures, as a roll does.
DAYS_STOOD_PANELS = drawn(PANEL_DAYS, PANEL_MONSTERS, PANEL_COMBAT, PANEL_LOG)
#: A terrain set: the days panel says how days are now checked, and the
#: encounters panel's terrain starts at it.
TERRAIN_CHANGE_PANELS = drawn(PANEL_DAYS, PANEL_ENCOUNTERS, PANEL_LOG)
#: The turn the page showed, as a press at the table or on a death sends it.
TURN = "turn"

#: What the days endpoint reads off its body: one step, the count outright, or
#: the terrain the party is in.
DAYS_STEP = "step"
DAYS_COUNT = "days"
DAYS_TERRAIN = "terrain"
#: The count the page showed when a step or a count was asked for.
DAYS_SEEN = "seen_days"
#: The terrain the page showed when any of the three was asked for.
DAYS_SEEN_TERRAIN = "seen_terrain"
#: The step as the page's form sends it.
DAY_STEP_SENT = str(day_count.DAY_STEP)

#: What the autosave endpoint reads off its body, as ``autosave.js`` sends it.
FIELD_KEY = "field"
VALUE_KEY = "value"
#: And what the page adds to it: the text the box started from.
WAS_KEY = "was"


class ExpeditionAccessMixin(DMToolsAccessMixin):
    """The gate on every expedition page: a signed-in Game Master or admin."""

    active_page = ACTIVE_PAGE


def _list_step() -> dict[str, str]:
    """The trail's step back to the list of expeditions."""
    return step(words().list_page.title, reverse("expeditions:list"))


class ExpeditionListView(BreadcrumbMixin, ExpeditionAccessMixin, ListView):
    """Every expedition: those under way first, then the ended, newest first."""

    template_name = "expeditions/expedition_list.html"
    context_object_name = "expeditions"
    paginate_by = PAGE_SIZE

    def get_queryset(self):
        return (
            Expedition.objects.filter(is_deleted=False)
            .select_related("party")
            .order_by(F("ended_at").desc(nulls_first=True), "-created_at", "-pk")
        )

    def get_breadcrumb(self, context):
        return trail(_list_step())

    @staticmethod
    def deleted_expeditions():
        """The deleted expeditions, most lately deleted first; the pk settles
        a tie, so a row stays on one page (issue #950)."""
        return Expedition.objects.filter(is_deleted=True).order_by("-deleted_at", "-pk")

    def get_context_data(self, **kwargs):
        """Both lists are paged, each on its own parameter, and each pager's
        links keep the other list's page (as the bestiary's two do, #674)."""
        context = super().get_context_data(**kwargs)
        deleted_page = Paginator(self.deleted_expeditions(), PAGE_SIZE).get_page(
            self.request.GET.get(DELETED_PAGE_PARAM)
        )
        list_page = context["page_obj"]
        context.update(
            words=words().list_page,
            deleted_expeditions=deleted_page.object_list,
            deleted_page=deleted_page,
            deleted_is_paginated=deleted_page.has_other_pages(),
            deleted_page_param=DELETED_PAGE_PARAM,
            list_query=self._other_page(DELETED_PAGE_PARAM, deleted_page.number),
            deleted_query=self._other_page(LIST_PAGE_PARAM, list_page.number),
        )
        return context

    @staticmethod
    def _other_page(parameter: str, number: int) -> str:
        """What a pager's links carry for the other list: its page, past 1."""
        return f"{parameter}={number}" if number > 1 else ""


class ExpeditionCreateView(BreadcrumbMixin, ExpeditionAccessMixin, FormView):
    """Start an expedition: a name, and an existing party or a new one."""

    template_name = "expeditions/expedition_form.html"
    form_class = ExpeditionForm

    def get_breadcrumb(self, context):
        return trail(_list_step(), step(words().create_page.title))

    def _raw_party(self) -> str:
        """The party the form names, as sent: ``""`` for a new one."""
        source = self.request.POST if self.request.method == "POST" else {}
        return str(source.get(PARTY_FIELD, "")).strip()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        raw_party = self._raw_party()
        context.update(
            words=words().create_page,
            party_picker=party_picker(raw_party, offers_new=True),
            form_party=raw_party,
            new_party_option=words().create_page.new_party_option,
        )
        return context

    def form_valid(self, form):
        raw_party = self._raw_party()
        party = chosen_party(raw_party)
        if raw_party and party is None:
            form.add_error(None, words().refusals.unknown_party)
            return self.form_invalid(form)
        try:
            expedition = services.create_expedition(
                self.request.user, form.cleaned_data["name"], party
            )
        except services.ExpeditionRefusal as refusal:
            form.add_error(None, str(refusal))
            return self.form_invalid(form)
        return redirect(expedition)


class ExpeditionPartyPickerView(ExpeditionAccessMixin, View):
    """One page of the party picker, for ``picker.js`` as he types."""

    def get(self, request, *args, **kwargs):
        raw_party = request.GET.get(PARTY_FIELD, "").strip()
        offers_new = request.GET.get(OFFERS_NEW_PARAMETER) == OFFERS_NEW_VALUE
        query, page_number = asked_for(request)
        picker = party_picker(
            raw_party, offers_new=offers_new, query=query, page_number=page_number
        )
        return picker_body_response(
            request,
            picker,
            {
                "form_party": raw_party,
                "new_party_option": (
                    words().create_page.new_party_option if offers_new else ""
                ),
            },
        )


def dashboard_context(request: HttpRequest, expedition: Expedition) -> dict[str, Any]:
    """Everything the dashboard and its panels render, read fresh.

    Reads only, but for one thing: drawing the combat workbench or the
    survival saves throws the dice owed that nothing has thrown yet
    (:func:`expeditions.due.bench_drawn`).

    Args:
        request: The request, for who is looking.
        expedition: The expedition.

    Returns:
        The context every dashboard template and panel partial reads.
    """
    party = services.live_party(expedition)
    # Who at the table a live battle on the hex board holds: read once, for
    # the cards of all three panels and the workbench.
    fights = services.live_fights(expedition)
    said = words().dashboard
    context: dict[str, Any] = {
        "expedition": expedition,
        # With no party left: an expedition under way is asked for another,
        # and one that has ended is only told.
        "no_party_notice": (
            said.no_party_notice
            if expedition.is_under_way
            else said.no_party_ended_notice
        ),
        "party": party,
        "disbanded_party": (
            expedition.party if expedition.party and party is None else None
        ),
        "members": services.member_rows(expedition, request.user, fights),
        "log": newest_events(expedition),
        # What Undo would take back now, or why it is stopped: read when the
        # log is drawn.
        "undo": functools.partial(offer, expedition),
        "can_change": expedition.is_under_way,
        "words": said,
        "top_bar_words": words().top_bar,
        # The bar's New expedition is the list page's own button.
        "list_words": words().list_page,
        # Whether the bar names the fight's turn, which may be turn 0.
        "fight_is_on": initiative.fight_is_on(expedition),
        # The question before Delete says what goes with it when people
        # stand on the dashboard.
        "delete_question": (
            said.delete_confirm_people
            if expedition.figures.filter(
                encounter__cleared_at__isnull=True, character__isnull=False
            ).exists()
            else said.delete_confirm
        ),
        "party_words": words().party_panel,
        "days_words": words().days_panel,
        "day_step": day_count.DAY_STEP,
        # What the days panel says of the encounter check: read when drawn.
        "day_check": functools.partial(day_count.check_note, expedition),
        # Why each of its controls is off, or "": read when drawn.
        "days_controls": functools.partial(day_count.days_controls, expedition),
        # Whether the expedition has no terrain yet: read when drawn.
        "days_no_terrain": functools.partial(day_count.has_no_terrain, expedition),
        "encounters_words": words().encounters_panel,
        "monsters_words": words().monsters_panel,
        "combat_words": words().combat_panel,
        "refusal_words": words().refusals,
        "edit_panel_words": words().edit_panel,
        # Seats every fighter and reads every pairing: only when drawn.
        "combat": functools.partial(combat_table, expedition, fights),
        # Each arc with its label: its word and what the engine adds for it.
        "arcs": arc_choices,
        "max_range": MAX_RANGE_HEXES,
        "max_modifier": MAX_SITUATIONAL,
        # The combat workbench as this Game Master left it, with the roll it
        # asks for, the rolls for initiative and the survival saves: read when
        # one of the panels that shows any of it is drawn, and once for them
        # all.
        "bench_drawn": functools.cache(
            functools.partial(bench_drawn, expedition, request.user, fights=fights)
        ),
        "action_words": words().action_panel,
        "free_words": words().free_options,
        "roll_words": words().roll,
        "workbench_words": words().workbench,
        # The band a total of initiative set by hand is held to.
        "lowest_initiative": initiative.LOWEST_TOTAL,
        "highest_initiative": initiative.HIGHEST_TOTAL,
        # Read when a template draws them, so an answer that carries the
        # party's panel alone does not read the monsters.
        "encounter_groups": functools.partial(encounter_groups, expedition, fights),
        "terrains": TERRAINS,
        "categories": CATEGORY_CHOICES,
        "difficulties": list(DIFFICULTY_BANDS),
        "min_added": MIN_ADDED_AT_ONCE,
        "max_added": MAX_ADDED_AT_ONCE,
        # The kinds and difficulties "add at random" finds a beast among:
        # read when the encounters panel is drawn, and only then.
        "random_picks": random_picks_json,
        "person_max_length": FOE_NAME_MAX_LENGTH,
        "figure_name_max_length": FIGURE_NAME_MAX_LENGTH,
        "refine": refine_form(),
        # What the loaded canon calls its tables for a person met, or "":
        # read from the canon's page when a person's card is drawn, and
        # once for however many cards one answer draws.
        "person_tables_title": functools.cache(person_tables.page_title),
        "notes_words": words().notes_panel,
        "create_words": words().create_page,
        "log_words": words().log,
        "max_days": MAX_DAYS_IN_WILDERNESS,
        "name_max_length": Expedition._meta.get_field("name").max_length,
        "notes_max_length": NOTES_MAX_LENGTH,
        "death_cause_max_length": MAX_DEATH_CAUSE_LENGTH,
        "active_page": ACTIVE_PAGE,
    }
    if party is not None:
        context["party_line"] = fill_with_markup(
            words().dashboard.party_line,
            party=link_markup(party.get_absolute_url(), party.name),
        )
    roster = services.roster_party(expedition)
    if roster is not None:
        context["can_add"] = True
        if has_addable(request.user, roster):
            context["addable_picker"] = addable_picker(request.user, expedition, roster)
    if expedition.party is None and expedition.is_under_way:
        context["party_picker"] = party_picker(offers_new=False)
        context["form_party"] = ""
    return context


def random_picks_json() -> str:
    """The pairs "add at random" finds a beast among
    (:func:`expeditions.encounters.random_picks_with_a_beast`), as JSON for
    the at-random form to carry to ``expedition.js``."""
    return json.dumps(random_picks_with_a_beast())


class ExpeditionDashboardView(BreadcrumbMixin, ExpeditionAccessMixin, DetailView):
    """The dashboard: one expedition's party and its log."""

    template_name = DASHBOARD_TEMPLATE
    context_object_name = "expedition"

    def dispatch(self, request, *args, **kwargs):
        # The edit panel frames a member's sheet (#427), so this page, and
        # only this one, may frame this site's own pages.
        return may_frame_own_pages(super().dispatch)(request, *args, **kwargs)

    def get_queryset(self):
        return Expedition.objects.filter(is_deleted=False).select_related("party")

    def get_object(self, queryset=None):
        if not _ids_held(self.kwargs):
            raise Http404(words().refusals.not_found)
        return super().get_object(queryset)

    def get_breadcrumb(self, context):
        return trail(_list_step(), step(context["expedition"].name))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(dashboard_context(self.request, self.object))
        if self.object.is_under_way:
            # What the "by name" box suggests as a name is typed: the
            # catalog's own beasts, never a generated variant. The page's
            # alone: no answer to a change sends the catalog again.
            # Each with its slug, which the add takes too, so the page's
            # check of the box takes what the server does.
            context["beast_names"] = list(
                catalog_queryset().order_by("name").values_list("name", "slug")
            )
            # And what the "add a person" box suggests: what the site builds
            # a person as, then every calling it knows one by.
            context["person_callings"] = [*ARCHETYPES, *sorted(PERSON_ARCHETYPES)]
        return context


def _ids_held(kwargs: dict[str, Any]) -> bool:
    """Whether every id an address carries is one a database row could have.

    The path's ``<int:…>`` takes any run of digits, and a number past the
    database's range raises from the driver when it is looked up (the issue
    #767 class). No row has such an id, so the address names nothing.
    """
    try:
        for value in kwargs.values():
            database_integer(value)
    except ValueError:
        return False
    return True


def _not_found() -> JsonResponse:
    """The one answer for a missing expedition and for a non-member."""
    return _json_error(words().refusals.not_found, status=404)


def game_master_endpoint(
    view: Callable[..., HttpResponseBase],
) -> Callable[..., HttpResponseBase]:
    """A POST endpoint for a Game Master or an admin, answered in JSON.

    Anyone signed out is sent to sign in; a player is answered 403. Inside,
    the view calls a service and this turns the service's refusals into
    answers the page's script can read: a rule's refusal 400 in its own
    words, a press from a page the record has left behind 409 with the
    panels it names drawn again (:func:`moved_on_answer`), a missing
    expedition or a character that is not a member 404, and a refused right
    403.
    """

    @login_required
    @require_POST
    @internal_errors_logged(json_only=True)
    @functools.wraps(view)
    def guarded(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        denied = words().refusals.game_master_only
        if not request.user.can_manage_users:
            return _json_error(denied, status=403)
        if not _ids_held(kwargs):
            return _not_found()
        try:
            return view(request, *args, **kwargs)
        except services.MovedOn as stale:
            return moved_on_answer(request, kwargs["pk"], stale)
        except (services.ExpeditionRefusal, CharacterChangeError) as refusal:
            return _json_error(str(refusal))
        except PermissionDenied:
            return _json_error(denied, status=403)
        except (
            Expedition.DoesNotExist,
            Character.DoesNotExist,
            Encounter.DoesNotExist,
            ExpeditionFigure.DoesNotExist,
            Pairing.DoesNotExist,
            services.NotAMember,
        ):
            return _not_found()

    return guarded


def said_answer(
    request: HttpRequest,
    pk: int,
    said: str,
    names: tuple[str, ...],
    *,
    unchanged: bool = False,
) -> JsonResponse:
    """The answer to a change that may have written no log line: what the
    page says of it, and the panels it touched drawn again from the records.

    Args:
        request: The request, for who is looking.
        pk: The expedition's primary key.
        said: What the page's live status says; ``""`` to say nothing.
        names: The panels to draw, each a key of :data:`PANEL_TEMPLATES`.
        unchanged: Whether the press changed nothing, so the page writes
            ``said`` beside the control pressed too: with no log line and no
            figure moved, nothing else in view says the press was heard.
    """
    answer: dict[str, Any] = {
        "success": True,
        "said": said,
        **_panels(request, pk, names),
    }
    if unchanged:
        answer["unchanged"] = True
    return JsonResponse(answer)


def set_answer(
    request: HttpRequest,
    pk: int,
    outcome: ExpeditionEvent | services.Unchanged,
    names: tuple[str, ...],
) -> JsonResponse:
    """The answer to a value set by hand: a change's (:func:`panels_answer`),
    or, where the record already held the value, what the page says of it.

    Args:
        request: The request, for who is looking.
        pk: The expedition's primary key.
        outcome: The log line the change wrote, or that there was none.
        names: The panels to draw, each a key of :data:`PANEL_TEMPLATES`.
    """
    if isinstance(outcome, services.Unchanged):
        return said_answer(request, pk, outcome.said, names, unchanged=True)
    return panels_answer(request, pk, outcome, names)


def panels_answer(
    request: HttpRequest,
    pk: int,
    event: ExpeditionEvent,
    names: tuple[str, ...],
) -> JsonResponse:
    """The answer to a change: the panels it touched, drawn again from the
    records. One that draws the combat panel may have left only those outside
    the party owing a roll for initiative, which are then taken first
    (:func:`_with_the_others_initiative`).

    ``said`` is the log line the change wrote, by the heading the log draws
    it with (:func:`expeditions.log_entries.heading_of`), which the page reads
    out in its live status so a screen reader hears what happened.

    Args:
        request: The request, for who is looking.
        pk: The expedition's primary key.
        event: The log line the change wrote.
        names: The panels to draw, each a key of :data:`PANEL_TEMPLATES`.
    """
    said = heading_of(event)
    if PANEL_COMBAT in names:
        said = _with_the_others_initiative(request, pk, said)
    return said_answer(request, pk, said, names)


def _with_the_others_initiative(request: HttpRequest, pk: int, said: str) -> str:
    """Take the rolls for initiative that a change just made has left only
    monsters and people outside the party owing
    (:func:`expeditions.due.take_the_others_initiative`), before the answer
    to it is read.

    Every answer to a change that may have done so comes through here, so no
    change need know of it. The page itself, which is only read, does not, and
    nor does a press refused or one that changed nothing.

    The change is on the record by now, so nothing that goes wrong here may
    answer that it was not made: pressed again, it would be made twice. A
    refusal, a database error or the expedition gone is logged with its
    traceback, none of the rolls is taken, and they wait folded on the page
    to be accepted. An expedition that is truly gone, or a database that goes
    on failing, still fails the answer when the page is then read again.

    Args:
        request: The request, for whose press it was.
        pk: The expedition's primary key.
        said: What the page says of the change; ``""`` for nothing.

    Returns:
        That, and the initiative's own line after it when any was taken.
    """
    try:
        taken = take_the_others_initiative(pk, request.user)
    except (
        services.ExpeditionRefusal,
        DatabaseError,
        Expedition.DoesNotExist,
    ):
        logger.exception(
            "The others' initiative on expedition %s was not taken after a change", pk
        )
        return said
    return said if taken is None else said_together(said, heading_of(taken))


def _drawn_cards(
    request: HttpRequest, context: dict[str, Any], find: CardFinder
) -> dict[str, str]:
    """The cards' markup by their names on the page; empty when the one asked
    for has gone."""
    return {
        name: render_to_string(template, {**context, **its_own}, request=request)
        for name, template, its_own in find(context)
    }


def card_answer(
    request: HttpRequest,
    pk: int,
    said: str,
    card_context: CardFinder,
    *,
    logged: bool = True,
) -> JsonResponse:
    """The answer to a change to one card: that card drawn again, with any
    other that reads the same record (:mod:`expeditions.cards`), the log and
    the combat panel (:data:`CARD_CHANGE_PANELS`).

    The rest of the card's panel is not sent and so is not drawn again: a
    figure being typed on another card, or a name in a search, is left
    exactly as it is.

    Args:
        request: The request, for who is looking.
        pk: The expedition's primary key.
        said: What the page says of the change: the log line it wrote.
        card_context: Finds the cards.
        logged: False when nothing changed and nothing was written to the
            log: no panel but the survival saves, which the card links to, is
            then drawn again.
    """
    if logged:
        said = _with_the_others_initiative(request, pk, said)
    context = _read_again(request, pk)
    cards = _drawn_cards(request, context, card_context)
    drawn_again = _rendered(
        request, context, CARD_CHANGE_PANELS if logged else (PANEL_SAVES,)
    )
    return JsonResponse({"success": True, "said": said, "cards": cards, **drawn_again})


def sheet_changed_answer(
    request: HttpRequest,
    expedition: Expedition,
    card_context: CardFinder,
) -> JsonResponse:
    """The answer to a character's sheet saved in the dashboard's edit panel
    (#427, #576): their cards, the combat panel and the log, drawn again.

    The sheet saves through its own endpoints, which know nothing of the
    expedition, so the dashboard says so here and is answered with what the
    save may have changed: the card (pools, the weapon in hand) and every
    combat row, whose numbers come from the sheet. The log goes with them, since
    whether Undo is stopped, and why, is read from the sheet too: one revived
    there is no longer in its way (:mod:`expeditions.undo`). No line is written,
    unless healing somebody left only those outside the party owing a roll for
    initiative, whose line is then said (:func:`_with_the_others_initiative`).

    Args:
        request: The request, for who is looking.
        expedition: The expedition, which the caller has found the character
            on.
        card_context: Finds their cards.

    Raises:
        NotAMember: They left the dashboard while the answer was drawn.
    """
    said = _with_the_others_initiative(request, expedition.pk, "")
    context = _read_again(request, expedition.pk)
    cards = _drawn_cards(request, context, card_context)
    if not cards:
        raise services.NotAMember
    return JsonResponse(
        {
            "success": True,
            "cards": cards,
            **({"said": said} if said else {}),
            **_rendered(request, context, HAPPENED_PANELS),
        }
    )


def member_card_answer(
    request: HttpRequest, pk: int, event: ExpeditionEvent, character_id: int
) -> JsonResponse:
    """The answer to a change to one member: that member's card, and the log.

    Args:
        request: The request, for who is looking.
        pk: The expedition's primary key.
        event: The log line the change wrote.
        character_id: The member the change was to.
    """
    return card_answer(
        request,
        pk,
        heading_of(event),
        lambda context: member_cards(context, character_id),
    )


def _panels(request: HttpRequest, pk: int, names: tuple[str, ...]) -> dict[str, Any]:
    """The named panels as an answer carries them (:func:`_rendered`), drawn
    from the records as they now stand."""
    return _rendered(request, _read_again(request, pk), names)


def _read_again(request: HttpRequest, pk: int) -> dict[str, Any]:
    """The dashboard's context for an answer, read after its own change is on
    the record, with when (:data:`READ_AT`), taken before anything is read: so
    of two answers the one read later has all that the other's change did, and
    the page never draws the other over it."""
    read = _expedition_read(pk)
    return {**dashboard_context(request, read["expedition"]), **read}


def _expedition_read(pk: int) -> dict[str, Any]:
    """The expedition as an answer's context holds it, and when it was read
    (:func:`_read_again`)."""
    read_at = time.time_ns() // 1000
    expedition = Expedition.objects.select_related("party").get(pk=pk)
    return {"expedition": expedition, READ_AT: read_at}


def _name_as_read(context: dict[str, Any]) -> dict[str, Any]:
    """The expedition's name, which the page shows in its heading, its name box
    and its title and no panel draws, and when it was read: every answer
    carries both, so the page keeps the name that was read last."""
    return {services.FIELD_NAME: context["expedition"].name, READ_AT: context[READ_AT]}


def _rendered(
    request: HttpRequest, context: dict[str, Any], names: tuple[str, ...]
) -> dict[str, Any]:
    """The part of an answer that draws the page again, from a context already
    read: the named panels' markup by name (``panels``), and, with the survival
    saves among them, every line that leads to them, by its place
    (``saves_waiting``), and who owes one that the page was not showing, in
    words for its live status (``saves_due``); and the expedition's name, and
    when it was all read (:func:`_name_as_read`).

    Every panel an answer carries is drawn here and nowhere else, so this is
    where the top bar and the survival saves are added to the panels they are
    read with (:func:`drawn`): no caller can draw one of those and leave
    either stale.

    Args:
        request: The request, for who is looking.
        context: The dashboard's context (:func:`_read_again`).
        names: The panels to draw, each a key of :data:`PANEL_TEMPLATES`.
    """
    again = drawn(*names)
    answer: dict[str, Any] = {
        **_name_as_read(context),
        "panels": {
            name: render_to_string(PANEL_TEMPLATES[name], context, request=request)
            for name in again
        },
    }
    if PANEL_SAVES in again:
        answer["saves_waiting"] = {
            place: render_to_string(
                WAITING_TEMPLATE, waiting_at(context, place), request=request
            )
            for place in (*WAITING_PLACES, *_cards_of(context))
        }
        answer["saves_due"] = _saves_due_since(request, context)
    return answer


def _cards_of(context: dict[str, Any]) -> list[str]:
    """Every fighter who has a card on the page, as the page names them."""
    expedition: Expedition = context["expedition"]
    figures = expedition.figures.filter(encounter__cleared_at__isnull=True)
    return [
        *(member_ref(row.character.pk) for row in context["members"]),
        *(figure_ref(figure_id) for figure_id in figures.values_list("pk", flat=True)),
    ]


def _saves_due_since(request: HttpRequest, context: dict[str, Any]) -> str:
    """Who owes a survival save that the page a press came from was not
    showing, in words, whatever made it due: the press, another tab, the sheet
    or the Games Master chat. ``""`` for nobody.

    The page sends back which it was showing with every press
    (:data:`SAVES_SHOWN`, written by the server into the saves' own element);
    one that says nothing was showing none.
    """
    saves = context["bench_drawn"]().saves
    if saves is None:
        return ""
    data, _error = _parse_json_body(request)
    shown = data.get(SAVES_SHOWN) if isinstance(data, dict) else None
    new = saves.not_among(shown if isinstance(shown, str) else "")
    return "" if new is None else words().roll.saves_newly_due.format(names=new.names)


def _character_id(raw: object) -> int:
    """A character's id off a request body.

    Raises:
        ExpeditionRefusal: It is not a number a character's id could be.
    """
    try:
        return database_integer(raw)
    except ValueError:
        raise services.ExpeditionRefusal(
            common_refusal_words().requests.numeric_character_id
        ) from None


@game_master_endpoint
def party_add(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Add a character to the expedition's party."""
    data, error = _parse_json_body(request)
    if error:
        return error
    event = services.add_member(
        pk, request.user, _character_id(data.get("character_id"))
    )
    return panels_answer(request, pk, event, PARTY_CHANGE_PANELS)


@game_master_endpoint
def party_create_character(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Make a character at random and put it in the expedition's party, in
    one press (:func:`expeditions.new_character.create_character`)."""
    event = create_character(pk, request.user)
    return panels_answer(request, pk, event, PARTY_CHANGE_PANELS)


@game_master_endpoint
def party_remove(request: HttpRequest, pk: int, character_id: int) -> HttpResponseBase:
    """Take a character off the expedition's party."""
    event = services.remove_member(pk, request.user, character_id)
    return panels_answer(request, pk, event, PARTY_CHANGE_PANELS)


@game_master_endpoint
def member_pools(request: HttpRequest, pk: int, character_id: int) -> HttpResponseBase:
    """Set a member's current Fatigue and/or Body."""
    data, error = _parse_json_body(request)
    if error:
        return error
    # Read as the sheet's own control reads them (pool_value), so the two
    # refuse the same things in the same words.
    event = services.set_member_pools(
        pk,
        request.user,
        character_id,
        fatigue=pool_value(data, "fatigue"),
        body=pool_value(data, "body"),
    )
    return member_card_answer(request, pk, event, character_id)


def moved_on_answer(
    request: HttpRequest, pk: int, stale: services.MovedOn
) -> JsonResponse:
    """The answer to a press from a page the record has left behind: the
    refusal, and the panels it names drawn again from the record, so that
    the next press is made on what is so. The page's script draws them and
    says the refusal on the panel the press came from (``expedition.js``).

    One answer for every such press (:func:`game_master_endpoint`): the
    turn, Undo, the action's dice, the workbench's choices, a survival save,
    and the days panel's count and terrain.
    """
    return JsonResponse(
        {
            "success": False,
            "error": str(stale),
            **_panels(request, pk, stale.panels),
        },
        status=HTTPStatus.CONFLICT,
    )


def in_its_turn(
    request: HttpRequest, pk: int, data: Mapping[str, Any]
) -> AbstractContextManager[Expedition]:
    """What a press is made within when the turn is all its page says of what it
    showed (:data:`TURN`, :func:`expeditions.combat.in_the_turn_shown`)."""
    return in_the_turn_shown(pk, request.user, whole_number(data.get(TURN)))


@game_master_endpoint
def member_mark_dead(
    request: HttpRequest, pk: int, character_id: int
) -> HttpResponseBase:
    """Record a member's death."""
    data, error = _parse_json_body(request)
    if error:
        return error
    cause = data.get("cause")
    with in_its_turn(request, pk, data):
        event = services.mark_member_dead(
            pk, request.user, character_id, cause if isinstance(cause, str) else ""
        )
    return member_card_answer(request, pk, event, character_id)


@game_master_endpoint
def member_revive(request: HttpRequest, pk: int, character_id: int) -> HttpResponseBase:
    """Bring a dead member back to life."""
    data, error = _parse_json_body(request)
    if error:
        return error
    with in_its_turn(request, pk, data):
        event = services.revive_member(pk, request.user, character_id)
    return member_card_answer(request, pk, event, character_id)


#: A whole number as a form sends one: a sign and digits, of any length.
_WHOLE = re.compile(r"[+-]?[0-9]+")

#: The longest run of digits read as the number it writes. A longer one is
#: read as a number past every count, total and range the dashboard holds:
#: ``int`` itself refuses a run of thousands of digits, and that refusal
#: would not be in anyone's words.
WHOLE_NUMBER_DIGITS = 18


def whole_number(given: object) -> object:
    """A whole number off a request's body, however large or small.

    Returns:
        The integer, for an ``int`` (no ``bool``) or text that writes one;
        anything else as it came, for the service to refuse in its words.
        Not held to any range here: the service's refusal says the range.
        Text of more than :data:`WHOLE_NUMBER_DIGITS` digits is read as a
        one followed by that many noughts, with its sign: past every range
        and equal to nothing a page was shown, so the service still refuses
        it, with the field's own reason.
    """
    if not isinstance(given, str):
        return given
    written = given.strip()
    if not _WHOLE.fullmatch(written):
        return given
    digits = written.lstrip("+-")
    if len(digits) > WHOLE_NUMBER_DIGITS:
        past_every_range = 10**WHOLE_NUMBER_DIGITS
        return -past_every_range if written.startswith("-") else past_every_range
    return int(written)


@game_master_endpoint
def days(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Change the day count: one day more (``step``), or the count itself
    (``days``), each from the count the page showed (``seen_days``); or set
    the terrain the party is in (``terrain``). Each is asked from the
    terrain the page showed (``seen_terrain``). Each day added is checked
    for an encounter in that terrain (:mod:`expeditions.days`).

    A change asked from a count or a terrain the record no longer holds
    (another tab, or a press sent again after its answer was lost) changes
    nothing: it is refused with the days panel drawn again from the record,
    as every press from a page gone stale is (:func:`moved_on_answer`).
    """
    data, error = _parse_json_body(request)
    if error:
        return error
    # What the page showed, as it came: the service holds each to the
    # record, and refuses a page that said nothing of it.
    seen_terrain = data.get(DAYS_SEEN_TERRAIN)
    if DAYS_TERRAIN in data:
        terrain = str(data[DAYS_TERRAIN])
        event = day_count.set_terrain(
            pk, request.user, terrain, seen_terrain=seen_terrain
        )
        if event is None:
            return JsonResponse(
                {
                    "success": True,
                    "said": words().days_panel.terrain_already.format(terrain=terrain),
                    **_panels(request, pk, DAYS_PANELS),
                }
            )
        return panels_answer(request, pk, event, TERRAIN_CHANGE_PANELS)
    seen = whole_number(data.get(DAYS_SEEN))
    if DAYS_STEP in data:
        if str(data[DAYS_STEP]) != DAY_STEP_SENT:
            raise services.ExpeditionRefusal(words().day_encounters.step_unknown)
        event = day_count.step_days(
            pk,
            request.user,
            day_count.DAY_STEP,
            seen_days=seen,
            seen_terrain=seen_terrain,
        )
    else:
        try:
            count = database_integer(data.get(DAYS_COUNT))
        except ValueError:
            raise services.days_out_of_range() from None
        event = day_count.set_days(
            pk, request.user, count, seen_days=seen, seen_terrain=seen_terrain
        )
        if event is None:
            # The count asked for is the count: said plainly, with the
            # panel drawn again so its box shows the record's figure,
            # and no log line, since nothing changed.
            return JsonResponse(
                {
                    "success": True,
                    "said": words().days_panel.already.format(days=count),
                    **_panels(request, pk, DAYS_PANELS),
                }
            )
    return panels_answer(
        request,
        pk,
        event,
        DAYS_STOOD_PANELS if day_count.stood_any(event) else DAYS_CHANGE_PANELS,
    )


@game_master_endpoint
def update_field(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Save the name or the notes, in the shape ``autosave.js`` reads.

    Takes ``{"field": "name"|"notes", "value": "...", "was": "..."}``, where
    ``was`` is what the box held when the page drew it or last saved it, and
    answers ``success`` with the stored ``value``, or a 400 with the
    ``error`` shown beside the box. A rename also carries the log line it
    wrote (``said``) and the log drawn again; no other panel, so nothing a
    Game Master is in the middle of is drawn over by a save he has left.

    Every answer to a save taken carries the expedition's name and when it was
    read (:func:`_name_as_read`), one that wrote no line as well, so the page
    can tell a late answer from the newest.
    """
    data, error = _parse_json_body(request)
    if error:
        return error
    field = data.get(FIELD_KEY)
    value = data.get(VALUE_KEY)
    was = data.get(WAS_KEY)
    if not isinstance(value, str) or not isinstance(was, str):
        raise services.ExpeditionRefusal(
            parties_refusal_words().views.text_value_required
        )
    saved = services.update_field(
        pk, request.user, field if isinstance(field, str) else "", value, was=was
    )
    answer: dict[str, Any] = {"success": True, "value": saved.value}
    if saved.event is None:
        answer.update(_name_as_read(_expedition_read(pk)))
    else:
        answer["said"] = heading_of(saved.event)
        answer.update(_panels(request, pk, (PANEL_LOG,)))
    return JsonResponse(answer)


def game_master_page(
    view: Callable[..., HttpResponseBase],
) -> Callable[..., HttpResponseBase]:
    """A function view for a Game Master or an admin, as the pages are gated.

    Anyone signed out is sent to sign in; a player gets the site's 403.
    """

    @login_required
    @functools.wraps(view)
    def guarded(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        services.require_game_master(request.user)
        if not _ids_held(kwargs):
            raise Http404(words().refusals.not_found)
        return view(request, *args, **kwargs)

    return guarded


@require_GET
@game_master_page
def addable_picker_page(request: HttpRequest, pk: int) -> HttpResponse:
    """One page of the Add a character picker, for ``picker.js``."""
    expedition = get_object_or_404(
        Expedition.objects.select_related("party"), pk=pk, is_deleted=False
    )
    party = services.roster_party(expedition)
    if party is None:
        raise Http404(words().refusals.not_found)
    query, page_number = asked_for(request)
    picker = addable_picker(
        request.user, expedition, party, query=query, page_number=page_number
    )
    return picker_body_response(
        request,
        picker,
        {
            "expedition": expedition,
            "party": party,
            "party_words": words().party_panel,
            "user": request.user,
        },
    )


@game_master_endpoint
def member_sheet_changed(
    request: HttpRequest, pk: int, character_id: int
) -> HttpResponseBase:
    """A member's sheet was saved in the dashboard's edit panel (#427): their
    card, the combat panel and the log, drawn again
    (:func:`sheet_changed_answer`).

    A member whose character was deleted from the panel is still on the
    roster, and their card is drawn as the dashboard draws it after a delete.
    """
    expedition = get_object_or_404(
        Expedition.objects.select_related("party"), pk=pk, is_deleted=False
    )
    # Asked first, so nothing is changed for a character not on the roster.
    services.require_on_roster(expedition, character_id)
    return sheet_changed_answer(
        request,
        expedition,
        lambda context: member_cards(context, character_id),
    )


def _lifecycle(
    change: Callable[[int, Any], object], *, lands_on_dashboard: bool
) -> Callable[..., HttpResponseBase]:
    """A form post that ends, deletes or restores an expedition.

    Args:
        change: The service that makes the change.
        lands_on_dashboard: Whether the post lands on the expedition's
            dashboard afterwards, or on the list.

    Returns:
        The view.
    """

    @require_POST
    @game_master_page
    def post(request: HttpRequest, pk: int) -> HttpResponseBase:
        try:
            change(pk, request.user)
        except Expedition.DoesNotExist:
            raise Http404(words().refusals.not_found) from None
        except services.ExpeditionRefusal:
            # Ended already, or reopened already: the dashboard shows which.
            return redirect("expeditions:dashboard", pk=pk)
        if lands_on_dashboard:
            return redirect("expeditions:dashboard", pk=pk)
        return redirect("expeditions:list")

    return post


expedition_end = _lifecycle(services.end_expedition, lands_on_dashboard=True)
expedition_reopen = _lifecycle(services.reopen_expedition, lands_on_dashboard=True)
expedition_delete = _lifecycle(services.delete_expedition, lands_on_dashboard=False)
expedition_restore = _lifecycle(services.restore_expedition, lands_on_dashboard=True)


@require_POST
@game_master_page
def party_choose(request: HttpRequest, pk: int) -> HttpResponseBase:
    """Give an expedition whose party is gone another one (a form post).

    A party that is not on the list changes nothing, and the dashboard still
    shows the notice asking for one.
    """
    party = chosen_party(str(request.POST.get(PARTY_FIELD, "")).strip())
    try:
        if party is None:
            # Nothing on the list was named; the expedition must still exist.
            get_object_or_404(Expedition, pk=pk, is_deleted=False)
        else:
            services.choose_party(pk, request.user, party.pk)
    except Expedition.DoesNotExist:
        raise Http404(words().refusals.not_found) from None
    except services.ExpeditionRefusal:
        pass
    return redirect("expeditions:dashboard", pk=pk)
