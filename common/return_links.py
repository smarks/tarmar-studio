"""The way back from a page somebody was sent to and means to return from.

A page that sends its reader off to make or edit a character (the battle
setup's round trip, issue #270; a battle's lobby; the adventure dashboard,
tarmar-studio #427) carries its own address along as ``?next=``, and the page
they land on offers the way back. That page does not know who sent them, and
used to say "Back to the battle setup" to everybody. The page that sent them
knows, so each registers what its own way back is called, by the name of its
URL (:func:`register_return_link`), and the page they land on asks
:func:`return_link`. An address nobody registered gets the plain way back, in
``config/common-refusals.toml``'s words.

A way back may carry an action as well: something to do with what was just
made, on the way (the dashboard adds a new character to its party). It is
drawn as a form that posts, never done by following the link, so no GET
changes anything.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from django.http import HttpRequest
from django.urls import Resolver404, ResolverMatch, resolve

from .helpers import safe_next_url
from .refusal_words import refusal_words


@dataclass(frozen=True)
class ReturnLink:
    """The way back to the page a reader came from, as a page draws it.

    Attributes:
        url: The page they came from.
        label: What the link says.
        note: What it adds beside the link.
    """

    url: str
    label: str
    note: str


#: What a registered page is asked: the address to go back to, how the URL
#: resolver read it, who is asking, and the record the reader was sent to make
#: or edit (``None`` before there is one). It answers the way back, or
#: ``None`` for the plain one.
Provider = Callable[[str, ResolverMatch, Any, Any], ReturnLink | None]

_PROVIDERS: dict[str, Provider] = {}


def register_return_link(view_name: str, provider: Provider) -> None:
    """Say what the way back to one page is called.

    Called once, as the page's app is made ready.

    Args:
        view_name: The page's URL name, with its namespace: ``"battle:setup"``.
        provider: Answers the way back to an address of that page.
    """
    _PROVIDERS[view_name] = provider


def registered_return_links() -> frozenset[str]:
    """The URL names of the pages that have named their own way back."""
    return frozenset(_PROVIDERS)


def plain_return_link(url: str) -> ReturnLink:
    """The way back to a page that registered no words of its own."""
    words = refusal_words().return_link
    return ReturnLink(url=url, label=words.back, note=words.note)


def registered_return_link(
    url: str, user: Any, subject: Any = None
) -> ReturnLink | None:
    """The way back to one of this site's addresses, in its page's own words.

    Args:
        url: An address on this site.
        user: Who is asking.
        subject: The record the reader was sent to make or edit, if any.

    Returns:
        The way back, or ``None`` when the address is no page's, when its
        page registered no words, or when the page answers with none.
    """
    try:
        match = resolve(urlsplit(url).path)
    except Resolver404:
        return None
    provider = _PROVIDERS.get(match.view_name)
    return None if provider is None else provider(url, match, user, subject)


def return_link(request: HttpRequest, subject: Any = None) -> ReturnLink | None:
    """The way back the request carries, in the words of the page it names.

    Args:
        request: The request, whose ``next`` is the page to go back to. Only
            a same-site address counts (:func:`common.helpers.safe_next_url`).
        subject: The record the reader was sent to make or edit, when the
            page has one.

    Returns:
        The way back, or ``None`` when the request carries none.
    """
    url = safe_next_url(request)
    if not url:
        return None
    return registered_return_link(url, request.user, subject) or plain_return_link(url)
