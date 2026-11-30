"""Django's admin adds a whole account on one page.

The add page asks for the name, the address, whether that address is
confirmed, and the three roles beside Django's username and password, so
saving it makes an account nobody has to finish on a second page. The
address rule of issue #931 holds there too: a typed address is unconfirmed
unless the operator ticks ``email_verified`` in the same save.
"""

from __future__ import annotations

from django.contrib.admin.sites import site as admin_site
from django.contrib.auth import get_permission_codename
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.forms import BaseForm
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from origami_auth import views as origami_auth_views

from accounts.admin import REAL_NAME_FIELD
from accounts.forms import RegistrationForm
from accounts.models import (
    EMAIL_VERIFIED_FIELD,
    PENDING_EMAIL_FIELDS,
    ROLE_ADMIN_FIELD,
    ROLE_FIELDS,
    User,
)
from common.test_helpers import TEST_PASSWORD, BaseTestCase

ADD_URL = reverse("admin:accounts_user_add")
NEW_USERNAME = "newcomer"
NEW_PASSWORD = "LanternBridge42x"
NEW_EMAIL = "newcomer@example.test"
NEW_REAL_NAME = "Wren Ashdown"
#: What the admin posts for a ticked checkbox.
TICKED = "on"
#: Django's own add page: the username, the usable-password choice, the two
#: password entries.
DJANGO_ADD_FIELDS = BaseUserAdmin.add_fieldsets[0][1]["fields"]
#: The fields the add page gains beside Django's username and password.
ADDED_FIELDS = (REAL_NAME_FIELD, User.EMAIL_FIELD, EMAIL_VERIFIED_FIELD, *ROLE_FIELDS)


def posted_account(**overrides: str) -> dict[str, str]:
    """What the add page posts for a whole account, every box ticked.

    Args:
        **overrides: Values to replace. An empty string leaves the field out
            of the post, as the browser leaves out an unticked checkbox.

    Returns:
        The post data.
    """
    data = {
        "username": NEW_USERNAME,
        "usable_password": "true",
        "password1": NEW_PASSWORD,
        "password2": NEW_PASSWORD,
        REAL_NAME_FIELD: NEW_REAL_NAME,
        User.EMAIL_FIELD: NEW_EMAIL,
        EMAIL_VERIFIED_FIELD: TICKED,
        **dict.fromkeys(ROLE_FIELDS, TICKED),
        **overrides,
    }
    return {name: value for name, value in data.items() if value}


def add_form_class() -> type[BaseForm]:
    """The form the admin builds for its add page, as a superuser gets it."""
    request = RequestFactory().get(ADD_URL)
    request.user = User(is_staff=True, is_superuser=True)
    return admin_site._registry[User].get_form(request, None)


class AdminAddUserTestCase(BaseTestCase):
    """Signed in as a superuser, on the admin's add page."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser(
            username="keeper", password=TEST_PASSWORD
        )
        self.login_as(self.superuser)

    def add_user(self, **overrides: str) -> User:
        """Post the add page with a whole account and return what it made.

        Args:
            **overrides: Passed to :func:`posted_account`.

        Returns:
            The account the save created.
        """
        posted = posted_account(**overrides)
        response = self.client.post(ADD_URL, posted)
        created = User.objects.get(username=NEW_USERNAME)
        self.assertRedirects(
            response, reverse("admin:accounts_user_change", args=[created.pk])
        )
        return created


class AddPageTest(AdminAddUserTestCase):
    def test_the_page_asks_for_the_whole_account(self) -> None:
        response = self.client.get(ADD_URL)
        self.assertEqual(response.status_code, 200)
        form = response.context["adminform"].form
        for name in (*DJANGO_ADD_FIELDS, *ADDED_FIELDS):
            self.assertIn(name, form.fields)
        for name in ADDED_FIELDS:
            self.assertIn(name, form.fields)
            self.assertContains(response, f'name="{name}"')

    def test_player_starts_ticked_and_nothing_else_does(self) -> None:
        response = self.client.get(ADD_URL)
        form = response.context["adminform"].form
        self.assertIs(form["is_player"].value(), True)
        self.assertContains(response, str(form["is_player"]), html=True)
        self.assertIn("checked", str(form["is_player"]))
        for name in ("is_dm", "is_role_admin", EMAIL_VERIFIED_FIELD):
            self.assertFalse(form[name].value(), name)
            self.assertNotIn("checked", str(form[name]))

    def test_saving_creates_the_account_with_every_field(self) -> None:
        created = self.add_user()
        self.assertTrue(created.check_password(NEW_PASSWORD))
        self.assertEqual(created.real_name, NEW_REAL_NAME)
        self.assertEqual(created.email, NEW_EMAIL)
        self.assertTrue(created.email_verified)
        self.assertTrue(created.is_player)
        self.assertTrue(created.is_dm)
        self.assertTrue(created.is_role_admin)
        # The add page grants no Django staff rights: those stay on the
        # change page, where they always were.
        self.assertFalse(created.is_staff)
        self.assertFalse(created.is_superuser)

    def test_player_can_be_left_unticked(self) -> None:
        created = self.add_user(is_player="", is_dm="", is_role_admin="")
        self.assertFalse(created.is_player)
        self.assertFalse(created.is_dm)
        self.assertFalse(created.is_role_admin)

    def test_the_usable_password_choice_still_works(self) -> None:
        created = self.add_user(usable_password="false", password1="", password2="")
        self.assertFalse(created.has_usable_password())
        self.assertEqual(created.email, NEW_EMAIL)


class AddPageAddressRuleTest(AdminAddUserTestCase):
    """Issue #931 on the add page: typing an address does not confirm it."""

    def test_a_typed_address_is_unconfirmed_unless_ticked(self) -> None:
        created = self.add_user(**{EMAIL_VERIFIED_FIELD: ""})
        self.assertEqual(created.email, NEW_EMAIL)
        self.assertFalse(created.email_verified)

    def test_ticking_it_in_the_same_save_confirms_it(self) -> None:
        created = self.add_user()
        self.assertTrue(created.email_verified)

    def test_no_address_and_no_tick_leaves_it_unconfirmed(self) -> None:
        created = self.add_user(**{User.EMAIL_FIELD: "", EMAIL_VERIFIED_FIELD: ""})
        self.assertEqual(created.email, "")
        self.assertFalse(created.email_verified)


