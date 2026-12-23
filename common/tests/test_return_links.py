"""The way back from a page somebody was sent to (:mod:`common.return_links`).

The page that sent them names its own way back; one nobody named gets the
plain one, in the configured words.
"""

import re
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from common import return_links
from common.refusal_words import CommonRefusalWords, refusal_words
from common.return_links import (
    ReturnLink,
    plain_return_link,
    register_return_link,
    registered_return_links,
    return_link,
)
from common.test_helpers import BaseTestCase
from common.wording import fixed_wording


@contextmanager
def registered(view_name, provider):
    """Register a way back for one test, and take it out again afterwards.

    The registry is the process's: a provider a test left in it would answer
    for that page in every test after it.
    """
    with patch.dict(return_links._PROVIDERS):
        register_return_link(view_name, provider)
        yield


class ReturnLinkTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.reader = self.create_player()

    def asked(self, **query):
        request = RequestFactory().get("/tarmar/characters/create/", query)
        request.user = self.reader
        return request

    def test_no_next_is_no_way_back(self):
        self.assertIsNone(return_link(self.asked()))

    def test_an_off_site_next_is_dropped(self):
        for evil in ("https://evil.example/", "//evil.example/x", "javascript:1"):
            with self.subTest(next=evil):
                self.assertIsNone(return_link(self.asked(next=evil)))

    @override_settings(COMMON_REFUSAL_WORDS=fixed_wording(CommonRefusalWords))
    def test_a_page_that_named_no_words_gets_the_plain_way_back(self):
        home = reverse("home")
        for url in (home, "/no/such/page/"):
            with self.subTest(next=url):
                self.assertEqual(
                    return_link(self.asked(next=url)),
                    ReturnLink(
                        url=url, label="return_link.back", note="return_link.note"
                    ),
                )

    def test_a_page_that_registered_is_asked_for_its_own(self):
        seen = []

        def about_page(url, match, user, subject):
            seen.append((url, match.view_name, user, subject))
            return ReturnLink(url=url, label="Back to About", note="As it was.")

        with registered("about", about_page):
            request = self.asked(next=f"{reverse('about')}?from=here")
            link = return_link(request, subject="the thing made")
        assert link is not None
        self.assertEqual(link.label, "Back to About")
        self.assertEqual(link.url, f"{reverse('about')}?from=here")
        self.assertEqual(seen, [(link.url, "about", request.user, "the thing made")])

    def test_a_page_that_answers_nothing_gets_the_plain_way_back(self):
        about = reverse("about")
        with registered("about", lambda *_asked: None):
            self.assertEqual(
                return_link(self.asked(next=about)), plain_return_link(about)
            )
        self.assertEqual(
            plain_return_link(about).label, refusal_words().return_link.back
        )

    def test_these_tests_leave_the_registry_as_they_found_it(self):
        before = registered_return_links()
        with registered("about", lambda *_asked: None):
            self.assertIn("about", registered_return_links())
        self.assertEqual(registered_return_links(), before)
        self.assertNotIn("about", before)


#: Every template that sends its reader to the character creator or a sheet
#: with ``?next=``, and the URL name of the page it sends them from. A sender
#: added later fails the sweep below until it is listed here, and its page
#: must have named its own way back, or the creator would call it "where you
#: were".
NEXT_SENDERS = {
    "battle/templates/battle/_muster_entry.html": "battle:setup",
    "battle/templates/battle/_shelf_rows.html": "battle:setup",
    "battle/templates/battle/battle_setup.html": "battle:setup",
    "battle/templates/battle/battle_detail.html": "battle:detail",
    "expeditions/templates/expeditions/_party_panel.html": "expeditions:dashboard",
}

#: A link to the creator or a sheet that carries a way back.
SENDS_WITH_NEXT = re.compile(r"\{%\s*url\s+'characters:(?:create|edit)'[^%]*%\}\?next=")


class EverySenderHasItsOwnWayBackTest(SimpleTestCase):
    def test_every_template_that_sends_with_next_is_known(self):
        root = Path(settings.BASE_DIR)
        senders = {
            str(path.relative_to(root))
            for path in root.glob("**/templates/**/*.html")
            if "node_modules" not in path.parts
            and ".venv" not in path.parts
            and SENDS_WITH_NEXT.search(path.read_text(encoding="utf-8"))
        }
        self.assertEqual(senders, set(NEXT_SENDERS))

    def test_every_sending_page_has_named_its_way_back(self):
        self.assertLessEqual(set(NEXT_SENDERS.values()), registered_return_links())
