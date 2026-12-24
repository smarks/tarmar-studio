"""The character sheet opened inside another page of this site (issue #427).

The adventure dashboard shows a member's sheet in a panel, as a frame, so the
Game Master edits it without leaving the dashboard. The sheet's address then
carries the embed flag, :data:`EMBED_PARAMETER` set to :data:`EMBED_VALUE`.
The flag does two things and no more: the page leaves out the site's header,
menu, breadcrumb and footer, and its answer lets this site's own pages frame
it (common.framing). Who may open the sheet, what it shows and which
endpoints it posts to are the same with or without it, but for the way out:
the link back to the character list is left out, and the delete carries the
flag, so that its answer is a page the panel may frame too.
"""

from django.http import HttpRequest
from django.urls import reverse
from django.utils.http import urlencode

#: The query parameter that asks for the sheet as a frame's page.
EMBED_PARAMETER = "embed"
#: Its value.
EMBED_VALUE = "1"


def is_embedded(request: HttpRequest) -> bool:
    """Whether the request asks for the sheet as a frame's page.

    Args:
        request: The request for the sheet.

    Returns:
        True when the embed flag is present with its value.
    """
    return request.GET.get(EMBED_PARAMETER) == EMBED_VALUE


def with_embed_flag(address: str) -> str:
    """``address`` asking for its answer as a frame's page.

    Args:
        address: An address of this site with no query of its own.

    Returns:
        The address with the embed flag.
    """
    return f"{address}?{urlencode({EMBED_PARAMETER: EMBED_VALUE})}"


def embedded_sheet_address(character_id: int) -> str:
    """The address of a character's sheet as a frame's page.

    Args:
        character_id: The character's primary key.

    Returns:
        The sheet's address with the embed flag.
    """
    return with_embed_flag(reverse("characters:edit", args=[character_id]))
