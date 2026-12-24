"""Loader for ``config/gm-open-choices.toml`` (issues #342, #372, #341).

The file holds the line a play turn's reply gains after its numbered choices,
saying they are not the only things a player may do, and the phrases that
already say so. settings.py reads it once at startup into
``settings.GM_OPEN_CHOICES``. Three readers share it, so they agree on what
"the choices are open" looks like:

* ``gm.turn_engine.narration.with_open_choices`` adds the line unless the
  reply already says it;
* the chat page (``static/js/chat.js``, through the page's ``chat_config``)
  still offers the choices as buttons when only such lines follow them;
* the behaviour check (``scripts/gm_behaviour_check.closing_choices``) counts
  a list as the reply's close on the same terms, through the server's own
  reading of a closing list (issue #357).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

LINE_KEY = "line"
ALREADY_SAID_KEY = "already_said"

#: The bold, italic and code markers dropped before the words are matched, as
#: the chat page's ``saysChoicesAreOpen`` drops them: "**any** other action"
#: says it too.
_EMPHASIS = re.compile(r"\*|__|`")


def plain_words(text: str) -> str:
    """``text`` as the phrases are matched: no markers, lowercase, trimmed."""
    return _EMPHASIS.sub("", text).strip().lower()


@dataclass(frozen=True)
class OpenChoices:
    """The loaded words.

    Attributes:
        line: The line the server adds after the choices, as written.
        phrases: What says the choices are open, as matched: the line itself,
            so a reply the server has given it is never given it again however
            it is worded, then the configured phrases. The chat page is sent
            these same strings.
    """

    line: str
    phrases: tuple[str, ...]

    def says_choices_are_open(self, text: str) -> bool:
        """Whether ``text`` says the choices are not the only ones.

        Case and bold, italic or code markers are ignored, as the chat page's
        ``saysChoicesAreOpen`` ignores them.

        Args:
            text: A reply, or one line of it.

        Returns:
            True when the text holds one of the phrases.
        """
        plain = plain_words(text)
        return any(phrase in plain for phrase in self.phrases)


def load_open_choices(path: Path) -> OpenChoices:
    """Read the open-choices words from ``path``.

    Args:
        path: The TOML file, normally ``config/gm-open-choices.toml``.

    Returns:
        The words.

    Raises:
        ImproperlyConfigured: The file cannot be read or parsed; the line is
            missing, empty or more than one line; or the phrases are not a
            list of one or more non-empty phrases.
    """
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ImproperlyConfigured(
            f"{path} cannot be read as the open-choices words ({error}); issue #341."
        ) from error
    line = document.get(LINE_KEY)
    # One line: the chat page reads a reply a line at a time from its end,
    # so a line that broke in two would hide the choices above it (#341).
    if (
        not isinstance(line, str)
        or not plain_words(line)
        or len(line.strip().splitlines()) > 1
    ):
        raise ImproperlyConfigured(
            f"{path}: {LINE_KEY} must be one non-empty line of text (issue #341)."
        )
    already_said = document.get(ALREADY_SAID_KEY)
    if (
        not isinstance(already_said, list)
        or not already_said
        or any(
            not isinstance(phrase, str) or not plain_words(phrase)
            for phrase in already_said
        )
    ):
        raise ImproperlyConfigured(
            f"{path}: {ALREADY_SAID_KEY} must be a list of one or more phrases "
            "(issue #341)."
        )
    return OpenChoices(
        line=line.strip(),
        phrases=(plain_words(line), *(plain_words(phrase) for phrase in already_said)),
    )


def open_choices() -> OpenChoices:
    """The loaded words (``settings.GM_OPEN_CHOICES``)."""
    return settings.GM_OPEN_CHOICES
