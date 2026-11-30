"""The admin's account headings are configuration, not code.

The headings of the sections this site adds to Django's admin pages for an
account are read from ``config/accounts-admin.toml``
(``settings.ACCOUNTS_ADMIN_WORDING``). The shipped file is Spencer's to edit,
so these tests pin none of its words: they run under fixed words in which each
heading is its own table and key.
"""

from dataclasses import fields
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from accounts.models import User
from accounts.wording import AccountsAdminWording, UserAdminWords, load_admin_wording
from common.test_helpers import TEST_PASSWORD, BaseTestCase
from common.wording import fixed_wording

ROOT = Path(settings.BASE_DIR)
FIXED_WORDS = fixed_wording(AccountsAdminWording)

#: Run under words in which each heading is its own table and key.
with_fixed_words = override_settings(ACCOUNTS_ADMIN_WORDING=FIXED_WORDS)

#: Every heading of the fixed words, as the pages should show them.
FIXED_HEADINGS = [
    getattr(FIXED_WORDS.user_admin, heading.name) for heading in fields(UserAdminWords)
]


class ShippedAdminWordingTest(SimpleTestCase):
    def test_the_shipped_file_loads_and_settings_hold_the_named_file(self):
        load_admin_wording(ROOT / "config" / "accounts-admin.toml")
        self.assertEqual(
            load_admin_wording(settings.ACCOUNTS_ADMIN_WORDING_FILE),
            settings.ACCOUNTS_ADMIN_WORDING,
        )


@with_fixed_words
class TheHeadingsFollowTheConfigurationTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.superuser = User.objects.create_superuser(
            username="keeper", password=TEST_PASSWORD
        )
        self.login_as(self.superuser)

    def assert_headed_in_the_configured_words(self, url: str) -> None:
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        for heading in FIXED_HEADINGS:
            with self.subTest(url=url, heading=heading):
                self.assertContains(response, heading)

    def test_the_add_page_is_headed_in_the_configured_words(self):
        self.assert_headed_in_the_configured_words(reverse("admin:accounts_user_add"))

    def test_the_change_page_is_headed_in_the_configured_words(self):
        self.assert_headed_in_the_configured_words(
            reverse("admin:accounts_user_change", args=[self.superuser.pk])
        )
