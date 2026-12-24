"""Template tag: a configured sentence with its ``{names}`` filled.

The site's wording is configuration (the house rule of 2026-10-17, issue
#77), and a sentence names what it needs in braces (``common.wording``). A
template fills one the way code does::

    {% load wording %}{% filled setup_words.discard_draft name=draft.name %}

A role a sentence names was filled as its file loaded
(:func:`common.wording.load_wording`), so a template passes only the
sentence's other names.

The result is escaped like any other variable the template prints.

A sentence with a link inside it is configured whole, the link's place a
``{name}`` like any other, so the words around the link can be reworded
without a template's help (tarmar-studio #246)::

    {% url 'login' as login_url %}
    {% link login_url account_words.links.log_in as log_in %}
    {% filled_with_links account_words.links.already_have_an_account log_in=log_in %}

Both tags escape what they are given; only the link itself is markup
(:func:`common.wording.link_markup`, :func:`common.wording.fill_with_markup`).
"""

from __future__ import annotations

from django import template
from django.utils.safestring import SafeString

from common.wording import fill_with_markup, link_markup

register = template.Library()


@register.simple_tag
def filled(sentence: str, **fields: object) -> str:
    """``sentence`` with each ``{name}`` from ``fields`` filled.

    Args:
        sentence: A configured sentence.
        **fields: What fills its ``{names}``.

    Returns:
        The sentence, filled.
    """
    return sentence.format(**fields)


@register.simple_tag
def link(address: str, text: str, element_id: str = "") -> SafeString:
    """A link to ``address`` saying ``text``, for a sentence to hold.

    Args:
        address: What the link opens (:func:`common.wording.link_markup`).
        text: What the link says.
        element_id: The link's ``id``, if it needs one.

    Returns:
        The ``<a>`` element.
    """
    return link_markup(address, text, element_id)


@register.simple_tag
def filled_with_links(sentence: str, **links: str) -> SafeString:
    """``sentence`` with each ``{name}`` from ``links`` filled, as HTML.

    Args:
        sentence: A configured sentence.
        **links: What fills its ``{names}``: a link from :func:`link`, or
            plain text, which is escaped.

    Returns:
        The filled sentence.
    """
    return fill_with_markup(sentence, **links)
