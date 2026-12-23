"""Words the pages show, read from TOML files at startup (issues #77, #37, #97).

The house rule of 2026-10-17: a sentence a player reads, and that someone may
want to change, is configuration with its default in the repo, not a literal
in code. Each app that has such sentences keeps them in its own file under
``config/`` -- ``battle-rulings.toml``, ``battle-refusals.toml``,
``gm-refusals.toml`` -- which Spencer edits with no Python, and settings.py
reads each once at startup through :func:`load_wording`. A missing or unknown
key, a value that is not text, and a ``{name}`` a sentence may not use all stop
the server then, not in front of a player.

A file is described by a frozen dataclass whose fields are its tables, each
table a frozen dataclass whose fields are its keys, so code and templates read
a sentence as an attribute and no key is spelled twice. A key's field is made
with :func:`sentence`, which names the ``{placeholders}`` that sentence may use;
a sentence may leave any of them out, except the names a field requires (each carries another sentence).
A key made with :func:`sentences` is a TOML table of its own, a sentence per
key under the same rules, for words keyed by something the code names rather
than by a field: the battle log's line for each option an engine can choose
(tarmar-studio #205), keyed by the option's name. A key made with
:func:`phrase_lists` is a table too, a list of phrases per key, for the words
code looks for in a line it did not write (the Classic log's outcomes,
tarmar-studio #371).

settings.py imports this module while it is still loading, so nothing here
reads the settings.
"""

from __future__ import annotations

import re
import string
import tomllib
from collections.abc import Iterable
from dataclasses import Field, field, fields
from pathlib import Path
from typing import Any, get_type_hints

from django.core.exceptions import ImproperlyConfigured
from django.utils.html import escape, format_html
from django.utils.safestring import SafeString

from common.message_templates import MessageTemplateError, require_bare_fields
from common.role_names import (
    ROLE_PLACEHOLDERS,
    RoleNames,
    role_names,
    role_placeholders,
)

#: The field metadata key naming the placeholders a sentence may use.
PLACEHOLDERS = "placeholders"

#: The field metadata key naming the placeholders a sentence must use (#90):
#: those whose loss would drop a whole line, a cost or a ruling the sentence
#: carries ({line}, {cost}, {past}, {odds} and their kin). A name whose loss
#: drops only a detail ({move} in no_nearer and ends_from, {average},
#: {weapon}, {grapple}, {aimed}, {name}) stays optional, as every other
#: placeholder is.
REQUIRED = "required"

#: The field metadata key marking a key whose value is a table of sentences
#: (:func:`sentences`) rather than one sentence.
SENTENCE_TABLE = "sentence_table"

#: The field metadata key marking a key whose value is a table of lists of
#: phrases (:func:`phrase_lists`), and naming the keys that table holds.
PHRASE_TABLE = "phrase_table"


def _declared(placeholders: tuple[str, ...]) -> frozenset[str]:
    """``placeholders`` as a field declares them, none named like a role.

    Raises:
        ValueError: One shares a role placeholder's name. The loader fills
            every role placeholder itself (#321), so a caller's value under
            that name would be overwritten without a word.
    """
    clash = sorted(frozenset(placeholders) & frozenset(ROLE_PLACEHOLDERS))
    if clash:
        raise ValueError(
            f"{clash} are role placeholders, which the loader fills; "
            "declare the sentence's own names only"
        )
    return frozenset(placeholders)


def sentence(*placeholders: str, required: tuple[str, ...] = ()) -> Any:
    """A wording field whose sentence may use ``placeholders``.

    Args:
        *placeholders: The ``{names}`` the sentence may fill.
        required: The names among them the sentence must use, because each
            carries another sentence, a cost or a ruling (#90).

    Returns:
        A dataclass field carrying both sets in its metadata.

    Raises:
        ValueError: A placeholder is named like a role (:func:`_declared`).
    """
    return field(
        metadata={
            PLACEHOLDERS: _declared(placeholders),
            REQUIRED: frozenset(required),
        }
    )


