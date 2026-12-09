"""The home page's guide to the site (issue #312).

Spencer, of the page a visitor who is not signed in meets: it "should offer a
guide to the site, explaining all the components here and what you can do and
what you need an account for". This is that guide: a row for each part of the
site, saying what it is and what account it asks for.

A row's name and its line are configuration (``[guide_names]`` and
``[guide_lines]`` in ``config/accounts-pages.toml``), and so are the labels
(``[guide_accounts]``). Which page a row opens and which label it carries are
facts about the site, so they are declared here, in :data:`GUIDE_ENTRIES`, and
a unit test holds each label to what the page it names does.
"""

from dataclasses import dataclass

from django.urls import reverse
from django.utils.safestring import SafeString

from accounts.wording import pages_words
from battle.wording import battle_list_lede
from common.roles import ROLE_PLACEHOLDER_VALUES
from common.wording import fill_with_markup, link_markup
from reference.nav import INTRODUCTION_PAGE, WORLD_PAGE

#: The answers the guide gives about an account. Each is a field of
#: ``accounts.wording.GuideAccountWords``, which holds its label, and the
#: value the page writes as a row's ``data-account``, which its sheet colours.
NO_ACCOUNT = "none"
ACCOUNT_NEEDED = "needed"
ACCOUNT_ADDS_TO_IT = "to_try"
ACCOUNT_ELSEWHERE = "elsewhere"

#: What follows an answer's name to name the note under its label, for the
#: answers that have one.
NOTE_SUFFIX = "_note"

#: The URL name of a reference page opened by name. The names themselves are
#: ``reference.nav``'s, which publishes the pages.
REFERENCE_PAGE_URL_NAME = "reference:view"

#: The rows other code and the specs single out: the one whose line is the
#: battle list's own, the one for playing, and the one after it, which opens
#: the repository's issue forms instead of a page of this site.
BATTLES_KEY = "battles"
PLAY_KEY = "play"
COMMENT_KEY = "comment"

#: What follows a name in the line under the guide to name the field of
#: ``HomeWords`` holding what its link says.
LINK_SUFFIX = "_link"


@dataclass(frozen=True)
class GuideEntry:
    """One part of the site, as the guide lists it.

    Attributes:
        key: Names the row's words: a field of ``GuideNameWords`` and, but
            for Battles, of ``GuideLineWords``.
        account: Which answer about an account the row carries; one of the
            four constants above.
        url_name: The URL name of the page the row opens, or ``""`` for the
            row that leaves the site.
        url_arguments: That URL's arguments.
    """

    key: str
    account: str
    url_name: str = ""
    url_arguments: tuple[str, ...] = ()


#: The guide's rows, in the order the page lists them.
GUIDE_ENTRIES: tuple[GuideEntry, ...] = (
    GuideEntry(
        "introduction", NO_ACCOUNT, REFERENCE_PAGE_URL_NAME, (INTRODUCTION_PAGE,)
    ),
    GuideEntry("world", NO_ACCOUNT, REFERENCE_PAGE_URL_NAME, (WORLD_PAGE,)),
    GuideEntry("reference", NO_ACCOUNT, "reference:index"),
    GuideEntry("characters", ACCOUNT_NEEDED, "characters:list"),
    GuideEntry(BATTLES_KEY, ACCOUNT_ADDS_TO_IT, "battle:list"),
    GuideEntry(PLAY_KEY, ACCOUNT_NEEDED, "gm:chat"),
    GuideEntry(COMMENT_KEY, ACCOUNT_ELSEWHERE),
)


@dataclass(frozen=True)
class MenuMention:
    """A part of the menu the guide has no row for, named in the line under it.

    Attributes:
        name: The ``{name}`` that stands for it in ``home.also_in_menu``; what
            its link says is the field of ``HomeWords`` called that with
            :data:`LINK_SUFFIX` after it.
        url_name: The URL name of the page it opens.
        account: What the shipped line says of the account it asks for, one
            of the constants above, which a unit test holds the page to.
    """

    name: str
    url_name: str
    account: str


#: What the line under the guide names. With :data:`GUIDE_ENTRIES` it covers
#: the whole of the studio menu, which a unit test reads to make sure of.
ALSO_IN_MENU: tuple[MenuMention, ...] = (
    MenuMention("about", "about", NO_ACCOUNT),
    MenuMention("parties", "parties:list", ACCOUNT_NEEDED),
)


@dataclass(frozen=True)
class GuideRow:
    """A row of the guide with its words read, as the page draws it.

    Attributes:
        key: The entry's key, written as the row's ``data-guide``.
        name: What the guide calls the part; the row's link.
        line: What the guide says the part is.
        address: The page the link opens, or ``""`` when ``leaves_the_site``.
        leaves_the_site: The link opens the repository's issue forms, whose
            address the page already has as ``feedback_url``, in a new tab.
        account: The answer about an account, written as ``data-account``.
        account_label: That answer's label.
        account_note: The note under the label, or ``""`` for none.
    """

    key: str
    name: str
    line: str
    address: str
    leaves_the_site: bool
    account: str
    account_label: str
    account_note: str


def reference_page_address(page: str) -> str:
    """The address of one of the reference pages the home page names.

    Args:
        page: The page's path under the reference, such as
            :data:`INTRODUCTION_PAGE`.

    Returns:
        Its address on this site.
    """
    return reverse(REFERENCE_PAGE_URL_NAME, args=[page])


def _line(entry: GuideEntry) -> str:
    """What the guide says ``entry`` is, with any role it names filled in."""
    if entry.key == BATTLES_KEY:
        return battle_list_lede()
    return getattr(pages_words().guide_lines, entry.key).format(
        **ROLE_PLACEHOLDER_VALUES
    )


def guide_rows() -> list[GuideRow]:
    """Every row of the guide, in order, with its words as configured.

    Returns:
        One :class:`GuideRow` for each of :data:`GUIDE_ENTRIES`.
    """
    words = pages_words()
    return [
        GuideRow(
            key=entry.key,
            name=getattr(words.guide_names, entry.key),
            line=_line(entry),
            address=(
                reverse(entry.url_name, args=entry.url_arguments)
                if entry.url_name
                else ""
            ),
            leaves_the_site=not entry.url_name,
            account=entry.account,
            account_label=getattr(words.guide_accounts, entry.account),
            account_note=getattr(
                words.guide_accounts, f"{entry.account}{NOTE_SUFFIX}", ""
            ),
        )
        for entry in GUIDE_ENTRIES
    ]


def also_in_menu_line() -> SafeString:
    """The line under the guide naming what else the studio menu holds.

    ``home.also_in_menu`` with each of :data:`ALSO_IN_MENU` drawn as a link
    to its page. It is true of the studio menu only, so the page leaves it
    out where the arena's menu is drawn.

    Returns:
        The line as HTML, safe to print as it is.
    """
    words = pages_words().home
    return fill_with_markup(
        words.also_in_menu,
        **{
            mention.name: link_markup(
                reverse(mention.url_name),
                getattr(words, f"{mention.name}{LINK_SUFFIX}"),
            )
            for mention in ALSO_IN_MENU
        },
    )
