"""Template tags: the (?) beside the battle setup page's inputs and headings.

Each input's label and its help are configured by the input's name, in
``[setup_labels]`` and ``[setup_help]`` of ``config/battle-rulings.toml``
(tarmar-studio #333), and drawn as every page's one help disclosure
(:func:`common.templatetags.help_disclosure.help_disclosure`)::

    {% load battle_help %}
    {% setup_field_head "seed" "setup-seed" %}
    {% setup_heading "fighters" %}

A help may name a word configured elsewhere (a button, a choice, a rules
profile's name); :func:`setup_help` fills it from that one source.
"""

from __future__ import annotations

from django import template
from django.template.loader import render_to_string
from django.utils.safestring import SafeString, mark_safe

from battle.persistence import CLASSIC_PROFILE, PROFILE_CHOICES, TARMAR_PROFILE
from battle.wording import words
from common.templatetags.help_disclosure import help_disclosure, render_help_heading

register = template.Library()

#: The partial an input's label and help are drawn from.
SETUP_FIELD_HEAD_TEMPLATE = "battle/_setup_field_head.html"
#: The setup's source and roster headings' class (static/css/battle.css).
SETUP_HEADING_CLASS = "setup-source-title"
#: The setup's source and roster headings' level, under the stages' h2.
SETUP_HEADING_LEVEL = 3
#: A setup input's label's class (static/css/battle.css): small capitals
#: above the input. A checkbox's label beside its box passes none.
SETUP_LABEL_CLASS = "setup-field-label"


def setup_help_fills() -> dict[str, str]:
    """What a setup help's placeholders name, each from its one source.

    Returns:
        ``battle.wording.SETUP_HELP_PLACEHOLDERS`` to their words: the rules
        profiles' names (``PROFILE_CHOICES``), the Advance turn button
        (``[control] advance_turn``), the AI (``[control] ai_owner``), the
        free-for-all's name
        (``[turn_panel] free_for_all``) and the setup's own buttons and
        choices (``[battle_setup]``).
    """
    profile_names = dict(PROFILE_CHOICES)
    setup_words = words().battle_setup
    return {
        "tarmar": profile_names[TARMAR_PROFILE],
        "classic": profile_names[CLASSIC_PROFILE],
        "advance": words().control.advance_turn,
        "ai": words().control.ai_owner,
        "free_for_all": words().turn_panel.free_for_all,
        "remove": setup_words.remove_button,
        "edit": setup_words.edit_button,
        "move": setup_words.move_button,
        "add_beast": setup_words.add_beast,
        "add_random_beast": setup_words.add_random_beast,
        "any_category": setup_words.any_category,
        "any_difficulty": setup_words.any_difficulty,
    }


def setup_label(field_name: str) -> str:
    """The setup input ``field_name``'s configured label.

    Raises:
        AttributeError: ``field_name`` names no setup input, so a misspelt
            name in a template fails its render rather than drawing nothing.
    """
    return getattr(words().setup_labels, field_name).format(**setup_help_fills())


@register.simple_tag
def setup_help(field_name: str, label: str = "") -> SafeString:
    """The (?) beside the setup input ``field_name``, and its help.

    Args:
        field_name: A field of :class:`battle.wording.SetupFieldWords`.
        label: What the button is named for, when the page draws the input
            more than once and each must be told apart (a roster entry's team
            menu, named for its entry); the configured label otherwise.

    Returns:
        The disclosure.

    Raises:
        AttributeError: ``field_name`` names no setup input.
    """
    text = getattr(words().setup_help, field_name).format(**setup_help_fills())
    return help_disclosure(field_name, label or setup_label(field_name), text)


@register.simple_tag
def setup_field_head(
    field_name: str,
    input_id: str,
    required: bool = False,
    label_class: str = SETUP_LABEL_CLASS,
) -> SafeString:
    """The setup input ``field_name``'s ``<label for>`` and its (?) beside it.

    Args:
        field_name: A field of :class:`battle.wording.SetupFieldWords`.
        input_id: The input's id, which the label is for.
        required: Whether the input must be filled; marked with an asterisk.
        label_class: The label's class; ``""`` for a checkbox's label, which
            reads as plain text beside its box.

    Returns:
        The label and the help, in ``battle/_setup_field_head.html``.
    """
    rendered = render_to_string(
        SETUP_FIELD_HEAD_TEMPLATE,
        {
            "input_id": input_id,
            "label": setup_label(field_name),
            "help": setup_help(field_name),
            "required": required,
            "label_class": label_class,
        },
    )
    return mark_safe(rendered.strip())


@register.simple_tag
def setup_heading(field_name: str) -> SafeString:
    """A setup source's or the roster's heading with its (?) beside it.

    Args:
        field_name: A field of :class:`battle.wording.SetupFieldWords`.

    Returns:
        The heading, in every page's ``_help_heading.html``.
    """
    return render_help_heading(
        SETUP_HEADING_LEVEL,
        setup_label(field_name),
        setup_help(field_name),
        SETUP_HEADING_CLASS,
    )
