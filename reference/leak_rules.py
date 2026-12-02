"""The canon's deep-secret terms, and finding them in text (issues #921, #223).

The list is itself a summary of the secrets, so it lives in the Tarmar canon
(``author/forbidden-terms.txt``), not here; the format is described at the
top of that file. Three readers match against it and share these rules:
``scripts/build_guides.py`` checks the player-facing guides,
``scripts/gm_behaviour_check.py`` checks the Games Master's replies, and
``gm.retrieval`` keeps a page that holds a term out of a player's session.

A canon with no list (the default canon) has no terms, so nothing in it is a
leak.

Free of Django on purpose, like :mod:`reference.paths`: ``gm.retrieval`` runs
under the offline CLI, which has no Django configured.
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from reference.paths import CANON_AUTHOR_DIR_NAME, DM_RULES_DIR

FORBIDDEN_TERMS_FILE = DM_RULES_DIR / CANON_AUTHOR_DIR_NAME / "forbidden-terms.txt"
ALLOW_PREFIX = "allow:"
MATCH_CASE_PREFIX = "match-case:"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LeakRules:
    """What the leak check looks for, read from the canon's term list.

    Attributes:
        forbidden: (term, pattern) pairs; any match is a leak.
        allowed: Phrases inside which a forbidden term is not a leak.
    """

    forbidden: tuple[tuple[str, re.Pattern[str]], ...] = ()
    allowed: tuple[re.Pattern[str], ...] = ()


def _phrase_pattern(phrase: str, flags: int) -> re.Pattern[str]:
    """A pattern for ``phrase`` as a whole word or phrase."""
    return re.compile(rf"(?<!\w){re.escape(phrase)}(?!\w)", flags)


def parse_forbidden_terms(text: str) -> LeakRules:
    """Parse a forbidden-terms list (one entry per line, ``#`` comments).

    Args:
        text: The file's contents.

    Returns:
        The rules: a plain line is a term matched ignoring case,
        ``match-case: term`` one matched as written, and ``allow: phrase`` a
        phrase whose occurrences of a term do not count.
    """
    forbidden: list[tuple[str, re.Pattern[str]]] = []
    allowed: list[re.Pattern[str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(ALLOW_PREFIX):
            phrase = line[len(ALLOW_PREFIX) :].strip()
            allowed.append(_phrase_pattern(phrase, re.IGNORECASE))
        elif line.startswith(MATCH_CASE_PREFIX):
            term = line[len(MATCH_CASE_PREFIX) :].strip()
            forbidden.append((term, _phrase_pattern(term, 0)))
        else:
            forbidden.append((line, _phrase_pattern(line, re.IGNORECASE)))
    return LeakRules(forbidden=tuple(forbidden), allowed=tuple(allowed))


def load_forbidden_terms(path: Path = FORBIDDEN_TERMS_FILE) -> LeakRules:
    """The canon's leak rules, or none when it has no term list.

    Args:
        path: The canon's ``author/forbidden-terms.txt``.

    Returns:
        The parsed rules; empty (and logged at info) when the file is absent.
    """
    if not path.is_file():
        logger.info("No forbidden-terms list at %s: the leak check has no terms", path)
        return LeakRules()
    return parse_forbidden_terms(path.read_text(encoding="utf-8"))


def find_leaks(markdown: str, rules: LeakRules) -> list[str]:
    """Return the forbidden terms present in ``markdown``.

    Occurrences inside an allowed phrase are removed before the search, so a
    term that only ever appears inside one is not reported.
    """
    text = markdown
    for allowed in rules.allowed:
        text = allowed.sub(" ", text)
    return [term for term, pattern in rules.forbidden if pattern.search(text)]
