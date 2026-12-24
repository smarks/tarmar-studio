"""A ``/rules`` question is sent with the pages that fit (issue #374).

``/rules`` pasted the whole public rules tree into the turn, whatever the
session's length, and late in a long session it no longer fit beside the
history: the context guard dropped the canon excerpts and then sent the turn
over the window. Now the pages that bear most on the question are sent, as
many as fit the room the fold always leaves; how many depends on the window,
never on the session, and every page left out is named to the model.
"""

import json
import math
import re
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from common.test_helpers import BaseTestCase
from gm.messages import (
    POINT_AT_LEFT_OUT_PAGES,
    build_rules_lookup_message,
    rules_lookup_message,
)
from gm.models import GMSession
from gm.retrieval import estimate_message_tokens
from gm.rules_pages import (
    NARRATE_WORDS_TOKENS,
    RulesPage,
    RulesSelection,
    load_rules_pages,
    page_scores,
    rank_pages,
    rules_room,
    select_rules_pages,
    unfolded_rules_room,
)
from gm.services import get_system_message, load_rules
from gm.summary import FOLD_AT_FRACTION, history_tokens, usable_budget
from gm.testing import gm_replies
from gm.turn_engine.messages import narrate_message
from gm.turn_engine.policy import MODE_AIDE, MODE_PLAY, TurnPolicy
from gm.turn_engine.state import state_block_tokens
from reference.paths import DM_RULES_DIR, PUBLIC_RULES_DIR

STREAM_URL = "/tarmar/gm/stream/"

#: Where a ``/rules`` message's pages begin and its question is asked.
LOOKUP_STARTS = "I need a precise rules lookup."
QUESTION_ASKED = "Based on these rules: "

#: A page about one thing, padded to a size, for the selection tests.
PAGE_CHARS = 4000


