"""The one rule for which reference pages a player may not read (issue #166)."""

from unittest.mock import patch

from django.test import SimpleTestCase

from reference.nav import is_dm_only_path

# Generic pages: an ordinary one, one flagged dm_only with a child, and a
# flagged page nested in an ordinary section.
NAV = [
    {"title": "Open", "slug": "open-page"},
    {
        "title": "Hidden",
        "slug": "hidden-section",
        "dm_only": True,
        "children": [{"title": "Child", "slug": "child-page"}],
    },
    {
        "title": "Section",
        "slug": "section",
        "children": [{"title": "Flagged", "slug": "flagged-page", "dm_only": True}],
    },
]


class IsDmOnlyPathTest(SimpleTestCase):
    def setUp(self):
        patcher = patch("reference.nav.REFERENCE_NAV", NAV)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_dm_rules_prefix_is_dm_only(self):
        self.assertTrue(is_dm_only_path("dm-rules"))
        self.assertTrue(is_dm_only_path("dm-rules/any-page"))

    def test_a_page_flagged_in_the_nav_is_dm_only(self):
        self.assertTrue(is_dm_only_path("hidden-section"))
        self.assertTrue(is_dm_only_path("section/flagged-page"))

    def test_the_child_of_a_flagged_page_is_dm_only(self):
        self.assertTrue(is_dm_only_path("hidden-section/child-page"))

    def test_an_ordinary_public_page_is_not(self):
        self.assertFalse(is_dm_only_path("open-page"))
        self.assertFalse(is_dm_only_path("section"))
