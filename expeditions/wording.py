"""The words the adventure dashboard shows and refuses in (issue #427).

Content, not code (the house rule of 2026-10-17, issue #77): every sentence,
heading and button of the expedition pages lives in
``config/expeditions.toml``, one table per page or panel, which Spencer edits
with no Python. settings.py reads it once at startup into
``settings.EXPEDITIONS_WORDING`` through :func:`load_expeditions_wording`;
:func:`common.wording.load_wording` checks it there, so a missing key or a
stray ``{name}`` stops the server rather than reaching the Game Master.

settings.py imports this module while it is still loading, so nothing here
reads the settings at import time (``django.conf.settings`` is lazy).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from common.role_names import ROLE_PLACEHOLDERS
from common.wording import load_wording, sentence


@dataclass(frozen=True)
class RefusalWords:
    """Why a request to an expedition is refused."""

    game_master_only: str = sentence(*ROLE_PLACEHOLDERS)
    ended: str = sentence()
    no_party: str = sentence()
    has_party: str = sentence()
    unknown_party: str = sentence()
    already_member: str = sentence("name")
    not_found: str = sentence()
    cause_required: str = sentence()
    days_out_of_range: str = sentence("maximum")
    days_step_unknown: str = sentence()
    not_ended: str = sentence()
    name_required: str = sentence()
    name_too_long: str = sentence("maximum")
    name_one_line: str = sentence()
    notes_too_long: str = sentence("maximum")
    changed_elsewhere: str = sentence()


@dataclass(frozen=True)
class ListPageWords:
    """The list of expeditions."""

    title: str = sentence()
    new_button: str = sentence()
    none: str = sentence()
    name_column: str = sentence()
    party_column: str = sentence()
    started_column: str = sentence()
    state_column: str = sentence()
    under_way: str = sentence()
    ended: str = sentence()
    no_party: str = sentence()
    pages_label: str = sentence()
    deleted_heading: str = sentence()
    restore_button: str = sentence()
    restore_confirm: str = sentence("name")
    deleted_pages_label: str = sentence()


@dataclass(frozen=True)
class CreatePageWords:
    """The form that starts an expedition."""

    title: str = sentence()
    name_label: str = sentence()
    required_mark: str = sentence()
    name_note: str = sentence()
    party_label: str = sentence()
    new_party_option: str = sentence()
    submit: str = sentence()
    cancel: str = sentence()


@dataclass(frozen=True)
class DashboardWords:
    """The dashboard's own frame: its headings, notices and lifecycle."""

    party_line: str = sentence("party")
    party_heading: str = sentence()
    log_heading: str = sentence()
    ended_notice: str = sentence()
    no_party_notice: str = sentence()
    no_party_ended_notice: str = sentence()
    choose_party_label: str = sentence()
    choose_party_button: str = sentence()
    party_disbanded_notice: str = sentence("party")
    restore_party_button: str = sentence()
    manage_heading: str = sentence()
    end_button: str = sentence()
    end_confirm: str = sentence()
    delete_button: str = sentence()
    delete_confirm: str = sentence()
    reopen_button: str = sentence()
    reopen_confirm: str = sentence()
    saves_note: str = sentence()
    sheet_heading: str = sentence()
    sheet_close: str = sentence()
    request_failed: str = sentence()
    dismiss_refusal: str = sentence()


@dataclass(frozen=True)
class PartyPanelWords:
    """The party panel: each member's row and the controls under the list."""

    no_members: str = sentence()
    owner: str = sentence("player")
    deleted: str = sentence()
    incomplete: str = sentence("missing")
    dead: str = sentence()
    dead_of: str = sentence("cause")
    fatigue: str = sentence()
    body: str = sentence()
    pool_reading: str = sentence("pool", "current", "maximum")
    in_hand: str = sentence("weapon")
    bare_hands: str = sentence()
    open_sheet: str = sentence("name")
    set_pools_summary: str = sentence()
    set_pools_button: str = sentence()
    survival_save_button: str = sentence()
    mark_dead_summary: str = sentence()
    cause_label: str = sentence()
    mark_dead_button: str = sentence()
    revive_button: str = sentence()
    revive_confirm: str = sentence("name")
    remove_button: str = sentence()
    remove_confirm: str = sentence("name", "party")
    add_heading: str = sentence()
    nothing_to_add: str = sentence()
    add_button: str = sentence()
    create_character: str = sentence()


@dataclass(frozen=True)
class DaysPanelWords:
    """The days panel: the count and the controls that change it."""

    heading: str = sentence()
    fewer_button: str = sentence()
    more_button: str = sentence()
    set_label: str = sentence()
    set_button: str = sentence()
    already: str = sentence("days")


@dataclass(frozen=True)
class NotesPanelWords:
    """The notes panel: the Game Master's own free text."""

    heading: str = sentence()
    none: str = sentence()


@dataclass(frozen=True)
class LogWords:
    """The log: one sentence for each kind of event, by the kind's name."""

    none: str = sentence()
    shown: str = sentence("shown", "total")
    by: str = sentence("who")
    started: str = sentence()
    ended: str = sentence()
    party_chosen: str = sentence("party")
    member_added: str = sentence("name")
    member_removed: str = sentence("name")
    pools: str = sentence("name", "note")
    survival_save: str = sentence("name", "note")
    death: str = sentence("name", "note")
    revive: str = sentence("name", "note")
    days: str = sentence("before", "after")
    renamed: str = sentence("before", "after")
    reopened: str = sentence()


@dataclass(frozen=True)
class ReturnLinkWords:
    """The way back to a dashboard from a page it sent the Game Master to
    (``expeditions.return_links``)."""

    back: str = sentence()
    note: str = sentence()
    add: str = sentence("name")


@dataclass(frozen=True)
class ExpeditionsWording:
    """The whole file: one table per page or panel."""

    refusals: RefusalWords
    list_page: ListPageWords
    create_page: CreatePageWords
    dashboard: DashboardWords
    party_panel: PartyPanelWords
    days_panel: DaysPanelWords
    notes_panel: NotesPanelWords
    log: LogWords
    return_link: ReturnLinkWords


def load_expeditions_wording(path: Path) -> ExpeditionsWording:
    """The expedition pages' words, read from ``path``.

    Args:
        path: The TOML file, normally ``config/expeditions.toml`` or whatever
            ``EXPEDITIONS_WORDING_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: as :func:`common.wording.load_wording` does.
    """
    return load_wording(path, ExpeditionsWording, "EXPEDITIONS_WORDING_FILE")


def words() -> ExpeditionsWording:
    """The loaded words (``settings.EXPEDITIONS_WORDING``)."""
    return settings.EXPEDITIONS_WORDING


#: How many characters the Add a character search shows at once when
#: ``EXPEDITION_ADD_SEARCH_RESULTS`` names no other number.
DEFAULT_ADD_SEARCH_RESULTS = 8


def positive_search_size(raw: str | None) -> int:
    """``EXPEDITION_ADD_SEARCH_RESULTS`` as the search's page size.

    Checked as the settings load, so a size no search could use stops the
    server there, not at the first search.

    Args:
        raw: The variable as set; ``None`` or empty means the default.

    Returns:
        The size, a whole number above 0.

    Raises:
        ImproperlyConfigured: Anything else.
    """
    if raw is None or not raw.strip():
        return DEFAULT_ADD_SEARCH_RESULTS
    try:
        size = int(raw)
    except ValueError:
        size = 0
    if size < 1:
        raise ImproperlyConfigured(
            f"EXPEDITION_ADD_SEARCH_RESULTS must be a whole number above 0, not {raw!r}"
        )
    return size