def sentences(*placeholders: str, required: tuple[str, ...] = ()) -> Any:
    """A wording field holding a table of sentences, each like :func:`sentence`.

    The TOML value is a table whose keys the code chooses (an engine option's
    name, say) and whose values are sentences that may use ``placeholders``
    and must use ``required``. Which keys the table must hold is the caller's
    to check against its own source of them, in a test: the loader cannot
    import every such source while the settings load.

    Args:
        *placeholders: The ``{names}`` each sentence may fill.
        required: The names among them each sentence must use.

    Returns:
        A dataclass field carrying both sets, marked as a table.

    Raises:
        ValueError: A placeholder is named like a role (:func:`_declared`).
    """
    return field(
        metadata={
            PLACEHOLDERS: _declared(placeholders),
            REQUIRED: frozenset(required),
            SENTENCE_TABLE: True,
        }
    )


def phrase_lists(*keys: str) -> Any:
    """A wording field holding a table of phrase lists.

    The TOML value is a table whose values are each a list of phrases, in the
    order they are to be tried, with no placeholders. Code looks a list up by
    what it read elsewhere, and a list it does not find says nothing, so a
    mistyped key would go unseen: the table must hold exactly ``keys``.

    Args:
        *keys: The keys the table holds, each once.

    Returns:
        A dataclass field marked as a table of phrase lists, with its keys.
    """
    return field(metadata={PHRASE_TABLE: frozenset(keys)})


def _check_phrases(where: str, key: str, value: Any) -> None:
    """Refuse ``value`` unless it is a list of phrases, none given twice."""
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(phrase, str) and phrase.strip() for phrase in value)
    ):
        raise ImproperlyConfigured(f"{where} {key} is not a list of phrases")
    if len(set(value)) != len(value):
        raise ImproperlyConfigured(f"{where} {key} gives a phrase twice")


def _check_keys(where: str, held: Iterable[str], known: Iterable[str]) -> None:
    """Refuse a table unless the keys it holds are the known ones."""
    unknown = sorted(set(held) - set(known))
    missing = sorted(set(known) - set(held))
    if unknown or missing:
        raise ImproperlyConfigured(
            f"{where}: unknown keys {unknown}, missing keys {missing}"
        )


def _with_roles(value: str, roles: dict[str, str], formatted: bool) -> str:
    """``value`` with each role placeholder filled and its other ``{names}``
    left for the code that fills them (tarmar-studio #321).

    A role name holds no brace (``common.role_names`` refuses one), so what
    goes in is printed as it stands.

    Args:
        value: A checked sentence, every field of it a bare name.
        roles: Each role placeholder with the name it stands for.
        formatted: Whether code formats the sentence (its field allows
            placeholders), so a literal brace stays doubled for that.

    Returns:
        The sentence as the code reads it.
    """
    parts: list[str] = []
    for literal, field_name, _spec, _conversion in string.Formatter().parse(value):
        parts.append(
            literal.replace("{", "{{").replace("}", "}}") if formatted else literal
        )
        if field_name is not None:
            parts.append(roles.get(field_name, f"{{{field_name}}}"))
    return "".join(parts)


def _table(where: str, raw: Any, words_type: type, roles: dict[str, str]) -> Any:
    """One table of a file as its dataclass, its role placeholders filled
    with ``roles``, or ``ImproperlyConfigured``."""
    if not isinstance(raw, dict):
        raise ImproperlyConfigured(f"{where} is missing or is not a table")
    known = {word_field.name: word_field for word_field in fields(words_type)}
    _check_keys(where, raw, known)
    filled = dict(raw)
    for key, word_field in known.items():
        value = raw[key]
        if PHRASE_TABLE in word_field.metadata:
            if not isinstance(value, dict):
                raise ImproperlyConfigured(
                    f"{where} {key} is not a table of phrase lists"
                )
            _check_keys(f"{where} {key}", value, word_field.metadata[PHRASE_TABLE])
            for entry, phrases in value.items():
                _check_phrases(where, f"{key}.{entry}", phrases)
            continue
        formatted = bool(word_field.metadata[PLACEHOLDERS])
        if not word_field.metadata.get(SENTENCE_TABLE):
            _check_sentence(where, key, value, word_field)
            filled[key] = _with_roles(value, roles, formatted)
            continue
        if not isinstance(value, dict) or not value:
            raise ImproperlyConfigured(f"{where} {key} is not a table of sentences")
        for entry, text in value.items():
            _check_sentence(where, f"{key}.{entry}", text, word_field)
        filled[key] = {
            entry: _with_roles(text, roles, formatted) for entry, text in value.items()
        }
    return words_type(**filled)


