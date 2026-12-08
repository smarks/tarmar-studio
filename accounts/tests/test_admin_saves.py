"""Django's admin writes only what it changes on an account (issue #247).

A bare ``save()`` writes back every column of the account as the request read
it, so a role granted or revoked, a password reset or a profile save that
landed while an admin page was in flight was put back. The set-password page
now writes the password column alone, and the change page the columns the
operator changed.
"""

from __future__ import annotations

from django.contrib.admin.sites import site as admin_site
from django.contrib.admin.widgets import RelatedFieldWidgetWrapper
from django.contrib.auth.models import Group
from django.forms import Form, modelform_factory
from django.test import RequestFactory
from django.urls import reverse

from accounts.admin import REAL_NAME_FIELD, UserAdmin
from accounts.models import User
from common.test_helpers import (
    TEST_PASSWORD,
    BaseTestCase,
    account_changed_after_read,
)

NEW_PASSWORD = "LanternBridge42x"
RESET_PASSWORD = "HarbourLight93k"
NEW_REAL_NAME = "Wren Ashdown"
NEW_EMAIL = "wren@example.com"


def posted_as_rendered(form: Form) -> dict[str, object]:
    """What a browser posts back from ``form`` as the page rendered it.

    Each field's widget gives the names and values it put on the page (a
    split date and time gives two); a checkbox is posted only when ticked,
    and a disabled field not at all. The admin's add-another wrapper is
    looked through to the widget it wraps.

    Args:
        form: The form a page rendered.

    Returns:
        The post data, one entry per name on the page.
    """
    posted: dict[str, object] = {}
    for bound_field in form:
        if bound_field.field.disabled:
            continue
        widget = bound_field.field.widget
        if isinstance(widget, RelatedFieldWidgetWrapper):
            widget = widget.widget
        rendered = widget.get_context(bound_field.html_name, bound_field.value(), {})[
            "widget"
        ]
        for part in rendered.get("subwidgets", [rendered]):
            if part.get("type") == "checkbox":
                if part["attrs"].get("checked"):
                    posted[part["name"]] = "on"
            else:
                posted[part["name"]] = "" if part["value"] is None else part["value"]
    return posted


class AdminSavesTestCase(BaseTestCase):
    """A superuser on the admin, and the account it edits."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser(
            username="keeper", password=TEST_PASSWORD
        )
        self.account = User.objects.create_user(
            username="edited", password=TEST_PASSWORD
        )
        self.login_as(self.superuser)


class AdminSetPasswordTest(AdminSavesTestCase):
    def set_password_while_the_row_changes(self, **columns: object) -> User:
        """Set the account's password on the admin, ``columns`` landing mid-way.

        Args:
            **columns: What lands on the account after the page reads it.

        Returns:
            The account as stored afterwards.
        """
        url = reverse("admin:auth_user_password_change", args=[self.account.pk])
        with account_changed_after_read(
            UserAdmin, "get_object", self.account.pk, **columns
        ):
            response = self.client.post(
                url,
                {
                    "usable_password": "true",
                    "password1": NEW_PASSWORD,
                    "password2": NEW_PASSWORD,
                },
            )
        self.assertRedirects(
            response, reverse("admin:accounts_user_change", args=[self.account.pk])
        )
        stored = User.objects.get(pk=self.account.pk)
        self.assertTrue(stored.check_password(NEW_PASSWORD))
        return stored

    def test_a_role_granted_meanwhile_stays_granted(self) -> None:
        self.assertTrue(self.set_password_while_the_row_changes(is_dm=True).is_dm)

    def test_a_role_revoked_meanwhile_stays_revoked(self) -> None:
        User.objects.filter(pk=self.account.pk).update(is_player=True)
        stored = self.set_password_while_the_row_changes(is_player=False)
        self.assertFalse(stored.is_player)


class AdminChangePageTest(AdminSavesTestCase):
    def test_a_change_leaves_the_columns_it_did_not_touch(self) -> None:
        # The change page has read the account; a role grant and a password
        # reset land before it saves the name the operator typed.
        stale = User.objects.get(pk=self.account.pk)
        landed = User.objects.get(pk=self.account.pk)
        landed.set_password(RESET_PASSWORD)
        landed.is_dm = True
        landed.save(update_fields=["password", "is_dm"])

        form_class = modelform_factory(User, fields=[REAL_NAME_FIELD, "is_dm"])
        form = form_class(
            data={REAL_NAME_FIELD: NEW_REAL_NAME, "is_dm": ""}, instance=stale
        )
        self.assertTrue(form.is_valid(), form.errors)
        admin_site._registry[User].save_model(
            RequestFactory().post("/admin/"), form.instance, form, change=True
        )

        stored = User.objects.get(pk=self.account.pk)
        self.assertEqual(stored.real_name, NEW_REAL_NAME)
        self.assertTrue(stored.is_dm)
        self.assertTrue(stored.check_password(RESET_PASSWORD))

    def test_the_change_page_leaves_a_role_granted_while_it_saved(self) -> None:
        # The operator opens the page and changes the address, the groups and
        # staff status; a Game Master grant lands after the post reads the
        # account and before the page saves.
        table_keepers = Group.objects.create(name="Table keepers")
        url = reverse("admin:accounts_user_change", args=[self.account.pk])
        posted = posted_as_rendered(self.client.get(url).context["adminform"].form)
        posted.update(
            {
                User.EMAIL_FIELD: NEW_EMAIL,
                "groups": [str(table_keepers.pk)],
                "is_staff": "on",
            }
        )
        with account_changed_after_read(
            UserAdmin, "get_object", self.account.pk, is_dm=True
        ):
            response = self.client.post(url, posted)
        self.assertRedirects(response, reverse("admin:accounts_user_changelist"))

        stored = User.objects.get(pk=self.account.pk)
        self.assertEqual(stored.email, NEW_EMAIL)
        self.assertFalse(stored.email_verified)
        self.assertTrue(stored.is_staff)
        self.assertEqual(list(stored.groups.all()), [table_keepers])
        self.assertTrue(stored.is_dm)
        self.assertTrue(stored.check_password(TEST_PASSWORD))
