"""The preferred contact is settled when it is written, never when it is read.

Issue #238: the profile page's script saved the preferred contact as the page
loaded, so an Admin who only opened an account with one contact method wrote
to it and left an audit line. The preference is now settled by
``User.save`` whenever a contact column is written, on every path that writes
one, and opening a profile writes nothing. Migration 0013 settles the rows
stored before.
"""

from __future__ import annotations

import json
from contextlib import redirect_stdout
from io import StringIO

from django.contrib.admin.sites import site as admin_site
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.forms import modelform_factory
from django.test import (
    Client,
    RequestFactory,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
)
from django.urls import reverse

from accounts.models import (
    CONTACT_METHOD_FIELDS,
    PREFERRED_CONTACT_FIELD,
    User,
    settled_preferred_contact,
)
from accounts.wording import pages_words
from common.test_helpers import TEST_PASSWORD, BaseTestCase

#: The methods, by name: each is also the column that holds it.
EMAIL_METHOD, PHONE_METHOD, DISCORD_METHOD = CONTACT_METHOD_FIELDS
EMAIL = "reach@example.test"
PHONE = "555-0100"
DISCORD = "reach_me"
AUDIT_LOGGER = "origami.audit"
PROFILE_URL = reverse("profile")
OWN_UPDATE_URL = reverse("profile_update_field")


def update_url(account: User) -> str:
    """The manager path that edits ``account``'s profile."""
    return reverse("user_profile_update_field", args=[account.pk])


def stored_preference(account: User) -> str:
    """What the database holds for ``account``'s preferred contact."""
    account.refresh_from_db()
    return account.preferred_contact


def unsettle(account: User, preference: str) -> None:
    """Store ``preference`` without settling it, as a row from before #238."""
    User.objects.filter(pk=account.pk).update(preferred_contact=preference)


class SettledPreferredContactTest(SimpleTestCase):
    def test_the_methods_are_columns_of_the_account(self) -> None:
        for method in CONTACT_METHOD_FIELDS:
            with self.subTest(method=method):
                User._meta.get_field(method)

    def test_one_method_is_the_preference_whatever_was_chosen(self) -> None:
        for chosen in ("", EMAIL_METHOD, DISCORD_METHOD):
            with self.subTest(chosen=chosen):
                self.assertEqual(
                    settled_preferred_contact([PHONE_METHOD], chosen), PHONE_METHOD
                )

    def test_a_choice_among_several_methods_stands(self) -> None:
        self.assertEqual(
            settled_preferred_contact([EMAIL_METHOD, DISCORD_METHOD], DISCORD_METHOD),
            DISCORD_METHOD,
        )

    def test_a_choice_naming_a_method_not_filled_in_is_cleared(self) -> None:
        self.assertEqual(
            settled_preferred_contact([EMAIL_METHOD, PHONE_METHOD], DISCORD_METHOD), ""
        )

    def test_no_method_is_no_preference(self) -> None:
        self.assertEqual(settled_preferred_contact([], EMAIL_METHOD), "")


class SavingSettlesTheChoiceTest(BaseTestCase):
    def test_an_account_made_with_one_method_prefers_it(self) -> None:
        account = self.create_user(email=EMAIL)
        self.assertEqual(stored_preference(account), EMAIL_METHOD)

    def test_a_save_naming_a_contact_column_settles_the_choice(self) -> None:
        account = self.create_user(email=EMAIL)
        unsettle(account, "")
        account.refresh_from_db()
        account.save(update_fields=[User.EMAIL_FIELD])
        self.assertEqual(stored_preference(account), EMAIL_METHOD)

    def test_signing_in_leaves_the_choice_alone(self) -> None:
        # A sign-in saves only last_login; it is not a contact write.
        account = self.create_user(email=EMAIL)
        unsettle(account, "")
        self.login_as(account)
        self.assertEqual(stored_preference(account), "")


