from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.forms import ModelForm
from django.http import HttpRequest

from .forms import AdminNewPasswordForm
from .models import (
    EMAIL_VERIFIED_FIELD,
    PENDING_EMAIL_FIELDS,
    PREFERRED_CONTACT_FIELD,
    ROLE_FIELDS,
    User,
)
from .wording import UserAdminWords, admin_words

if TYPE_CHECKING:
    # The stubs' name for what a ModelAdmin's fieldsets hold; Django itself
    # has no such name at runtime.
    from django.contrib.admin.options import _FieldsetSpec as Fieldsets

REAL_NAME_FIELD = "real_name"

#: The add page's own fieldsets take the layout Django gives its first one.
ADD_FIELDSET_CLASSES = BaseUserAdmin.add_fieldsets[0][1]["classes"]


def change_page_fieldsets(words: UserAdminWords) -> Fieldsets:
    """The change page: Django's sections, then this site's.

    Args:
        words: The headings (``settings.ACCOUNTS_ADMIN_WORDING.user_admin``).

    Returns:
        The change page's fieldsets.
    """
    return BaseUserAdmin.fieldsets + (  # type: ignore[reportOperatorIssue]  # django-stubs types UserAdmin.fieldsets as optional and fixed-arity, so concatenating extra fieldset tuples doesn't type-check even though it works at runtime
        (
            words.profile,
            {"fields": (REAL_NAME_FIELD, "phone", "discord", PREFERRED_CONTACT_FIELD)},
        ),
        (words.roles, {"fields": ROLE_FIELDS}),
        # Issue #931: password reset mails only a confirmed address. An
        # address typed here is not proved by being typed (save_model).
        (
            words.email_confirmation,
            {"fields": (EMAIL_VERIFIED_FIELD, *PENDING_EMAIL_FIELDS)},
        ),
    )


def add_page_fieldsets(words: UserAdminWords) -> Fieldsets:
    """The add page: one page makes a whole account.

    Django's username and password fieldset, its usable-password choice
    included, then the name, the address, whether that address is confirmed,
    and the roles. Each takes the model's own field, so the add form holds
    them to the rules registration does (the columns), and Player starts
    ticked because the model's default is True.

    Args:
        words: The headings (``settings.ACCOUNTS_ADMIN_WORDING.user_admin``).

    Returns:
        The add page's fieldsets.
    """
    return BaseUserAdmin.add_fieldsets + (
        (
            words.profile,
            {
                "classes": ADD_FIELDSET_CLASSES,
                "fields": (REAL_NAME_FIELD, User.EMAIL_FIELD),
            },
        ),
        (
            words.email_confirmation,
            {"classes": ADD_FIELDSET_CLASSES, "fields": (EMAIL_VERIFIED_FIELD,)},
        ),
        (words.roles, {"classes": ADD_FIELDSET_CLASSES, "fields": ROLE_FIELDS}),
    )


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", REAL_NAME_FIELD, User.EMAIL_FIELD, *ROLE_FIELDS)
    list_filter = ROLE_FIELDS
    # Built from the words loaded at startup, so Django's system checks read
    # the fields; each request builds them again (get_fieldsets), so a page
    # shows the words settings hold then.
    fieldsets = change_page_fieldsets(admin_words().user_admin)
    add_fieldsets = add_page_fieldsets(admin_words().user_admin)
    readonly_fields = PENDING_EMAIL_FIELDS
    # The set-password page writes the password column alone (issue #247).
    change_password_form = AdminNewPasswordForm

    def get_fieldsets(self, request: HttpRequest, obj: User | None = None) -> Fieldsets:
        """The add page's fieldsets for a new account, else the change page's.

        Args:
            request: The admin request.
            obj: The account being changed, or None on the add page.

        Returns:
            The fieldsets, headed in the configured words.
        """
        words = admin_words().user_admin
        return (
            add_page_fieldsets(words) if obj is None else change_page_fieldsets(words)
        )

    def save_model(
        self, request: HttpRequest, obj: User, form: ModelForm, change: bool
    ) -> None:
        """Save, unconfirming an address changed without touching the flag.

        Password reset mails only a confirmed address (issue #931), and an
        address is not confirmed by being typed into this form. When the same
        save also changes ``email_verified``, the operator has said what it
        should be, and that stands. On the add page every typed address is a
        change from the empty initial, and the flag starts False, so a new
        account's address is confirmed only when the operator ticks it.

        A change writes only the columns the operator changed (issue #247):
        a bare save writes back every column as this request read the
        account, and would put back a password reset, a sign-in's
        ``last_login`` or a role changed elsewhere while it ran.

        Args:
            request: The admin request.
            obj: The account being saved.
            form: The bound add or change form.
            change: True when editing an existing account.
        """
        if (
            User.EMAIL_FIELD in form.changed_data
            and EMAIL_VERIFIED_FIELD not in form.changed_data
        ):
            obj.email_verified = False
        if not change:
            super().save_model(request, obj, form, change)
            return
        columns = {field.name for field in obj._meta.concrete_fields}
        changed_columns = {name for name in form.changed_data if name in columns}
        if User.EMAIL_FIELD in changed_columns:
            changed_columns.add(EMAIL_VERIFIED_FIELD)
        obj.save(update_fields=changed_columns)