def _check_sentence(where: str, key: str, value: Any, word_field: Field) -> None:
    """Refuse ``value`` unless it is a sentence ``word_field`` allows."""
    if not isinstance(value, str) or not value.strip():
        raise ImproperlyConfigured(f"{where} {key} is not a sentence")
    declared = word_field.metadata[PLACEHOLDERS]
    # Any sentence may name a role: the loader fills those itself (#321).
    allowed = declared | frozenset(ROLE_PLACEHOLDERS)
    # A trial fill with every name the sentence may use catches what a
    # player would otherwise meet: a name it may not use, a stray or
    # unbalanced brace, a positional {} or a nested {name:{spec}}.
    try:
        value.format(**dict.fromkeys(allowed, ""))
    except (KeyError, IndexError, ValueError, AttributeError) as error:
        raise ImproperlyConfigured(
            f"{where} {key} cannot be filled ({error!r}); it may use only "
            f"{sorted(allowed)}"
        ) from error
    # An empty trial value fills shapes the real ones break on, and the
    # page fills some of these itself (#94): each field is a bare name.
    try:
        require_bare_fields(f"{where} {key}", value)
    except MessageTemplateError as error:
        raise ImproperlyConfigured(str(error)) from error
    used = {
        field_name
        for _text, field_name, _spec, _conversion in string.Formatter().parse(value)
    }
    dropped = sorted(word_field.metadata[REQUIRED] - used)
    if dropped:
        raise ImproperlyConfigured(
            f"{where} {key} must use {dropped}: each carries another sentence"
        )
    # A sentence with no placeholders of its own is sent as it is, never
    # formatted, so a doubled brace would reach the reader doubled.
    if not declared and ("{{" in value or "}}" in value):
        raise ImproperlyConfigured(
            f"{where} {key} takes no placeholders, so it cannot write a "
            f"doubled brace; write a single brace"
        )


def load_wording[Wording](
    path: Path,
    wording_type: type[Wording],
    setting: str,
    names: RoleNames | None = None,
) -> Wording:
    """A wording file's sentences, read from ``path``, checked, and with their
    role names filled.

    Any sentence may name a role by a placeholder of
    :data:`common.role_names.ROLE_PLACEHOLDERS` (``{game_master}``,
    ``{game_masters}``, ``{dm}``, ``{ai_game_master}``), and none spells one
    (tarmar-studio #321): the loader fills each with the configured name, so a
    rename in ``config/role-names.toml`` reaches every sentence, and leaves
    every other ``{name}`` for the code that fills it. settings.py checks the
    role names before it loads any wording file.

    Args:
        path: The TOML file.
        wording_type: The dataclass describing the file, one field per table.
        setting: The setting that names the file, quoted in every refusal so
            whoever reads the startup error knows which file to open.
        names: The role names to fill; the configured ones when omitted.

    Returns:
        The words, one dataclass per table.

    Raises:
        ImproperlyConfigured: The file cannot be read or is not TOML; a table
            is missing or unknown, or has an unknown or a missing key; a value
            is not text; or a sentence uses a ``{name}`` it may not.
    """
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ImproperlyConfigured(
            f"{setting} {path} cannot be read ({error}); the pages need their "
            "words from it (issues #37, #97)."
        ) from error
    tables = get_type_hints(wording_type)
    unknown = sorted(set(raw) - set(tables))
    if unknown:
        raise ImproperlyConfigured(f"{setting} {path}: unknown tables {unknown}")
    roles = role_placeholders(role_names() if names is None else names)
    return wording_type(
        **{
            name: _table(f"{setting} {path} [{name}]", raw.get(name), words_type, roles)
            for name, words_type in tables.items()
        }
    )


def sentence_pattern(sentence: str) -> re.Pattern[str]:
    """A pattern that finds ``sentence`` in a line once its names are filled.

    For a check that reads a configured phrase off a line it was filled into
    (the behaviour check looking for a Game Master's marks on a player's roll),
    where the line holds the values, not the ``{names}``.

    Args:
        sentence: A configured sentence, e.g. ``"{dice} stated by a Game Master"``.

    Returns:
        A pattern in which each ``{name}`` matches any text.
    """
    return re.compile(
        "".join(
            re.escape(literal) + (".+?" if field_name is not None else "")
            for literal, field_name, _spec, _conversion in string.Formatter().parse(
                sentence
            )
        )
    )


#: What a link drawn by :func:`link_markup` may open: a path of this site, a
#: web page, or a letter. Anything else, ``javascript:`` above all, is refused.
#: A path is one slash with neither a slash nor a backslash after it: a
#: browser reads ``//host`` and ``/\\host`` alike as another site.
_LINK_ADDRESS = re.compile(r"/(?![/\\])|https?://|mailto:", re.IGNORECASE)

