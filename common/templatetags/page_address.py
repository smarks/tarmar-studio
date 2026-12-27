"""Template tag: the address of the page being read.

A page that answers a refused form is drawn under the endpoint's address,
which takes only a POST, so nothing on it may send anybody back to the
request's own path (tarmar-studio #573). A view whose page can be such an
answer puts the page's address in its context as :data:`PAGE_ADDRESS`; every
other page's is the request's.
"""

from __future__ import annotations

from django import template

register = template.Library()

#: The context variable a view names its page's own address by.
PAGE_ADDRESS = "page_address"


def page_address_in(context: template.Context) -> str:
    """The address of the page a context draws, or ``""`` without a request."""
    named = context.get(PAGE_ADDRESS)
    if named:
        return str(named)
    request = context.get("request")
    return "" if request is None else request.get_full_path()


@register.simple_tag(takes_context=True)
def page_address(context: template.Context) -> str:
    """The address a link or form on this page comes back to."""
    return page_address_in(context)
