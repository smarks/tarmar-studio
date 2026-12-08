"""The role names Python code writes into what a person reads (#198).

Each is read once from ``config/role-names.toml`` through
:func:`common.role_names.role_names`, the names ``settings.ROLE_NAMES`` holds,
so a sentence built in code says ``f"only a {GAME_MASTER} can change it"`` and
never spells the name. The formal names go in explanations, the informal ones
in compact labels.

Model prompts keep their own words for the AI's part ("Games Master"): they
are not shown to anyone, and changing them needs a behaviour check.

No Django here: ``gm.engine``'s import chain, which the terminal CLI runs
without the site's settings, reaches sentences that use these.
"""

from common.role_names import role_names, role_placeholders

_NAMES = role_names()

#: The person running the table, formally and informally, with plurals.
GAME_MASTER: str = _NAMES.human.formal
GAME_MASTERS: str = _NAMES.human.formal_plural
DM: str = _NAMES.human.informal
DMS: str = _NAMES.human.informal_plural

#: The AI, formally and informally.
AI_GAME_MASTER: str = _NAMES.ai.formal
AI_DM: str = _NAMES.ai.informal

#: Each role placeholder (``{game_master}``, ``{dm}``, ``{ai_game_master}``)
#: with its name, built once, for the configured sentences that name a role.
ROLE_PLACEHOLDER_VALUES: dict[str, str] = role_placeholders(_NAMES)


def with_role_names(sentence: str, **fields: object) -> str:
    """A configured sentence with its role names and other ``{names}`` filled.

    Every role placeholder is offered whether the sentence names a role or
    not; a name the sentence leaves out is simply unused.

    Args:
        sentence: The configured sentence.
        **fields: What fills its other ``{names}``.

    Returns:
        The sentence as a person reads it.

    Raises:
        TypeError: A field shares a role placeholder's name; a sentence's
            role names come from the configuration, never from its caller.
    """
    return sentence.format(**ROLE_PLACEHOLDER_VALUES, **fields)