#: A control character anywhere in an address. A browser drops a tab or a
#: line break from an address before reading it, so ``/<tab>/host`` is
#: ``//host`` to it and would pass the check above as a path.
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")


def link_markup(address: str, text: str, element_id: str = "") -> SafeString:
    """A link, for a place :func:`fill_with_markup` fills.

    Args:
        address: What the link opens, written into ``href`` escaped: a path
            of this site, an ``http(s)`` address or a ``mailto:``.
        text: What the link says, escaped.
        element_id: The link's ``id``, escaped, when a page's script or
            test finds it by one; none when empty.

    Returns:
        The ``<a>`` element, safe to print as it is.

    Raises:
        ValueError: ``address`` is none of the three, or holds a control
            character, so the link would run a script or open something a
            page has no business linking.
    """
    if _CONTROL_CHARACTER.search(address) or not _LINK_ADDRESS.match(address):
        raise ValueError(
            f"link_markup links to a path of this site, an http(s) address "
            f"or a mailto:, not {address!r}"
        )
    if element_id:
        return format_html('<a href="{}" id="{}">{}</a>', address, element_id, text)
    return format_html('<a href="{}">{}</a>', address, text)


def fill_with_markup(sentence: str, **markup: str) -> SafeString:
    """A configured sentence as HTML, with markup where its ``{names}`` stand.

    For a sentence one of whose names is drawn as a link: the door's line
    naming where to write (issue #312), the home page's line about the menu.
    The sentence is escaped before anything goes in, so whatever the file
    says reaches the page as text and only what the caller built is markup.
    A role the sentence names was filled as the file loaded
    (:func:`load_wording`), so a caller passes only the sentence's other
    names.

    Args:
        sentence: The configured sentence, with its ``{names}``.
        **markup: What stands for each name: a ``SafeString`` is printed as it
            is, and plain text is escaped.

    Returns:
        The filled sentence, safe to print as it is.
    """
    return format_html(str(escape(sentence)), **markup)


def counted(one: str, many: str, count: int) -> str:
    """The sentence that counts ``count`` of a thing, filled.

    A wording file says a count twice, so each reads as a sentence: once for
    exactly one (``party_members_one``) and once for any other number
    (``party_members``).

    Args:
        one: The sentence for exactly one. It may use ``{count}``.
        many: The sentence for any other number, none included.
        count: How many there are.

    Returns:
        The sentence chosen, with ``{count}`` filled.
    """
    return (one if count == 1 else many).format(count=count)


def fixed_wording[Wording](wording_type: type[Wording]) -> Wording:
    """Every sentence of ``wording_type`` as ``"<table>.<key> {name} ..."``.

    For tests: a shipped wording file is Spencer's to edit, so no test pins its
    sentences. A test runs under these words instead, in which each sentence
    is distinct and carries every ``{name}`` it may use, so the test still
    proves which sentence was chosen and what filled it (the gate hints'
    pattern, #77).

    Args:
        wording_type: The dataclass describing a wording file.

    Returns:
        An instance of it holding the fixed words.
    """
    tables = {}
    for table, words_type in get_type_hints(wording_type).items():
        tables[table] = words_type(
            **{
                word_field.name: (
                    # A table's keys are known only to its caller, so it
                    # comes back empty; a test that needs entries fills them
                    # (a sentence's with :func:`fixed_sentence`).
                    {}
                    if word_field.metadata.get(SENTENCE_TABLE)
                    or PHRASE_TABLE in word_field.metadata
                    else fixed_sentence(
                        f"{table}.{word_field.name}",
                        word_field.metadata[PLACEHOLDERS],
                    )
                )
                for word_field in fields(words_type)
            }
        )
    return wording_type(**tables)


def fixed_sentence(label: str, placeholders: Iterable[str]) -> str:
    """``label`` followed by each ``{name}`` in ``placeholders``, for tests.

    Args:
        label: What the sentence is, ``"<table>.<key>"`` or deeper.
        placeholders: The names it carries; a field's are its
            ``metadata[PLACEHOLDERS]``.

    Returns:
        The fixed sentence, as :func:`fixed_wording` writes each one.
    """
    return " ".join(
        [label, *(f"{{{placeholder}}}" for placeholder in sorted(placeholders))]
    )
