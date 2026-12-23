"""The public rules pages a ``/rules`` question is sent with (issue #374).

``/rules`` used to paste every page of the public rules tree into the turn,
about 135,000 characters by now, whatever the session's length. A session's
history may grow to :data:`gm.summary.FOLD_AT_FRACTION` of the window before
it is folded, and late in a long session the whole tree no longer fit beside
it: the context guard dropped the session's canon excerpts and then sent the
turn over the window, for the model server to truncate.

So a question is sent with as many pages as fit in the room the fold always
leaves, the ones that bear most on it first. That room depends on the window
alone, never on how long the session has run, so a question is answered from
the same pages on its first turn and its hundredth. A tree that fits is sent
whole, as before. When pages are left out, the message names every one of
them, and tells the model to point at them rather than guess.

Only the pages under the rules directory are read, the public rules tree by
default (``settings.RULES_DIR``); nothing here reads the canon or the index.

Pages are ranked by Okapi BM25 over their words, with no model call: the
command answers the same whether or not the embedder is up, and the offline
CLI ranks exactly as the web does. Django-free, like :mod:`gm.engine`, for
that CLI.
"""

import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .retrieval import ChatMessage, estimate_message_tokens
from .summary import FOLD_AT_FRACTION, history_tokens, usable_budget

#: Room kept in the turn's last message for the words the narrate call puts
#: around the question (``gm.turn_engine.messages.narrate_message``: the
#: results line, the instruction, the rulings sentence and the manner). The
#: state block it carries is counted by the fold, so it is not counted here;
#: a test holds this above what those words cost.
NARRATE_WORDS_TOKENS = 512

# Okapi BM25's usual constants: how fast a word's repeats stop adding to a
# page's score, and how much a long page is discounted for its length.
BM25_TERM_SATURATION = 1.2
BM25_LENGTH_WEIGHT = 0.75

_WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True)
class RulesPage:
    """One markdown page of the rules tree.

    Attributes:
        path: Its path under the rules directory, with ``/`` between parts.
        text: Its markdown.
    """

    path: str
    text: str

    @property
    def block(self) -> str:
        """The page as the model reads it, under a line naming its path."""
        return f"--- {self.path} ---\n{self.text}"


@dataclass(frozen=True)
class RulesSelection:
    """The pages a question is sent with, and the ones left out for room.

    Both are in the tree's own order.
    """

    sent: tuple[RulesPage, ...]
    left_out: tuple[RulesPage, ...]


def load_rules_pages(rules_dir: Path) -> list[RulesPage] | None:
    """Every markdown page under ``rules_dir``, in sorted path order.

    Shared by the web GM (``gm.services.load_rules``, from
    ``settings.RULES_DIR``) and the offline CLI (``cli/gm.py``, from
    ``gm.engine.DEFAULT_RULES_DIR``), so the two read the tree one way.

    Returns:
        The pages, or ``None`` when the directory is missing or holds no
        markdown.
    """
    if not rules_dir.exists():
        return None
    pages = [
        RulesPage(
            path=path.relative_to(rules_dir).as_posix(),
            text=path.read_text(encoding="utf-8"),
        )
        for path in sorted(rules_dir.rglob("*.md"))
    ]
    return pages or None


def rules_room(num_ctx: int) -> int:
    """The tokens a ``/rules`` message may take in a ``num_ctx`` window.

    What the fold always leaves free in the window, less the reply's reserve
    (:func:`gm.summary.usable_budget`), and less
    :data:`NARRATE_WORDS_TOKENS` for the rest of the turn's last message.
    """
    usable = usable_budget(num_ctx)
    return usable - math.ceil(usable * FOLD_AT_FRACTION) - NARRATE_WORDS_TOKENS