def page(path: str, topic: str) -> RulesPage:
    """A page that talks about ``topic`` and nothing else in particular."""
    filler = "The rule applies as written. " * (PAGE_CHARS // 28)
    return RulesPage(path=path, text=f"# {topic}\n\n{topic} works like this. {filler}")


TREE = [
    page("characters/attributes.md", "Strength"),
    page("combat/grappling.md", "Grappling"),
    page("combat/movement.md", "Movement"),
    page("equipment/weapons.md", "Longsword"),
    page("magic/casting.md", "Mana"),
]


def lookup_in(message_content: str, question: str) -> str:
    """The ``/rules`` text inside a call's last message."""
    start = message_content.index(LOOKUP_STARTS)
    end = message_content.index(f"{QUESTION_ASKED}{question}") + len(
        f"{QUESTION_ASKED}{question}"
    )
    return message_content[start:end]


class LoadRulesPagesTest(SimpleTestCase):
    def test_a_missing_directory_has_no_pages(self):
        self.assertIsNone(load_rules_pages(Path("/nonexistent/rules")))

    def test_the_public_tree_is_read_page_by_page_in_path_order(self):
        pages = load_rules_pages(PUBLIC_RULES_DIR)
        assert pages is not None
        files = sorted(PUBLIC_RULES_DIR.rglob("*.md"))
        self.assertEqual(
            [(page.path, page.text) for page in pages],
            [
                (
                    path.relative_to(PUBLIC_RULES_DIR).as_posix(),
                    path.read_text(encoding="utf-8"),
                )
                for path in files
            ],
        )

    def test_rules_are_read_from_the_public_tree_alone(self):
        """No page a Game Master's canon holds reaches ``/rules``."""
        self.assertEqual(Path(settings.RULES_DIR), PUBLIC_RULES_DIR)
        pages = load_rules()
        assert pages is not None
        for rules_page in pages:
            located = (PUBLIC_RULES_DIR / rules_page.path).resolve()
            self.assertTrue(located.is_relative_to(PUBLIC_RULES_DIR.resolve()))
            self.assertFalse(located.is_relative_to(DM_RULES_DIR.resolve()))


class RankPagesTest(SimpleTestCase):
    def test_the_page_the_question_is_about_comes_first(self):
        for question, expected in (
            ("How does grappling work?", "combat/grappling.md"),
            ("how much mana does a spell take", "magic/casting.md"),
            ("Can I use a LONGSWORD two-handed?", "equipment/weapons.md"),
        ):
            with self.subTest(question=question):
                self.assertEqual(rank_pages(TREE, question)[0].path, expected)

    def test_a_question_the_rules_have_no_words_for_keeps_the_tree_order(self):
        self.assertEqual(rank_pages(TREE, "zzz qqq?"), TREE)

    def test_a_path_word_counts_as_the_page_s_own(self):
        tree = [page("a.md", "Alpha"), page("combat/turn-sequence.md", "Order")]
        self.assertEqual(rank_pages(tree, "the turn sequence")[0].path, tree[1].path)

    def test_a_score_is_okapi_bm25_with_its_usual_constants(self):
        """Worked by hand: k1 = 1.2, b = 0.75, a page's path words its own.

        "a.md" reads as five words, two of them "grappling"; "b.md" as three,
        none of them. The average page is four words long, and one page of
        two uses the word.
        """
        tree = [
            RulesPage(path="a.md", text="grappling grappling hold"),
            RulesPage(path="b.md", text="mana"),
        ]
        rarity = math.log(1 + (2 - 1 + 0.5) / (1 + 0.5))
        length_factor = 1.2 * (1 - 0.75 + 0.75 * 5 / 4)
        expected = rarity * 2 * (1.2 + 1) / (2 + length_factor)

        scores = page_scores(tree, "Grappling? grappling!")

        self.assertAlmostEqual(scores[0], expected, places=12)
        self.assertEqual(scores[1], 0.0)


class SelectRulesPagesTest(SimpleTestCase):
    def select(self, room_tokens: int, question: str = "How does grappling work?"):
        return select_rules_pages(
            TREE,
            question,
            room_tokens=room_tokens,
            message_for=build_rules_lookup_message,
        )

    def test_a_tree_that_fits_is_sent_whole_in_the_words_it_always_had(self):
        selection = self.select(room_tokens=1_000_000)

        self.assertEqual(selection, RulesSelection(sent=tuple(TREE), left_out=()))
        content = build_rules_lookup_message("Q?", selection)["content"]
        self.assertTrue(
            content.startswith(
                "I need a precise rules lookup. Here are the full rules for "
                "reference:\n\n--- characters/attributes.md ---\n"
            )
        )
        self.assertNotIn("Left out", content)
        self.assertNotIn(POINT_AT_LEFT_OUT_PAGES, content)

    def test_a_tree_too_big_sends_the_pages_that_bear_on_the_question(self):
        two_pages = estimate_message_tokens(
            build_rules_lookup_message(
                "How does grappling work?",
                RulesSelection(sent=tuple(TREE[:2]), left_out=tuple(TREE[2:])),
            )
        )

        selection = self.select(room_tokens=two_pages)

        self.assertIn(TREE[1], selection.sent)
        self.assertEqual(len(selection.sent), 2)
        self.assertEqual(
            {rules_page.path for rules_page in selection.sent + selection.left_out},
            {rules_page.path for rules_page in TREE},
        )

    def test_every_page_left_out_is_named_and_the_message_fits(self):
        room = 2500
        question = "How does grappling work?"
        selection = self.select(room_tokens=room, question=question)
        message = build_rules_lookup_message(question, selection)

        self.assertTrue(selection.left_out)
        self.assertLessEqual(estimate_message_tokens(message), room)
        for rules_page in selection.left_out:
            self.assertIn(rules_page.path, message["content"])
            self.assertNotIn(rules_page.text, message["content"])
        for rules_page in selection.sent:
            self.assertIn(rules_page.block, message["content"])
        self.assertIn("Left out for room", message["content"])
        self.assertIn(POINT_AT_LEFT_OUT_PAGES, message["content"])

    def test_what_fits_is_judged_with_the_left_out_pages_named(self):
        """Naming long paths costs room: a page that fits only if they were
        not named is left out too, so the message still fits."""
        relevant = RulesPage(
            path="combat/grappling.md", text="Grappling is a contest. " * 20
        )
        long_named = [
            RulesPage(path=f"appendix/{letter * 800}.md", text="Unrelated. " * 300)
            for letter in "xy"
        ]
        tree = [relevant, *long_named]
        with_names = estimate_message_tokens(
            build_rules_lookup_message(
                "grappling",
                RulesSelection(sent=(relevant,), left_out=tuple(long_named)),
            )
        )
        room = with_names - 1

        selection = select_rules_pages(
            tree, "grappling", room_tokens=room, message_for=build_rules_lookup_message
        )

        self.assertNotIn(relevant, selection.sent)
        self.assertLessEqual(
            estimate_message_tokens(build_rules_lookup_message("grappling", selection)),
            room,
        )

    def test_pages_are_sent_in_the_tree_s_order_whatever_their_rank(self):
        selection = self.select(room_tokens=3500, question="mana and grappling")
        sent = [TREE.index(rules_page) for rules_page in selection.sent]
        self.assertEqual(sent, sorted(sent))

    def test_a_page_too_long_for_what_is_left_gives_way_to_a_shorter_one(self):
        long_page = RulesPage(
            path="combat/grappling-at-length.md",
            text="Grappling. " + "Grappling holds. " * 2000,
        )
        tree = [*TREE, long_page]
        room = estimate_message_tokens(
            build_rules_lookup_message(
                "grappling",
                RulesSelection(sent=(TREE[1],), left_out=tuple(TREE[:1] + TREE[2:])),
            )
        ) + estimate_message_tokens({"content": TREE[0].block})
        selection = select_rules_pages(
            tree, "grappling", room_tokens=room, message_for=build_rules_lookup_message
        )

        self.assertIn(long_page, selection.left_out)
        self.assertIn(TREE[1], selection.sent)
        self.assertGreater(len(selection.sent), 1)


class RulesRoomTest(SimpleTestCase):
    def test_the_room_is_what_the_fold_leaves_less_the_narrate_words(self):
        usable = usable_budget(65_536)
        held = usable - rules_room(65_536) - NARRATE_WORDS_TOKENS
        self.assertGreaterEqual(held, usable * FOLD_AT_FRACTION)
        self.assertLess(held, usable * FOLD_AT_FRACTION + 1)

    def test_a_history_never_folded_leaves_what_the_window_has_left(self):
        num_ctx = 65_536
        usable = usable_budget(num_ctx)
        short = [{"role": "user", "content": "Hello."}]
        long_text = "x" * 4 * (usable - rules_room(num_ctx) // 2)
        long = [{"role": "user", "content": long_text}]
        full = [{"role": "user", "content": "x" * 4 * usable}]

        self.assertEqual(unfolded_rules_room(num_ctx, short), rules_room(num_ctx))
        self.assertEqual(
            unfolded_rules_room(num_ctx, long), usable - history_tokens(long)
        )
        self.assertLess(unfolded_rules_room(num_ctx, long), rules_room(num_ctx))
        self.assertEqual(unfolded_rules_room(num_ctx, full), 0)

    def test_the_narrate_words_fit_their_share(self):
        """The narrate call's own words, with the longest sentences it adds."""
        for mode in (MODE_PLAY, MODE_AIDE):
            for is_game_master in (True, False):
                policy = TurnPolicy.for_turn(mode, is_game_master=is_game_master)
                with self.subTest(mode=mode, is_game_master=is_game_master):
                    words = narrate_message("", [], "", policy, has_rulings=True)
                    self.assertLessEqual(
                        estimate_message_tokens(words), NARRATE_WORDS_TOKENS
                    )


class RulesTurnTest(BaseTestCase):
    """Through the view, against the real public rules tree."""

    QUESTION = "How does grappling work when the other fighter is armed?"

    def setUp(self):
        super().setUp()
        self.user = self.create_user()
        self.login_as(self.user)

    def ask(self, session_id: int | None = None) -> list[dict[str, str]]:
        replies = gm_replies("Grappling is a contest.")
        with patch("gm.turn_engine.model.ollama_client.stream_chat", replies):
            body: dict[str, object] = {"command": "rules", "message": self.QUESTION}
            if session_id is not None:
                body["session_id"] = session_id
            response = self.client.post(
                STREAM_URL, json.dumps(body), content_type="application/json"
            )
            raw = b"".join(response.streaming_content).decode()
        self.assertNotIn('"error"', raw)
        return replies.calls[-1]

    def session_at_the_fold(self) -> GMSession:
        """A session whose history is just short of being folded."""
        session = GMSession.objects.create(user=self.user, name="Long table")
        system = get_system_message(self.user, session.mode)
        target = int(usable_budget(settings.GM_NUM_CTX) * FOLD_AT_FRACTION)
        target -= state_block_tokens(session) + estimate_message_tokens(
            {"content": f"/rules {self.QUESTION}"}
        )
        pairs = 40
        each = (target - history_tokens([system])) // (2 * pairs)
        words = "The party walks on through the long grey hills. "
        text = (words * (each * 4 // len(words) + 1))[: (each - 4) * 4]
        history = [system]
        for _turn in range(pairs):
            history.append({"role": "user", "content": text})
            history.append({"role": "assistant", "content": text})
        session.history = history
        session.save()
        self.assertLessEqual(
            history_tokens(history) + state_block_tokens(session), target
        )
        self.assertGreater(history_tokens(history), target - 2 * pairs)
        return session

    def test_the_whole_tree_no_longer_fits_so_the_test_means_something(self):
        pages = load_rules()
        assert pages is not None
        whole = build_rules_lookup_message(
            self.QUESTION, RulesSelection(sent=tuple(pages), left_out=())
        )
        self.assertGreater(
            estimate_message_tokens(whole), rules_room(settings.GM_NUM_CTX)
        )

    def test_the_same_pages_go_late_in_a_long_session_as_in_a_new_one(self):
        fresh = self.ask()
        late = self.ask(self.session_at_the_fold().pk)

        sent_fresh = lookup_in(fresh[-1]["content"], self.QUESTION)
        self.assertEqual(lookup_in(late[-1]["content"], self.QUESTION), sent_fresh)
        self.assertEqual(
            sent_fresh,
            rules_lookup_message(
                self.QUESTION,
                load_rules() or [],
                room_tokens=rules_room(settings.GM_NUM_CTX),
            )["content"],
        )
        # Pages were left out, and the model is told which.
        self.assertIn("Left out for room", sent_fresh)
        named = re.search(
            r"Left out for room, so not in front of you: ([^\n]*)\.", sent_fresh
        )
        assert named is not None
        self.assertTrue(named.group(1))

    def test_late_in_a_long_session_the_turn_still_fits_the_window(self):
        late = self.ask(self.session_at_the_fold().pk)

        self.assertLessEqual(history_tokens(late), usable_budget(settings.GM_NUM_CTX))
