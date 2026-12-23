"""The words every app refuses or fails a request in (issues #113, #139, #136).

Content, not code (the house rule of 2026-10-17, issue #77): the sentence a
script caller of any JSON endpoint hears when the server fails, rather than a
rule refusing it, and the refusals every app gives alike (a field past its
length, a seed that is not a number) live in ``config/common-refusals.toml``,
which Spencer edits with no Python. Each is one sentence for every app, so it
is kept here rather than in one app's file. settings.py reads it once at startup into
``settings.COMMON_REFUSAL_WORDS`` through :func:`load_refusal_words`;
:func:`common.wording.load_wording` checks it there, so a missing key or a stray
``{name}`` stops the server rather than reaching a player.

settings.py imports this module while it is still loading, so nothing here
reads the settings at import time (``django.conf.settings`` is lazy).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from common.role_names import ROLE_PLACEHOLDERS
from common.wording import load_wording, sentence


@dataclass(frozen=True)
class DecoratorsWords:
    """``common.decorators``'s answers: a JSON endpoint the server failed, or
    one whose allowance is spent."""

    request_failed: str = sentence()
    rate_limited: str = sentence()


@dataclass(frozen=True)
class TextLimitsWords:
    """The one refusal of a free-text field past its limit, on every path of
    every app (``characters.constants.too_long``, issues #928, #136)."""

    too_long: str = sentence("label", "limit", required=("limit",))


@dataclass(frozen=True)
class SeedsWords:
    """``common.seeds``'s refusal of a seed that is not a whole number."""

    not_whole_number: str = sentence("text")


@dataclass(frozen=True)
class RequestsWords:
    """A malformed request more than one app refuses alike (issue #136)."""

    numeric_character_id: str = sentence()
    invalid_json: str = sentence()


@dataclass(frozen=True)
class GateWords:
    """The passphrase gate's words.

    Its lockout (``common.middleware.GateRateLimitMiddleware``), the 429 page
    an address meets once it has spent its guesses (issues #161, #175); and
    what the pictured door says of its own (issue #312): the lines about the
    site on its card, and the line under a hint naming where to write
    (:func:`common.gate.gate_help_line` draws it, on the door and the 429).
    """

    lockout_headline: str = sentence()
    lockout_message: str = sentence()
    #: May name a role (``{game_master}``, ``{dm}``, ``{ai_game_master}``),
    #: filled with its configured name where the door draws it.
    about: str = sentence(*ROLE_PLACEHOLDERS)
    help_address: str = sentence()
    help_line: str = sentence("address", required=("address",))


@dataclass(frozen=True)
class LoginWords:
    """The sign-in lockout (``accounts.login_limit``), at the site's door and
    the admin's alike (issues #160, #173)."""

    lockout_headline: str = sentence()
    lockout_message: str = sentence()


@dataclass(frozen=True)
class HelpWords:
    """The help disclosure every page draws beside a labelled thing
    (``templates/_help_disclosure.html``; tarmar-studio #201, #333)."""

    button: str = sentence("label", required=("label",))


@dataclass(frozen=True)
class ReturnLinkWords:
    """The way back to a page that named no words of its own
    (:mod:`common.return_links`)."""

    back: str = sentence()
    note: str = sentence()


@dataclass(frozen=True)
class CommonRefusalWords:
    """The whole file: one table per module, and the sentences every app shares."""

    decorators: DecoratorsWords
    text_limits: TextLimitsWords
    seeds: SeedsWords
    requests: RequestsWords
    gate: GateWords
    login: LoginWords
    help: HelpWords
    return_link: ReturnLinkWords


def load_refusal_words(path: Path) -> CommonRefusalWords:
    """The words every app answers a failed request in, read from ``path``.

    Args:
        path: The TOML file, normally ``config/common-refusals.toml`` or
            whatever ``COMMON_REFUSAL_WORDS_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: as :func:`common.wording.load_wording` does.
    """
    return load_wording(path, CommonRefusalWords, "COMMON_REFUSAL_WORDS_FILE")


def refusal_words() -> CommonRefusalWords:
    """The loaded words (``settings.COMMON_REFUSAL_WORDS``)."""
    return settings.COMMON_REFUSAL_WORDS
