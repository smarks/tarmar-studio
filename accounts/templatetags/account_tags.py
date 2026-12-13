from django import template
from django.conf import settings

from accounts.models import User
from accounts.views import may_edit_account as may_edit_account_rule
from accounts.wording import pages_words
from common.wording import counted

register = template.Library()


@register.filter
def may_edit_account(viewer: User, account: User) -> bool:
    """Whether ``viewer`` may edit or delete ``account``, for a template.

    Args:
        viewer: The signed-in account.
        account: The account a control would write to.

    Returns:
        :func:`accounts.views.may_edit_account`'s answer.
    """
    return may_edit_account_rule(viewer, account)


@register.filter
def party_members_line(member_count: int) -> str:
    """How many are on a party's roster, as the journal says it (issue #312).

    Args:
        member_count: The number of rows on the roster.

    Returns:
        The configured line for one member, or the one for any other number.
    """
    words = pages_words().journal
    return counted(words.party_members_one, words.party_members, member_count)


@register.simple_tag
def role_names(user) -> list[str]:
    """Return the display names of every role this user holds, in site order."""
    roles = []
    if user.is_role_admin:
        roles.append("Admin")
    if user.is_dm:
        roles.append(settings.ROLE_NAMES.human.informal)
    if user.is_player:
        roles.append("Player")
    return roles


@register.simple_tag
def display_roles(user) -> str:
    """Display user roles as a comma-separated string."""
    return ", ".join(role_names(user)) or "None"


@register.simple_tag
def contact_choices():
    """Return the contact choices from the User model."""
    return User.CONTACT_CHOICES


@register.simple_tag
def contact_choices_with_empty():
    """Return contact choices with an empty option for forms."""
    return [("", "---")] + list(User.CONTACT_CHOICES)
