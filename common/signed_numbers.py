"""A modifier written with its sign: the site's one formatter (#342).

Django-free, so the Games Master's prompt (``gm``), the battle pages
(``battle``) and the character sheet (``characters``) share it without one
app importing another; templates reach it through the ``signed`` filter
(``common.templatetags.signed_numbers``), and the sheet's live repaints
through its JavaScript twin, ``formatSigned`` in ``static/js/api.js``.

The rule is the rules pages' own: a plus before a positive number and before
zero ("DEX +0"), and the typographic minus (U+2212) before a negative one,
not the hyphen ``str`` gives.
"""

#: The minus sign a negative modifier is written with: U+2212, the
#: typographic minus the rules pages use, not the hyphen ``str`` gives.
MINUS_SIGN = "−"
#: The sign before a positive modifier, and before zero.
PLUS_SIGN = "+"


def sign_of(number: int) -> str:
    """The sign a modifier is written with: :data:`MINUS_SIGN` before a
    negative number, :data:`PLUS_SIGN` before any other. A line that spaces
    the sign as an operator ("3d6 [3, 4, 5] − 2") takes it from here, so the
    glyph has one source."""
    return MINUS_SIGN if number < 0 else PLUS_SIGN


def signed(number: int) -> str:
    """``+2``, ``+0`` or ``−3``: a modifier as the rules pages write it."""
    return f"{sign_of(number)}{abs(number)}"


def signed_term(number: int) -> str:
    """``+ 2``, ``+ 0`` or ``− 3``: a modifier as a term of a sum, its sign
    spaced as the operator it is there ("3d6 ≤ INT − 2", "CON 15 − 5")."""
    return f"{sign_of(number)} {abs(number)}"
