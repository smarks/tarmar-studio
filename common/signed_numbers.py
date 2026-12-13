"""A modifier written with its sign, for prose built from the rules.

Django-free, so the Games Master's prompt (``gm``) and the battle turn menu
(``battle``) share one formatter without either app importing the other.
"""

#: The minus sign a negative modifier is written with: U+2212, the
#: typographic minus, not the hyphen ``str`` gives.
MINUS_SIGN = "−"


def signed(number: int) -> str:
    """``+2``, ``0`` or ``−3``, with the typographic minus sign."""
    if number > 0:
        return f"+{number}"
    return str(number).replace("-", MINUS_SIGN)
