"""Tests extracted from monolithic root tests.py (issue #17).

Imports kept broad to match the original module — the legacy file did
most of its imports inline inside test methods.
"""

from common.test_helpers import BaseTestCase


class UITest(BaseTestCase):
    """UI tests for templates and page elements."""

    def test_home_page_markup(self):
        response = self.client.get("/tarmar/")
        for name, text in (
            ("hamburger menu button", 'id="menuToggle"'),
            ("hamburger menu", 'id="menu"'),
            ("logo", "Tarmar Studio"),
            ("favicon link", "favicon.svg"),
        ):
            with self.subTest(name):
                self.assertContains(response, text)

    def test_login_page_markup(self):
        response = self.client.get("/tarmar/accounts/login/")
        for name, text in (
            ("username field", 'name="username"'),
            ("password field", 'name="password"'),
            ("submit button", 'type="submit"'),
            ("link to register", "/tarmar/accounts/register/"),
        ):
            with self.subTest(name):
                self.assertContains(response, text)

    def test_register_page_markup(self):
        response = self.client.get("/tarmar/accounts/register/")
        account = ("username", "password1", "password2")
        contact = ("real_name", "email", "phone", "discord", "preferred_contact")
        for field in account + contact:
            with self.subTest("registration field", field=field):
                self.assertContains(response, f'name="{field}"')
        for name, text in (
            ("preferred contact dropdown id", 'id="id_preferred_contact"'),
            ("preferred contact dropdown", "<select"),
            ("link to login", "/tarmar/accounts/login/"),
        ):
            with self.subTest(name):
                self.assertContains(response, text)

    def test_profile_page_markup(self):
        self.login_as(self.create_user(username="displayuser"))
        response = self.client.get("/tarmar/accounts/profile/")
        for name, text in (
            ("hamburger menu button", 'id="menuToggle"'),
            ("hamburger menu", 'id="menu"'),
            ("displays username", "displayuser"),
        ):
            with self.subTest(name):
                self.assertContains(response, text)

    def test_profile_displays_optional_fields_when_set(self):
        """Profile page should display optional fields when they have values."""
        user = self.create_user(
            username="fulluser",
            real_name="Full User",
            email="full@example.com",
            phone="1234567890",
            discord="fulluser_disc",
        )
        self.login_as(user)
        response = self.client.get("/tarmar/accounts/profile/")
        self.assertContains(response, "Full User")
        self.assertContains(response, "full@example.com")
        self.assertContains(response, "1234567890")
        self.assertContains(response, "fulluser_disc")
