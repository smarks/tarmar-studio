"""The home page's guide to the site ends with a way to leave a comment.

The row for leaving a comment comes last, after the one for playing, and opens
the repository's issue forms (bug, feature request, general comment). The
address is built from REPOSITORY_PUBLIC_URL, the one repository setting.

Until issue #312 the two were the last links of a row across the top of the
page; the guide's rows replaced that row. What the two are called is page
wording now (``[guide_names]`` in ``config/accounts-pages.toml``), so the
tests read the names back and pin neither.
"""

import re
from unittest.mock import patch

from accounts.wording import pages_words
from common.test_helpers import BaseTestCase

HOME_URL = "/tarmar/"
PUBLIC_REPOSITORY_URL = "https://github.com/smarks/tarmar-studio"
ISSUES_URL = "https://github.com/smarks/tarmar-studio/issues/new/choose"


class HomeCommentLinkTest(BaseTestCase):
    """Signed in or out, the guide offers the issues page last."""

    def guide_links(self) -> list[tuple[str, str]]:
        """The guide's row links as (opening tag, text) pairs, in order."""
        page = self.client.get(HOME_URL).content.decode()
        guide = re.search(r'<ul class="guide-list">(.*?)</ul>', page, re.DOTALL)
        assert guide is not None, "home page has no guide to the site"
        return re.findall(r'(<a class="guide-name"[^>]*>)([^<]*)</a>', guide.group(1))

    def assert_comment_link_follows_play(self) -> None:
        names = pages_words().guide_names
        links = self.guide_links()
        texts = [text for _tag, text in links]
        self.assertEqual(texts[-2:], [names.play, names.comment])
        self.assertIn(f'href="{ISSUES_URL}"', links[-1][0])

    def test_signed_out_visitor_sees_the_link(self) -> None:
        self.assert_comment_link_follows_play()

    def test_signed_in_player_sees_the_link(self) -> None:
        self.login_as(self.create_user("comment-player"))
        self.assert_comment_link_follows_play()

    def test_link_opens_in_a_new_tab_without_an_opener(self) -> None:
        tag = self.guide_links()[-1][0]
        self.assertIn('target="_blank"', tag)
        self.assertIn('rel="noopener"', tag)


class FooterCommitLinkTest(BaseTestCase):
    """The footer's version is a link only for a Game Master or admin (#914).

    Everyone gets the repository's root as "Source code"; the commit id is
    plain text unless the viewer is a Game Master or admin, who get a link to
    the running commit in the same repository (#997).
    """

    COMMIT_SHA = "0123456789abcdef0123456789abcdef01234567"
    COMMIT_URL = f"{PUBLIC_REPOSITORY_URL}/commit/{COMMIT_SHA}"

    def footer(self) -> str:
        """The home page's footer markup, with a known commit checked out."""
        with patch(
            "common.context_processors._get_git_info",
            return_value={"sha": self.COMMIT_SHA, "date": "2026-10-08"},
        ):
            page = self.client.get(HOME_URL).content.decode()
        footer = re.search(r"<footer>(.*?)</footer>", page, re.DOTALL)
        assert footer is not None, "page has no footer"
        return footer.group(1)

    def assert_public_view(self, footer: str) -> None:
        self.assertIn(f'<a href="{PUBLIC_REPOSITORY_URL}"', footer)
        self.assertIn("Version: 0123456</span>", footer)
        self.assertNotIn("/commit/", footer)

    def test_signed_out_visitor_sees_the_public_root_and_the_id_as_text(self) -> None:
        self.assert_public_view(self.footer())

    def test_player_sees_the_public_root_and_the_id_as_text(self) -> None:
        self.login_as(self.create_user("footer-player"))
        self.assert_public_view(self.footer())

    def test_game_master_sees_the_commit_link(self) -> None:
        self.login_as(self.create_dm("footer-game-master"))
        footer = self.footer()
        self.assertIn(f'<a href="{self.COMMIT_URL}"', footer)
        self.assertIn(f'<a href="{PUBLIC_REPOSITORY_URL}"', footer)

    def test_admin_sees_the_commit_link(self) -> None:
        self.login_as(self.create_admin("footer-admin"))
        self.assertIn(f'<a href="{self.COMMIT_URL}"', self.footer())

    def test_no_checked_out_commit_means_no_version(self) -> None:
        self.login_as(self.create_dm("footer-no-commit"))
        with patch(
            "common.context_processors._get_git_info",
            return_value={"sha": "", "date": ""},
        ):
            page = self.client.get(HOME_URL).content.decode()
        self.assertNotIn("Version:", page)
        self.assertNotIn("/commit/", page)
        self.assertIn(f'<a href="{PUBLIC_REPOSITORY_URL}"', page)

    def test_every_link_comes_from_the_one_setting(self) -> None:
        with self.settings(REPOSITORY_PUBLIC_URL="https://example.test/repository"):
            self.assertIn('<a href="https://example.test/repository"', self.footer())
            # The comment link is built from the same setting, so the three
            # cannot point at different repositories.
            home = self.client.get(HOME_URL).content.decode()
            self.assertIn(
                'href="https://example.test/repository/issues/new/choose"', home
            )
            self.login_as(self.create_dm("footer-settings-gm"))
            self.assertIn(
                f'<a href="https://example.test/repository/commit/{self.COMMIT_SHA}"',
                self.footer(),
            )
