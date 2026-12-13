"""Configured sentences that carry a link (``common.wording``, issue #312).

``fill_with_markup`` turns a configured sentence into HTML with markup where
its ``{names}`` stand, and ``link_markup`` builds the link that usually goes
there: the door's line naming where to write, the home page's line about the
menu. What reaches the page as markup has to be only what the code built, so
the sentence, the link's words and its address are each escaped, and a link
may open only a path of this site, a web page or a letter. ``counted`` picks
the sentence for one of a thing or for any other number.
"""

from django.test import SimpleTestCase
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from common.roles import GAME_MASTER
from common.wording import counted, fill_with_markup, link_markup


class LinkMarkupTest(SimpleTestCase):
    """``link_markup``: one ``<a>``, escaped, to somewhere a page may link."""

    def test_it_draws_a_link_that_is_safe_to_print(self) -> None:
        link = link_markup("/tarmar/about/", "About")

        self.assertIsInstance(link, SafeString)
        self.assertEqual(link, '<a href="/tarmar/about/">About</a>')

    def test_what_the_link_says_is_escaped(self) -> None:
        link = link_markup("/tarmar/about/", '<b>About</b> & "more"')

        self.assertEqual(
            link,
            '<a href="/tarmar/about/">'
            "&lt;b&gt;About&lt;/b&gt; &amp; &quot;more&quot;</a>",
        )

    def test_the_address_is_escaped_so_it_cannot_close_its_attribute(self) -> None:
        link = link_markup('/tarmar/?next="><script>alert(1)</script>&x=1', "Next")

        self.assertEqual(
            link,
            '<a href="/tarmar/?next=&quot;&gt;&lt;script&gt;alert(1)'
            '&lt;/script&gt;&amp;x=1">Next</a>',
        )

    def test_it_links_to_a_path_a_web_page_or_a_letter(self) -> None:
        for address in (
            "/tarmar/",
            "http://example.com/page",
            "https://example.com/page",
            "HTTPS://example.com/page",
            "mailto:door@example.com",
        ):
            with self.subTest(address=address):
                self.assertIn(f'href="{address}"', link_markup(address, "there"))

    def test_it_refuses_any_other_address(self) -> None:
        for address in (
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            " javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "//another.example/page",
            # A browser reads each of these as //evil.example too: a backslash
            # for the second slash, and a tab or a line break it drops.
            "/\\evil.example",
            "/\t/evil.example",
            "/\n/evil.example",
            "/tarmar/\x00about/",
            "https://example.com/\x7fpage",
            "relative/page",
            "ftp://example.com/file",
            "",
        ):
            with self.subTest(address=address), self.assertRaises(ValueError):
                link_markup(address, "there")


class FillWithMarkupTest(SimpleTestCase):
    """``fill_with_markup``: the sentence as text, only its fillings as markup."""

    def test_markup_built_by_the_caller_is_kept(self) -> None:
        line = fill_with_markup(
            "Write to {address}.", address=link_markup("mailto:a@example.com", "us")
        )

        self.assertIsInstance(line, SafeString)
        self.assertEqual(line, 'Write to <a href="mailto:a@example.com">us</a>.')

    def test_a_plain_text_filling_is_escaped(self) -> None:
        line = fill_with_markup("Hello, {name}.", name="<img src=x onerror=1>&")

        self.assertEqual(line, "Hello, &lt;img src=x onerror=1&gt;&amp;.")

    def test_the_sentences_own_markup_is_escaped(self) -> None:
        line = fill_with_markup(
            '<b>Q&A</b> "here": {address}', address=mark_safe("<i>kept</i>")
        )

        self.assertEqual(
            line, "&lt;b&gt;Q&amp;A&lt;/b&gt; &quot;here&quot;: <i>kept</i>"
        )

    def test_a_filling_is_not_read_again_for_names(self) -> None:
        """Braces inside what fills a name are text, not another name."""
        line = fill_with_markup("Hello, {name}.", name="{name} {0} {other}")

        self.assertEqual(line, "Hello, {name} {0} {other}.")

    def test_a_role_the_sentence_names_is_filled_from_the_configuration(self) -> None:
        line = fill_with_markup(
            "Ask the {game_master} at {address}.", address=mark_safe("<i>the table</i>")
        )

        self.assertEqual(line, f"Ask the {escape(GAME_MASTER)} at <i>the table</i>.")

    def test_a_caller_may_not_fill_a_role(self) -> None:
        """A role's name is the configuration's, as with_role_names holds it."""
        with self.assertRaises(TypeError):
            fill_with_markup("Ask the {game_master}.", game_master="anyone")


class CountedTest(SimpleTestCase):
    """The sentence that counts a thing: one for one, another for the rest."""

    ONE = "{count} member"
    MANY = "{count} members"

    def test_exactly_one_takes_the_sentence_for_one(self) -> None:
        self.assertEqual(counted(self.ONE, self.MANY, 1), "1 member")

    def test_every_other_number_takes_the_other_none_included(self) -> None:
        for count, line in ((0, "0 members"), (2, "2 members"), (21, "21 members")):
            self.assertEqual(counted(self.ONE, self.MANY, count), line)

    def test_a_sentence_need_not_say_the_number(self) -> None:
        self.assertEqual(counted("A lone member", self.MANY, 1), "A lone member")
