"""The names of the two roles at a Tarmar table, read from configuration (#198).

Spencer's decision of 2026-12-02: the person running the table is the Game
Master, informally the DM, and the AI is the same name with an ``AI-`` prefix
(AI-Game Master, AI-DM), so a newcomer can always tell the person from the AI.
Formal names go in headings and explanations, informal ones in compact labels.

The names are declared once, in ``config/role-names.toml`` (or the file
``ROLE_NAMES_FILE`` names). :func:`role_names` reads it once per process;
settings.py holds the result as ``settings.ROLE_NAMES``, which templates read
through the builtin ``{% role_name %}`` tag (``common.templatetags.role_names``)
and scripts through api.js's ``roleName`` from the ``role-names`` block
base.html writes; Python reads it through :mod:`common.roles`. No page spells
a role name itself.

Nothing here imports Django: ``gm.engine``'s import chain, which the terminal
CLI runs without the site's settings, reaches sentences that name a role
(``characters.help_text``, ``characters.dice``). So the file is checked here
rather than by :func:`common.wording.load_wording`, with the same checks, and
a bad file raises :class:`RoleNamesError`, which settings.py turns into
``ImproperlyConfigured`` at startup.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from functools import cache
from pathlib import Path

#: The repository root, which a relative ``ROLE_NAMES_FILE`` is read against,
#: as settings.py reads every file under ``config/`` against ``BASE_DIR``.
REPO_ROOT = Path(__file__).resolve().parent.parent

#: The shipped file, used when ``ROLE_NAMES_FILE`` is unset or empty.
DEFAULT_ROLE_NAMES_FILE = "config/role-names.toml"


class RoleNamesError(ValueError):
    """The role-names file cannot be read, or is not as the site needs it."""


@dataclass(frozen=True)
class RoleName:
    """One role's names, formal and informal, each with its plural."""

    formal: str
    formal_plural: str
    informal: str
    informal_plural: str


@dataclass(frozen=True)
class RoleNames:
    """Both roles' names: ``human`` runs the table, ``ai`` is the AI."""

    human: RoleName
    ai: RoleName

    def as_json(self) -> dict[str, dict[str, str]]:
        """Both roles as plain dicts, for the page's ``role-names`` block."""
        return asdict(self)


#: The keys each table must hold, and nothing else.
_TABLE_KEYS: dict[str, frozenset[str]] = {
    "human": frozenset(name_field.name for name_field in fields(RoleName)),
    "ai": frozenset({"prefix"}),
}


def _checked_table(path: Path, raw: dict[str, object], table: str) -> dict[str, str]:
    """One table's names, or :class:`RoleNamesError` saying what is wrong."""
    where = f"ROLE_NAMES_FILE {path} [{table}]"
    values = raw.get(table)
    if not isinstance(values, dict):
        raise RoleNamesError(f"{where} is missing or is not a table")
    unknown = sorted(set(values) - _TABLE_KEYS[table])
    missing = sorted(_TABLE_KEYS[table] - set(values))
    if unknown or missing:
        raise RoleNamesError(f"{where}: unknown keys {unknown}, missing keys {missing}")
    for key, value in values.items():
        if not isinstance(value, str) or not value.strip():
            raise RoleNamesError(f"{where} {key} is not a name")
        # Code puts a name into sentences it formats: a brace would be read
        # there as a placeholder, not printed.
        if "{" in value or "}" in value:
            raise RoleNamesError(f"{where} {key} may not hold a brace")
    return values


def load_role_names(path: Path) -> RoleNames:
    """Both roles' names, read from ``path`` and checked.

    The AI's names are the human role's names with the ``[ai]`` prefix, so
    the two can never drift apart.

    Args:
        path: The TOML file.

    Returns:
        The names of both roles.

    Raises:
        RoleNamesError: The file cannot be read or is not TOML; a table is
            missing or unknown; a key is missing or unknown; or a name is not
            text, is blank or holds a brace.
    """
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise RoleNamesError(
            f"ROLE_NAMES_FILE {path} cannot be read ({error}); the pages need "
            "the role names from it (issue #198)."
        ) from error
    unknown = sorted(set(raw) - set(_TABLE_KEYS))
    if unknown:
        raise RoleNamesError(f"ROLE_NAMES_FILE {path}: unknown tables {unknown}")
    human = RoleName(**_checked_table(path, raw, "human"))
    prefix = _checked_table(path, raw, "ai")["prefix"]
    ai = RoleName(
        formal=f"{prefix}{human.formal}",
        formal_plural=f"{prefix}{human.formal_plural}",
        informal=f"{prefix}{human.informal}",
        informal_plural=f"{prefix}{human.informal_plural}",
    )
    return RoleNames(human=human, ai=ai)


def role_names_file() -> Path:
    """The file ``ROLE_NAMES_FILE`` names, read against the repository root;
    unset or empty means the shipped one."""
    return REPO_ROOT / (os.environ.get("ROLE_NAMES_FILE") or DEFAULT_ROLE_NAMES_FILE)


@cache
def role_names() -> RoleNames:
    """The configured names, read once per process from :func:`role_names_file`."""
    return load_role_names(role_names_file())


#: The role each placeholder a configured sentence may use stands for:
#: ``{game_master}`` is the person running the table, ``{game_masters}`` more
#: than one, ``{dm}`` the same person informally, ``{ai_game_master}`` the AI.
#: These are role names, not usernames. Declared once, so a sentence's allowed
#: names and the names code fills in cannot drift apart.
_PLACEHOLDER_ROLES: dict[str, Callable[[RoleNames], str]] = {
    "ai_game_master": lambda names: names.ai.formal,
    "dm": lambda names: names.human.informal,
    "game_master": lambda names: names.human.formal,
    "game_masters": lambda names: names.human.formal_plural,
}

#: The placeholder names a configured sentence may use to name a role.
ROLE_PLACEHOLDERS = tuple(_PLACEHOLDER_ROLES)


def role_placeholders(names: RoleNames) -> dict[str, str]:
    """Each role placeholder with the name it stands for, to fill a sentence.

    Args:
        names: The configured role names.

    Returns:
        ``{placeholder: name}`` for every name in :data:`ROLE_PLACEHOLDERS`.
    """
    return {
        placeholder: name_of(names)
        for placeholder, name_of in _PLACEHOLDER_ROLES.items()
    }