class AddFormRulesTest(BaseTestCase):
    """The add form holds the name and address to registration's rules."""

    def test_the_name_and_address_take_registrations_rules(self) -> None:
        added = add_form_class()().fields
        registering = RegistrationForm().fields
        for name in (REAL_NAME_FIELD, User.EMAIL_FIELD):
            with self.subTest(field=name):
                self.assertIs(type(added[name]), type(registering[name]))
                self.assertEqual(added[name].required, registering[name].required)
                self.assertEqual(
                    getattr(added[name], "max_length", None),
                    getattr(registering[name], "max_length", None),
                )

    def test_an_address_another_account_holds_is_taken_as_registration_takes_it(
        self,
    ) -> None:
        User.objects.create_user(username="first", email=NEW_EMAIL)
        data = posted_account()
        added = add_form_class()(data=data)
        registering = RegistrationForm(data={**data, "username": "second"})
        self.assertEqual(added.is_valid(), registering.is_valid())
        self.assertTrue(added.is_valid(), added.errors)

    def test_a_malformed_address_is_refused_by_both(self) -> None:
        data = posted_account(**{User.EMAIL_FIELD: "not-an-address"})
        self.assertIn(User.EMAIL_FIELD, add_form_class()(data=data).errors)
        self.assertIn(User.EMAIL_FIELD, RegistrationForm(data=data).errors)


class AddPageAccessTest(BaseTestCase):
    """Only a superuser, or staff granted both add and change, reaches the page.

    Django's user admin asks for both: add alone could make a superuser, which
    is the change permission by another road.
    """

    def staff_holding(self, *actions: str) -> User:
        """A signed-in staff account holding the account model's ``actions``.

        Args:
            *actions: Django's permission actions, such as ``"add"``.

        Returns:
            The account, signed in.
        """
        staff = self.create_user(username="clerk", is_staff=True)
        content_type = ContentType.objects.get_for_model(User)
        staff.user_permissions.set(
            Permission.objects.get(
                content_type=content_type,
                codename=get_permission_codename(action, User._meta),
            )
            for action in actions
        )
        self.login_as(staff)
        return staff

    def assert_refused(self) -> None:
        """The page and its save answer 403, and no account is made."""
        self.assertEqual(self.client.get(ADD_URL).status_code, 403)
        self.assertEqual(self.client.post(ADD_URL, posted_account()).status_code, 403)
        self.assertFalse(User.objects.filter(username=NEW_USERNAME).exists())

    def test_staff_without_the_permission_is_refused(self) -> None:
        self.staff_holding()
        self.assert_refused()

    def test_staff_with_add_alone_is_refused(self) -> None:
        self.staff_holding("add")
        self.assert_refused()

    def test_staff_with_add_and_change_adds_an_account(self) -> None:
        self.staff_holding("add", "change")
        self.assertEqual(self.client.get(ADD_URL).status_code, 200)
        response = self.client.post(ADD_URL, posted_account())
        created = User.objects.get(username=NEW_USERNAME)
        self.assertRedirects(
            response, reverse("admin:accounts_user_change", args=[created.pk])
        )
        self.assertEqual(created.email, NEW_EMAIL)
        self.assertTrue(created.is_role_admin)

    def test_the_sites_admin_role_is_not_django_staff(self) -> None:
        role_admin = self.create_admin()
        self.login_as(role_admin)
        response = self.client.get(ADD_URL)
        self.assertRedirects(
            response,
            f"{reverse('admin:login')}?next={ADD_URL}",
            fetch_redirect_response=False,
        )

    def test_a_signed_out_visitor_is_sent_to_sign_in(self) -> None:
        response = self.client.get(ADD_URL)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(username=NEW_USERNAME).exists())


class FieldNamesTest(SimpleTestCase):
    """Each field name the accounts code spells is the model's own, once."""

    def test_the_roles_are_origami_auths_roles(self) -> None:
        self.assertEqual(set(ROLE_FIELDS), origami_auth_views.ROLE_FIELDS)
        self.assertEqual(len(ROLE_FIELDS), len(set(ROLE_FIELDS)))
        self.assertIn(ROLE_ADMIN_FIELD, ROLE_FIELDS)

    def test_every_name_is_a_field_of_the_model(self) -> None:
        for name in (
            *ROLE_FIELDS,
            EMAIL_VERIFIED_FIELD,
            *PENDING_EMAIL_FIELDS,
            REAL_NAME_FIELD,
            User.EMAIL_FIELD,
        ):
            with self.subTest(field=name):
                self.assertEqual(User._meta.get_field(name).name, name)
