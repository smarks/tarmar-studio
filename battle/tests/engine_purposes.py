"""What the engine's source says it rolls dice for, for a test to hold a list to.

A test that lists every roll the engine makes reads the purposes off the
engine's calls, so that a roll a release adds fails the test until it is
placed.
"""

import ast
import inspect
from collections.abc import Collection
from types import ModuleType

#: How a test names the engine it holds to a feature: the pin is the contract,
#: so a feature it lacks is a failure, never a skip (#437).
PINNED_ENGINE = "the tarmar-engine pinned in pyproject.toml"

#: The keyword a call gives its purpose by.
PURPOSE_KEYWORD = "purpose"


def _text_of(value: ast.expr, module: ModuleType) -> str | None:
    """The text ``value`` stands for in ``module``: written out, or held by a
    constant of the module's or of one it imports. None for anything else,
    such as a purpose a function was handed.

    Raises:
        AttributeError: for a constant the module does not hold.
    """
    if isinstance(value, ast.Constant):
        return value.value if isinstance(value.value, str) else None
    if isinstance(value, ast.Name) and value.id.isupper():
        return getattr(module, value.id)
    if (
        isinstance(value, ast.Attribute)
        and value.attr.isupper()
        and isinstance(value.value, ast.Name)
    ):
        return getattr(getattr(module, value.value.id), value.attr)
    return None


def engine_purposes(module: ModuleType, *, without: Collection[str] = ()) -> set[str]:
    """Every purpose a call in ``module`` is given, quoted or by a constant.

    Args:
        module: One of the engine's modules.
        without: Keywords that mark a call as no roll; a call that gives any
            of them is passed over. The engine also says by ``purpose`` what a
            weapon is dropped for, beside a ``payload_key``.

    Returns:
        The purposes.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(inspect.getsource(module))):
        if not isinstance(node, ast.Call):
            continue
        given = {keyword.arg: keyword.value for keyword in node.keywords}
        if PURPOSE_KEYWORD not in given or not given.keys().isdisjoint(without):
            continue
        purpose = _text_of(given[PURPOSE_KEYWORD], module)
        if purpose is not None:
            found.add(purpose)
    return found
