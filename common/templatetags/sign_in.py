"""Template tag: the sign-in link that brings a visitor back to this page.

Pages a guest may open (the battle list, a setup, a lobby) offer "Sign in" and
must return the visitor to where they were once they have. Each of those links
was written out by hand as ``{% url 'login' %}?next={{ request.get_full_path|
urlencode }}`` (#338 item 17); this tag is that expression, defined once.

The link also says the visitor chose to sign in (:data:`SIGN_IN_CHOSEN_PARAMETER`).
A ``next`` alone does not tell the login page why the visitor is there: a
members-only page sends one too, through Django's ``redirect_to_login``, and
for that visitor the login page says the page needs an account (#204). These
links come from public pages, where that would be untrue.
"""

from __future__ import annotations

from django import template
from django.template.defaultfilters import urlencode
from django.urls import reverse

from common.templatetags.page_address import page_address_in

register = template.Library()

#: The query parameter a chosen "Sign in" link carries, beside ``next``.
SIGN_IN_CHOSEN_PARAMETER = "chosen"
#: Its value; the login page checks only that the parameter is present.
SIGN_IN_CHOSEN_VALUE = "1"


@register.simple_tag(takes_context=True)
def sign_in_url(context: template.Context) -> str:
    """The login URL with ``next`` set to this page, and the chosen-sign-in mark.

    Args:
        context: The template context, which says which page this is
            (:func:`common.templatetags.page_address.page_address_in`).

    Returns:
        ``/…/login/?next=<path>&chosen=1``, the path passed through the same
        ``urlencode`` filter the hand-written links used (``/`` left readable).
        Django escapes the result for the attribute it is written into.
    """
    login_url = reverse("login")
    here = page_address_in(context)
    if not here:
        return login_url
    return (
        f"{login_url}?next={urlencode(here)}"
        f"&{SIGN_IN_CHOSEN_PARAMETER}={SIGN_IN_CHOSEN_VALUE}"
    )
