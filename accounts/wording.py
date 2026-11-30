"""The words Django's admin shows around an account.

Content, not code (the house rule of 2026-10-17, issue #77): the headings of
the sections this site adds to the admin's account pages live in
``config/accounts-admin.toml``, which Spencer edits with no Python.
settings.py reads it once at startup into ``settings.ACCOUNTS_ADMIN_WORDING``
through :func:`load_admin_wording`; :func:`common.wording.load_wording` checks
it there, so a missing key stops the server rather than reaching a page.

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
