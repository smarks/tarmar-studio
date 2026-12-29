"""Tests extracted from monolithic root tests.py (issue #17).

Imports kept broad to match the original module — the legacy file did
most of its imports inline inside test methods.
"""

from django.utils.html import escape

from accounts.wording import pages_words
from common.test_helpers import BaseTestCase
from common.theme import TARMAR_THEME


class HomePageTest(BaseTestCase):
    def test_home_page_signed_out(self):
        """The page is accessible, with login and register links."""
        response = self.client.get("/tarmar/")
        self.assertEqual(response.status_code, 200)
        for name, text in (
            ("login link", "/tarmar/accounts/login/"),
            ("register link", "/tarmar/accounts/register/"),
        ):
            with self.subTest(name):
                self.assertContains(response, text)

    def test_home_page_opens_on_its_heading_and_not_on_the_picture(self):
        """Verify the home page opens on its heading.

        This used to check for the hero image the page opened on. Issue #312
        moved that picture to the passphrase door, so the page opens on the
        game's name, read from the page wording, and carries no picture.
        """
        picture = TARMAR_THEME.door_picture
        assert picture is not None
        response = self.client.get("/tarmar/")
        self.assertContains(
            response,
            f'<h1 id="home-heading">{escape(pages_words().home.heading)}</h1>',
        )
        self.assertNotContains(response, picture.path)

    def test_home_page_when_authenticated(self):
        self.login_as(self.create_user(username="homeuser"))
        response = self.client.get("/tarmar/")
        with self.subTest("has logout link"):
            self.assertContains(response, "/tarmar/accounts/logout/")
        with self.subTest("hides register link"):
            self.assertNotContains(response, "/tarmar/accounts/register/")
        with self.subTest("does not show login link"):
            self.assertNotContains(response, '"/tarmar/accounts/login/"')