class OpeningAProfileWritesNothingTest(BaseTestCase):
    """The server side of opening a profile: the view itself writes nothing.

    A guard, not the test of #238: the view never wrote, and these passed
    before the fix. The write was the page script's, which the Jest tests
    (static/js/__tests__/preferred-contact.test.js) and the Playwright spec
    (e2e/profile-view-writes-nothing.spec.js) pin.
    """

    def setUp(self) -> None:
        super().setUp()
        self.account = self.create_user(email=EMAIL)
        unsettle(self.account, "")

    def test_an_admin_opening_another_account_writes_nothing(self) -> None:
        self.login_as(self.create_admin())
        with self.assertNoLogs(AUDIT_LOGGER):
            response = self.client.get(reverse("user_profile", args=[self.account.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(stored_preference(self.account), "")

    def test_opening_your_own_profile_writes_nothing(self) -> None:
        self.login_as(self.account)
        response = self.client.get(PROFILE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(stored_preference(self.account), "")


class ProfileFieldSavesTest(BaseTestCase):
    """The profile's autosave path, for the holder and for a manager."""

    def post_field(
        self, url: str, field: str, value: str, expect_status: int = 200
    ) -> dict[str, object]:
        response = self.client.post(
            url,
            json.dumps({"field": field, "value": value}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, expect_status, response.content)
        return response.json()

    def test_adding_a_second_method_keeps_the_one_preferred(self) -> None:
        account = self.create_user(email=EMAIL)
        self.login_as(account)
        self.post_field(OWN_UPDATE_URL, PHONE_METHOD, PHONE)
        self.assertEqual(stored_preference(account), EMAIL_METHOD)

    def test_clearing_the_preferred_method_moves_it_to_the_one_left(self) -> None:
        account = self.create_user(
            email=EMAIL, phone=PHONE, preferred_contact=PHONE_METHOD
        )
        self.login_as(account)
        self.post_field(OWN_UPDATE_URL, PHONE_METHOD, "")
        self.assertEqual(stored_preference(account), EMAIL_METHOD)

    def test_a_choice_naming_an_empty_method_is_refused(self) -> None:
        # The page shows a refused pick going back, rather than a pick the
        # server answered 200 to and stored otherwise (#238 review).
        account = self.create_user(
            email=EMAIL, phone=PHONE, preferred_contact=PHONE_METHOD
        )
        self.login_as(account)
        answer = self.post_field(
            OWN_UPDATE_URL, PREFERRED_CONTACT_FIELD, DISCORD_METHOD, expect_status=400
        )
        self.assertEqual(
            answer["error"], pages_words().profile.preference_not_filled_in
        )
        self.assertEqual(stored_preference(account), PHONE_METHOD)

    def test_a_manager_choosing_an_empty_method_is_refused(self) -> None:
        account = self.create_user(phone=PHONE)
        self.login_as(self.create_admin())
        with self.assertNoLogs(AUDIT_LOGGER):
            self.post_field(
                update_url(account),
                PREFERRED_CONTACT_FIELD,
                DISCORD_METHOD,
                expect_status=400,
            )
        self.assertEqual(stored_preference(account), PHONE_METHOD)

    def test_a_manager_choice_for_an_account_that_does_not_exist_is_forbidden(
        self,
    ) -> None:
        # The library's answer, the same as for any field, so the refusal
        # above says nothing about who exists.
        self.login_as(self.create_admin())
        response = self.client.post(
            reverse("user_profile_update_field", args=[999999]),
            json.dumps({"field": PREFERRED_CONTACT_FIELD, "value": DISCORD_METHOD}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    def test_choosing_no_preference_among_several_is_stored(self) -> None:
        account = self.create_user(
            email=EMAIL, phone=PHONE, preferred_contact=PHONE_METHOD
        )
        self.login_as(account)
        self.post_field(OWN_UPDATE_URL, PREFERRED_CONTACT_FIELD, "")
        self.assertEqual(stored_preference(account), "")

    def test_a_choice_among_several_methods_is_stored(self) -> None:
        account = self.create_user(email=EMAIL, discord=DISCORD)
        self.login_as(account)
        self.post_field(OWN_UPDATE_URL, PREFERRED_CONTACT_FIELD, DISCORD_METHOD)
        self.assertEqual(stored_preference(account), DISCORD_METHOD)

    def test_a_manager_clearing_a_method_settles_the_choice(self) -> None:
        account = self.create_user(
            email=EMAIL, phone=PHONE, preferred_contact=PHONE_METHOD
        )
        self.login_as(self.create_admin())
        with self.assertLogs(AUDIT_LOGGER, level="INFO") as logs:
            self.post_field(update_url(account), PHONE_METHOD, "")
        self.assertEqual(stored_preference(account), EMAIL_METHOD)
        # The audit line names the field the manager changed.
        self.assertEqual(len(logs.output), 1)
        self.assertIn("field=phone", logs.output[0])

    def test_an_admin_setting_the_only_address_makes_it_preferred(self) -> None:
        # The address path saves named columns (update_fields), which must
        # carry the settled preference with them.
        account = self.create_user()
        self.login_as(self.create_admin())
        self.post_field(update_url(account), User.EMAIL_FIELD, EMAIL)
        account.refresh_from_db()
        self.assertEqual(account.email, EMAIL)
        self.assertEqual(account.preferred_contact, EMAIL_METHOD)


class RegistrationTest(TestCase):
    def test_one_method_with_no_choice_posted_is_preferred(self) -> None:
        # The select is disabled with one method; without the page's script
        # to re-enable it, the form posts no choice.
        Client().post(
            reverse("register"),
            {
                "username": "one_way",
                "password1": TEST_PASSWORD,
                "password2": TEST_PASSWORD,
                DISCORD_METHOD: DISCORD,
            },
        )
        account = User.objects.get(username="one_way")
        self.assertEqual(account.preferred_contact, DISCORD_METHOD)


class DjangoAdminTest(TestCase):
    def test_a_save_through_djangos_admin_settles_the_choice(self) -> None:
        account = User.objects.create_user(
            username="admin_edited",
            password=TEST_PASSWORD,
            email=EMAIL,
            discord=DISCORD,
            preferred_contact=DISCORD_METHOD,
        )
        form_class = modelform_factory(
            User, fields=[DISCORD_METHOD, PHONE_METHOD, PREFERRED_CONTACT_FIELD]
        )
        form = form_class(
            data={
                DISCORD_METHOD: "",
                PHONE_METHOD: "",
                PREFERRED_CONTACT_FIELD: DISCORD_METHOD,
            },
            instance=account,
        )
        self.assertTrue(form.is_valid(), form.errors)
        admin_site._registry[User].save_model(
            RequestFactory().post("/admin/"), form.instance, form, change=True
        )
        self.assertEqual(stored_preference(account), EMAIL_METHOD)


class MigrationSettlesStoredRowsTest(TransactionTestCase):
    """Migration 0013 settles every preference stored before #238."""

    available_apps = None
    BEFORE = "0012_user_email_verification"
    AFTER = "0013_preferred_contact_settled"

    def migrate_to(self, target: str):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([("accounts", target)])
        executor.loader.build_graph()
        return state

    def tearDown(self) -> None:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        newest = [name for _app, name in executor.loader.graph.leaf_nodes("accounts")]
        self.migrate_to(newest[0])
        super().tearDown()

    def test_each_row_holds_its_settled_choice(self) -> None:
        before = self.migrate_to(self.BEFORE)
        user_then = before.apps.get_model("accounts", "User")
        # The historical model has no settling save, so these stay as written.
        rows = {
            "one_way_unchosen": ({EMAIL_METHOD: EMAIL}, "", EMAIL_METHOD),
            "chose_an_empty_method": (
                {EMAIL_METHOD: EMAIL, PHONE_METHOD: PHONE},
                DISCORD_METHOD,
                "",
            ),
            "chose_among_several": (
                {EMAIL_METHOD: EMAIL, PHONE_METHOD: PHONE},
                PHONE_METHOD,
                PHONE_METHOD,
            ),
            "no_way": ({}, EMAIL_METHOD, ""),
        }
        for username, (methods, chosen, _settled) in rows.items():
            user_then.objects.create(
                username=username, preferred_contact=chosen, **methods
            )

        printed = StringIO()
        with redirect_stdout(printed):
            after = self.migrate_to(self.AFTER)
        # Three of the rows differ from their settled choice. Only the change is
        # counted: the total would hold only while no earlier migration makes
        # an account.
        self.assertIn("of 3 accounts", printed.getvalue())
        user_now = after.apps.get_model("accounts", "User")
        for username, (_methods, _chosen, settled) in rows.items():
            with self.subTest(username=username):
                self.assertEqual(
                    user_now.objects.get(username=username).preferred_contact, settled
                )
