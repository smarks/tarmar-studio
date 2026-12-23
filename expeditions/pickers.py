"""The adventure dashboard's two searchable pickers (issue #427).

Both are another page's picker with this page's rows: the party page's Add
Members picker, whose rows post to the dashboard here, and the hook
generator's party picker, whose first option here is a new party. Each keeps
the other's search, order and nouns by being built from it, so what a search
finds on one page it finds on the other.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse

from common.pickers import PickerPage, clean_query, picker_page
from parties.models import Party
from parties.pickers import ADDABLE_SOURCE, addable_rows
from ruins.pickers import HOOK_PARTY_SOURCE, chosen_party, hook_party_rows

from .models import Expedition

#: One row per character, with its Add form posting to the dashboard. The
#: party page's own source but for its rows: the same search, order and nouns.
EXPEDITION_ADDABLE_SOURCE = replace(
    ADDABLE_SOURCE, rows_template="expeditions/_addable_rows.html"
)

#: A ``<select name="party">`` after its "a new party" option. The parties it
#: offers, and the one a form names (``chosen_party``), are the hook
#: generator's own: every party that is not disbanded.
EXPEDITION_PARTY_SOURCE = replace(
    HOOK_PARTY_SOURCE, rows_template="expeditions/_party_options.html"
)

#: The party picker's DOM id, and the form field its select fills.
PARTY_PICKER_ID = "expedition-party-picker"
PARTY_FIELD = "party"
#: The picker endpoint's parameter saying its select offers a new party
#: first, as the create form's does and the dashboard's does not.
OFFERS_NEW_PARAMETER = "new"
OFFERS_NEW_VALUE = "1"


def addable_picker(
    user: Any,
    expedition: Expedition,
    party: Party,
    *,
    query: str = "",
    page_number: int | str = 1,
) -> PickerPage:
    """The Add a character search: what matches, a short page at a time.

    A search, not a list (Spencer, 2026-12-22): with nothing typed it shows
    nobody, and a query shows the first
    ``settings.EXPEDITION_ADD_SEARCH_RESULTS`` of what matches, the rest a
    page away. What may match is the party page's own rule
    (:func:`parties.pickers.addable_rows`), so nothing addable is out of
    reach and nothing else is offered.

    Args:
        user: The Game Master looking.
        expedition: The expedition whose dashboard shows the picker.
        party: Its party, not disbanded.
        query: What to match; empty matches nobody.
        page_number: The page asked for.
    """
    addable = addable_rows(user, party)
    return picker_page(
        EXPEDITION_ADDABLE_SOURCE,
        addable if clean_query(query) else addable.none(),
        element_id="expedition-character-picker",
        search_id="expedition-character-filter",
        url=reverse("expeditions:addable_picker", args=[expedition.pk]),
        query=query,
        page_number=page_number,
        page_size=settings.EXPEDITION_ADD_SEARCH_RESULTS,
    )


def has_addable(user: Any, party: Party) -> bool:
    """Whether anybody is left for ``user`` to add to ``party``."""
    return addable_rows(user, party).exists()


def party_picker(
    raw_party: str = "",
    *,
    offers_new: bool,
    query: str = "",
    page_number: int | str = 1,
) -> PickerPage:
    """One page of the parties an expedition may take.

    Args:
        raw_party: The party the form chose, pinned to the options so the
            form shows it chosen whatever page it is on.
        offers_new: Whether the select's first option is a new party; kept
            in the picker's address, so a search offers what the page did.
        query: What to match.
        page_number: The page asked for.
    """
    chosen = chosen_party(raw_party)
    parameters = {}
    if offers_new:
        parameters[OFFERS_NEW_PARAMETER] = OFFERS_NEW_VALUE
    if chosen is not None:
        parameters[PARTY_FIELD] = str(chosen.pk)
    url = reverse("expeditions:party_picker")
    if parameters:
        url = f"{url}?{urlencode(parameters)}"
    return picker_page(
        EXPEDITION_PARTY_SOURCE,
        hook_party_rows(),
        element_id=PARTY_PICKER_ID,
        url=url,
        query=query,
        page_number=page_number,
        pinned=[chosen] if chosen is not None else [],
    )