def unfolded_rules_room(num_ctx: int, history: Sequence[ChatMessage]) -> int:
    """The tokens a ``/rules`` message may take beside a history never folded.

    The offline CLI keeps no summary, so nothing holds its history to the
    fold's share of the window, and it keeps each ``/rules`` message it sends.
    So its room is what the window still leaves beside ``history``, never
    more than :func:`rules_room`, so a short session is answered from the
    pages the web would send, and never less than none: a full window sends
    no page, only the names of them all.

    Args:
        num_ctx: The model's context window in tokens.
        history: The messages the question is sent after, as they go on the
            wire (:func:`gm.retrieval.model_messages`).
    """
    left = usable_budget(num_ctx) - history_tokens(history)
    return max(0, min(rules_room(num_ctx), left))


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def rank_pages(pages: Sequence[RulesPage], question: str) -> list[RulesPage]:
    """``pages`` with the ones that bear most on ``question`` first.

    Scored by Okapi BM25 over each page's words and the words of its path. A
    word every page uses counts for next to nothing, so no list of common
    words is needed. Pages that score the same keep the tree's order, so a
    question none of whose words the rules use gets the tree from the top.

    Args:
        pages: The tree's pages, in its order.
        question: What was asked.

    Returns:
        The same pages, best first.
    """
    scores = page_scores(pages, question)
    order = sorted(range(len(pages)), key=scores.__getitem__, reverse=True)
    return [pages[index] for index in order]


def page_scores(pages: Sequence[RulesPage], question: str) -> list[float]:
    """Each page's Okapi BM25 score for ``question``, in the pages' order.

    Args:
        pages: The tree's pages.
        question: What was asked; each distinct word of it counts once.
    """
    counted = [Counter(_words(f"{page.path}\n{page.text}")) for page in pages]
    lengths = [sum(counts.values()) for counts in counted]
    average_length = sum(lengths) / len(lengths) if lengths else 0.0
    asked = set(_words(question))
    pages_using = {
        word: sum(1 for counts in counted if word in counts) for word in asked
    }

    def score(index: int) -> float:
        counts = counted[index]
        length_factor = BM25_TERM_SATURATION * (
            1
            - BM25_LENGTH_WEIGHT
            + BM25_LENGTH_WEIGHT * lengths[index] / (average_length or 1.0)
        )
        total = 0.0
        for word in asked:
            repeats = counts.get(word, 0)
            if not repeats:
                continue
            rarity = math.log(
                1 + (len(pages) - pages_using[word] + 0.5) / (pages_using[word] + 0.5)
            )
            total += (
                rarity
                * repeats
                * (BM25_TERM_SATURATION + 1)
                / (repeats + length_factor)
            )
        return total

    return [score(index) for index in range(len(pages))]


#: Builds the message a question is sent as with a selection of pages.
type MessageFor = Callable[[str, RulesSelection], dict[str, str]]


def _selection(
    pages: Sequence[RulesPage], chosen: Sequence[RulesPage]
) -> RulesSelection:
    """``chosen`` as sent, and the rest of ``pages`` as left out, in tree order."""
    sent = {page.path for page in chosen}
    return RulesSelection(
        sent=tuple(page for page in pages if page.path in sent),
        left_out=tuple(page for page in pages if page.path not in sent),
    )


def select_rules_pages(
    pages: Sequence[RulesPage],
    question: str,
    *,
    room_tokens: int,
    message_for: MessageFor,
) -> RulesSelection:
    """The pages to send ``question`` with, within ``room_tokens``.

    The whole tree when its message fits. Otherwise pages are taken best
    first (:func:`rank_pages`), each kept only if the message, with the pages
    still left out named in it, still fits; a page too long for what is left
    is passed over for a shorter one further down.

    Args:
        pages: The tree's pages, in its order.
        question: What was asked.
        room_tokens: The most the message may cost, by
            :func:`gm.retrieval.estimate_message_tokens`; see
            :func:`rules_room` and :func:`unfolded_rules_room`.
        message_for: Builds the message for a selection, so the cost that is
            checked is the cost of exactly what is sent.

    Returns:
        What is sent and what is left out, each in the tree's order.
    """

    def fits(chosen: Sequence[RulesPage]) -> bool:
        message = message_for(question, _selection(pages, chosen))
        return estimate_message_tokens(message) <= room_tokens

    if fits(pages):
        return _selection(pages, pages)
    chosen: list[RulesPage] = []
    for page in rank_pages(pages, question):
        if fits([*chosen, page]):
            chosen.append(page)
    return _selection(pages, chosen)
