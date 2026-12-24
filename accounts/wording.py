"""The words the account pages and Django's admin show around an account.

Content, not code (the house rule of 2026-10-17, issue #77): the headings of
the sections this site adds to the admin's account pages live in
``config/accounts-admin.toml``, and the words the sign-up, sign-in and profile
pages show a visitor (#203, #204), with every word of the home page and of
the journal (#312), in ``config/accounts-pages.toml``; Spencer edits both
with no Python. settings.py reads each once at startup, into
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
    #: Taking the Admin role from the last account that holds it (#651).
    only_admin: str = sentence()


@dataclass(frozen=True)
class EmailChangeWords:
    """Changing an email address (#931, tarmar-studio #246): the page's name
    and its refusals, the page's and an Admin's setting of another account's
    address alike."""

    title: str = sentence()
    field_refusal: str = sentence()
    address_limited: str = sentence()
    send_failed: str = sentence()
    send_failed_ask_operator: str = sentence()
    too_many_headline: str = sentence()
    too_many: str = sentence()


@dataclass(frozen=True)
class PasswordResetWords:
    """Asking for a password-reset link too often, and the reset pages' ways
    on (tarmar-studio #246)."""

    too_many_headline: str = sentence()
    too_many: str = sentence()
    remembered_it: str = sentence("back_to_log_in", required=("back_to_log_in",))
    another_address_or_log_in: str = sentence(
        "try_another_address",
        "back_to_log_in",
        required=("try_another_address", "back_to_log_in"),
    )
    try_another_address: str = sentence()


@dataclass(frozen=True)
class LinksWords:
    """Links more than one account page shows (tarmar-studio #246)."""

    back_to_profile: str = sentence()
    ask_for_new_link: str = sentence()
    log_in: str = sentence()
    log_in_to_ask_for_new_link: str = sentence("log_in", required=("log_in",))
    back_to_log_in: str = sentence("log_in", required=("log_in",))
    already_have_an_account: str = sentence("log_in", required=("log_in",))


@dataclass(frozen=True)
class UsersListWords:
    """The users list's words (tarmar-studio #246)."""

    #: A Delete that did not go through, when the server gave no reason.
    delete_failed: str = sentence()


@dataclass(frozen=True)
class CommandsWords:
    """What the account management commands answer (tarmar-studio #246)."""

    no_such_account: str = sentence("username", required=("username",))


@dataclass(frozen=True)
class InvitationWords:
    """The invitation to play and its two ways in (issue #312).

    One sentence and the labels of the two buttons under it, declared once
    for every page that extends the invitation to a visitor who is not signed
    in: the home page, and every page of the reference, at its foot.
    """

    play: str = sentence()
    log_in: str = sentence()
    create_account: str = sentence()
    #: The name a screen reader gives the box the invitation stands in at
    #: the foot of a reference page.
    box_label: str = sentence()


@dataclass(frozen=True)
class HomeWords:
    """The home page's own words (issue #312).

    Its heading, the three lines saying what the game is, the path for the
    curious, what the second path says to a visitor who is signed in, and
    what stands round the guide to the site. The invitation a signed-out
    visitor reads on the second path is :class:`InvitationWords`.
    """

    heading: str = sentence()
    about_game: str = sentence()
    about_world: str = sentence()
    about_players: str = sentence()
    curious: str = sentence()
    curious_button: str = sentence()
    #: {username} is the signed-in visitor's own.
    signed_in: str = sentence("username")
    journal_button: str = sentence()
    guide_heading: str = sentence()
    guide_lede: str = sentence()
    #: {about} and {parties} are ``about_link`` and ``parties_link``, each
    #: drawn as a link to the page the menu gives that name.
    also_in_menu: str = sentence("about", "parties", required=("about", "parties"))
    about_link: str = sentence()
    parties_link: str = sentence()
    full_guide: str = sentence()


@dataclass(frozen=True)
class JournalWords:
    """Every word of a player's journal (issue #312).

    Its heading, then its four parts in the order the page sets them: the
    characters, the sessions, the parties and the battles. A line that counts
    has one sentence for one and another for any other number; a line that
    stands in for an empty list names the link it ends on, whose words are a
    sentence of their own.
    """

    #: The page's title, its heading and its step in the trail.
    heading: str = sentence()

    characters_heading: str = sentence()
    create_character: str = sentence()
    #: Before the date on a character's card.
    created: str = sentence()
    #: Under the cards, the link to the whole list: {count} characters.
    all_characters_one: str = sentence("count")
    all_characters: str = sentence("count")
    no_characters: str = sentence()
    first_character: str = sentence()

    sessions_heading: str = sentence()
    every_session: str = sentence()
    #: {sit_down} is ``sit_down``, drawn as a link to the sessions' page.
    no_sessions: str = sentence("sit_down", required=("sit_down",))
    sit_down: str = sentence()

    parties_heading: str = sentence()
    #: A party's roster, counted: {count} members.
    party_members_one: str = sentence("count")
    party_members: str = sentence("count")
    every_party: str = sentence()
    #: {every_party} is ``see_every_party``, drawn as a link to the party list.
    no_parties: str = sentence("every_party", required=("every_party",))
    see_every_party: str = sentence()

    battles_heading: str = sentence()
    every_battle: str = sentence()
    #: {find_battle} is ``find_battle``, drawn as a link to the battle list.
    no_battles: str = sentence("find_battle", required=("find_battle",))
    find_battle: str = sentence()


@dataclass(frozen=True)
class GuideNameWords:
    """What the guide to the site calls each part, one field per row.

    The fields are the keys of ``accounts.home_guide.GUIDE_ENTRIES``, which a
    unit test holds them to.
    """

    introduction: str = sentence()
    world: str = sentence()
    reference: str = sentence()
    characters: str = sentence()
    battles: str = sentence()
    play: str = sentence()
    comment: str = sentence()


@dataclass(frozen=True)
class GuideLineWords:
    """What the guide says each part is, one field per row.

    Battles has no line here: the guide says of it what the battle list says
    (``battle.wording.battle_list_lede``).
    """

    introduction: str = sentence()
    world: str = sentence()
    reference: str = sentence()
    characters: str = sentence()
    play: str = sentence()
    comment: str = sentence()


@dataclass(frozen=True)
class GuideAccountWords:
    """What the guide says of the account each part needs.

    One label for each answer the site gives, and a note under two of them.
    Which answer a row carries is a fact about the site, so it is in code
    (``accounts.home_guide.GUIDE_ENTRIES``) and a unit test holds it to what
    the pages do.
    """

    #: The part opens to anyone past the passphrase.
    none: str = sentence()
    #: The part sends a visitor who is not signed in to log in.
    needed: str = sentence()
    #: The part works without an account, and does more with one.
    to_try: str = sentence()
    to_try_note: str = sentence()
    #: The part is on another site, which asks for an account of its own.
    elsewhere: str = sentence()
    elsewhere_note: str = sentence()


@dataclass(frozen=True)
class AccountsPagesWording:
    """The whole file: one table per page, or per part of one."""

    register: RegisterWords
    login: LoginWords
    profile: ProfileWords
    email_change: EmailChangeWords
    password_reset: PasswordResetWords
    links: LinksWords
    users_list: UsersListWords
    commands: CommandsWords
    invitation: InvitationWords
    home: HomeWords
    journal: JournalWords
    guide_names: GuideNameWords
    guide_lines: GuideLineWords
    guide_accounts: GuideAccountWords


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
