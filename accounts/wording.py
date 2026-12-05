"""The words the account pages and Django's admin show around an account.

Content, not code (the house rule of 2026-10-17, issue #77): the headings of
the sections this site adds to the admin's account pages live in
``config/accounts-admin.toml``, and the words the sign-up, sign-in and profile
pages show a visitor (#203, #204) in ``config/accounts-pages.toml``; Spencer
edits both with no Python. settings.py reads each once at startup, into
``settings.ACCOUNTS_ADMIN_WORDING`` through :func:`load_admin_wording` and
``settings.ACCOUNTS_PAGES_WORDING`` through :func:`load_pages_wording`;
:func:`common.wording.load_wording` checks them there, so a missing key stops
the server rather than reaching a page.

settings.py imports this module while it is still loading, so nothing here
reads the settings at import time (``django.conf.settings`` is lazy).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from django.conf import settings

from common.wording import load_wording, sentence


@dataclass(frozen=True)
class UserAdminWords:
    """The headings of this site's sections, on the add and change pages."""

    profile: str = sentence()
    roles: str = sentence()
    email_confirmation: str = sentence()


@dataclass(frozen=True)
class AccountsAdminWording:
    """The whole file: one table per admin page set."""

    user_admin: UserAdminWords


def load_admin_wording(path: Path) -> AccountsAdminWording:
    """The account admin's words, read from ``path``.

    Args:
        path: The TOML file, normally ``config/accounts-admin.toml`` or
            whatever ``ACCOUNTS_ADMIN_WORDING_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: as :func:`common.wording.load_wording` does.
    """
    return load_wording(path, AccountsAdminWording, "ACCOUNTS_ADMIN_WORDING_FILE")


def admin_words() -> AccountsAdminWording:
    """The loaded words (``settings.ACCOUNTS_ADMIN_WORDING``)."""
    return settings.ACCOUNTS_ADMIN_WORDING


@dataclass(frozen=True)
class RegisterWords:
    """What the optional sign-up fields are for and who sees them (#203).

    ``optional_intro`` and ``who_sees`` stand above the fields; each other
    field is named for the form field it explains, so a page reads the line
    for a field by that field's name.
    """

    optional_intro: str = sentence()
    who_sees: str = sentence()
    real_name: str = sentence()
    email: str = sentence()
    phone: str = sentence()
    discord: str = sentence()
    preferred_contact: str = sentence()


@dataclass(frozen=True)
class LoginWords:
    """The login page's line for a visitor a members-only page sent (#204)."""

    members_only: str = sentence()


@dataclass(frozen=True)
class ProfileWords:
    """What the profile says when it refuses a save (#238) or offers none."""

    #: A preferred contact naming a method the account has not filled in.
    preference_not_filled_in: str = sentence()
    #: Above the fields of an account that outranks the viewer, shown
    #: read-only because every save from it would be refused.
    outranked: str = sentence()


@dataclass(frozen=True)
class AccountsPagesWording:
    """The whole file: one table per page."""

    register: RegisterWords
    login: LoginWords
    profile: ProfileWords


def load_pages_wording(path: Path) -> AccountsPagesWording:
    """The account pages' words, read from ``path``.

    Args:
        path: The TOML file, normally ``config/accounts-pages.toml`` or
            whatever ``ACCOUNTS_PAGES_WORDING_FILE`` names.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: as :func:`common.wording.load_wording` does.
    """
    return load_wording(path, AccountsPagesWording, "ACCOUNTS_PAGES_WORDING_FILE")


def pages_words() -> AccountsPagesWording:
    """The loaded words (``settings.ACCOUNTS_PAGES_WORDING``)."""
    return settings.ACCOUNTS_PAGES_WORDING
