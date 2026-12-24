"""Find refusals written in code rather than read from configuration (#97).

The refusal-words tests of each app hand :func:`literal_refusals` a module and
the calls whose arguments a player reads; it reports every argument whose words
are fixed in the source. Fixed words are a string literal or f-string, a name
bound to one (at module level, in the enclosing function, or as a class
attribute read through ``self``), a string or container of strings imported
from another project module, a container holding one, ``.format()`` or any
other method called on one, a ``join`` of them, a ``+`` or ``%`` built from
one, either side of an ``or``, an ``and`` or a conditional expression, a
call to a module function or method that returns fixed words (#261), and a
string method called through the type on fixed words, ``str.format("…")``.
Arguments are read positionally and by keyword alike.
"""

import ast
import importlib
import importlib.util
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path

from django.conf import settings

#: The name :func:`literal_words` and :func:`misplaced_joiners` give the code
#: outside every function: module statements and class bodies (#261).
MODULE_LEVEL = "<module>"

#: The nodes that open a scope of their own.
DEF_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)
FUNCTION_NODES = (*DEF_NODES, ast.Lambda)
SCOPE_NODES = (*FUNCTION_NODES, ast.ClassDef)

#: The names a method reads its own class's attributes through.
OWN_CLASS_NAMES = ("self", "cls")

#: What follows a function's name among the fixed names when it returns fixed
#: words, so a call to it is read as the words it returns (#261).
CALLED = "()"

#: The calls that read a key, by the name called (a function, or a method
#: through any object), each with the position of the argument that is the
#: key; ``None`` means every positional argument (#261). An identifier-shaped
#: string standing there is a key, not a word: ``getattr(row, "name")``,
#: ``options.get("mode")``, ``query.values_list("pk", "name")``.
KEY_READERS: dict[str, int | None] = {
    "getattr": 1,
    "setattr": 1,
    "hasattr": 1,
    "get": 0,
    "pop": 0,
    "filter": None,
    "exclude": None,
    "values_list": None,
    "only": None,
    "order_by": None,
}

#: The keyword arguments whose value names fields or keys:
#: ``save(update_fields=["hp"])``, ``ForeignKey(related_name="characters")``.
#: Not ``name``: ``Spell(name="fireball")`` names a thing a player reads.
KEY_KEYWORDS = frozenset({"update_fields", "related_name"})

#: A form's refusal, ``form.add_error("new_email", words)``: its first
#: positional argument, or its ``field`` keyword, names the field the words go
#: beside, so only the words are read (#246).
FORM_ERROR_CALL = "add_error"
FORM_ERROR_FIELD_KEYWORD = "field"

#: The type whose methods, called through it, act on their first argument as
#: the same method called on it would: ``str.format("…", name=name)`` is
#: ``"…".format(name=name)``, and ``str.join(", ", words)`` a ``join`` of them
#: (the refusal-scan review of tarmar-studio #246).
STRING_TYPE = "str"
#: The method that builds its words from the strings handed to it, whatever
#: the joiner it is called on.
JOIN_METHOD = "join"

#: The containers whose members stand where their container stands: a
#: member of a tuple compared against is compared against.
MEMBER_NODES = (ast.Tuple, ast.List, ast.Set)

#: Decides whether a string with no letter stands where structure may stand:
#: given the string, every node's parent and the enclosing function's name.
JoinerPlace = Callable[[ast.Constant, dict[ast.AST, ast.AST], str], bool]


def _has_letter(text: str) -> bool:
    """Whether ``text`` holds a letter, which makes it words (#136)."""
    return any(character.isalpha() for character in text)


def _is_phrase(text: str) -> bool:
    """Whether ``text`` has letters and a space: what a sentence imported by
    name looks like, where a key or a reason code imported by name
    (``REASON_GAME_MASTER_RECORDS``) does not."""
    return _has_letter(text) and any(character.isspace() for character in text)


def _holding(counts: Callable[[str], bool]) -> Callable[[object], bool]:
    """Whether a loaded value is a string ``counts`` accepts, or a container
    holding one."""

    def holds(value: object) -> bool:
        if isinstance(value, str):
            return counts(value)
        if isinstance(value, dict):
            return any(holds(item) for item in value.values())
        if isinstance(value, list | tuple | set | frozenset):
            return any(holds(item) for item in value)
        return False

    return holds


#: Words: a string with a letter, or a container holding one.
_holds_words = _holding(_has_letter)
#: A phrase, as :func:`_is_phrase` reads one, or a container holding one.
_holds_phrase = _holding(_is_phrase)


def _dotted(node: ast.expr) -> str | None:
    """``name`` or ``name.attribute.attribute`` for a chain of names, else None."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        receiver = _dotted(node.value)
        return None if receiver is None else f"{receiver}.{node.attr}"
    return None


def fixed_words(node: ast.expr, constants: set[str]) -> bool:
    """Whether ``node``'s words are fixed in the source.

    Args:
        node: An expression handed to a refusing call, or returned as one.
        constants: The names, plain or dotted, bound to fixed words where
            ``node`` stands.
    """
    if isinstance(node, ast.Constant):
        # Punctuation alone (the full stop a note is closed with) is not
        # words a reader could want changed; a letter makes it words (#136).
        return isinstance(node.value, str) and _has_letter(node.value)
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.IfExp):
        # ``said.a if many else "…"``: either branch can be what is read.
        return fixed_words(node.body, constants) or fixed_words(node.orelse, constants)
    if isinstance(node, ast.BoolOp):
        # ``reason or "…"``: any operand can be what is read (#261).
        return any(fixed_words(value, constants) for value in node.values)
    if isinstance(node, ast.Name | ast.Attribute) and _dotted(node) is not None:
        return _dotted(node) in constants
    if isinstance(node, ast.Subscript | ast.Starred):
        # ``REASONS[key]``, ``*REASONS``: read out of a container of words.
        return fixed_words(node.value, constants)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Mod):
        return fixed_words(node.left, constants) or fixed_words(node.right, constants)
    if isinstance(node, ast.Call) and f"{_dotted(node.func)}{CALLED}" in constants:
        # A helper that returns fixed words (#261).
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        # A method called through the type: what it is called on is its first
        # argument, the rest are the method's own (``str.format("…", …)``).
        through_type = _dotted(node.func.value) == STRING_TYPE
        called_on = node.args[0] if through_type and node.args else node.func.value
        arguments = node.args[1:] if through_type else node.args
        # A method of fixed words (``.format``, ``.upper``), or a ``join`` of
        # them, whatever the joiner (#261).
        if fixed_words(called_on, constants):
            return True
        return node.func.attr == JOIN_METHOD and any(
            holds_fixed_words(argument, constants) for argument in arguments
        )
    return False


def holds_fixed_words(node: ast.expr, constants: set[str]) -> bool:
    """Whether ``node`` is fixed words or a container built to hold some.

    A container literal handed to a refusing call is usually structure (an
    event's data, the fields to save), so :func:`fixed_words` does not read
    one; bound to a name, joined, or read by key, it holds what is said.

    Args:
        node: The expression.
        constants: As for :func:`fixed_words`.
    """
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        return any(holds_fixed_words(element, constants) for element in node.elts)
    if isinstance(node, ast.Dict):
        return any(holds_fixed_words(value, constants) for value in node.values)
    if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp):
        return holds_fixed_words(node.elt, constants)
    if isinstance(node, ast.DictComp):
        return holds_fixed_words(node.value, constants)
    return fixed_words(node, constants)


def _own_nodes(root: ast.AST) -> Iterator[ast.AST]:
    """Every node under ``root`` outside the scopes nested in it."""
    stack = list(ast.iter_child_nodes(root))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, SCOPE_NODES):
            stack.extend(ast.iter_child_nodes(node))


def _bound_names(target: ast.expr) -> set[str]:
    """The plain names an assignment target binds."""
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name)}


def _bindings(root: ast.AST) -> list[tuple[set[str], ast.expr]]:
    """Each set of names ``root``'s own code binds, with the value bound."""
    found: list[tuple[set[str], ast.expr]] = []
    for node in _own_nodes(root):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    # ``A, B = "words", other``: each name its own value.
                    found.extend(
                        (_bound_names(name), value)
                        for name, value in zip(
                            target.elts, node.value.elts, strict=False
                        )
                    )
                else:
                    found.append((_bound_names(target), node.value))
        elif isinstance(node, ast.AnnAssign | ast.AugAssign | ast.NamedExpr):
            if node.value is not None:
                found.append((_bound_names(node.target), node.value))
        elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
            found.append((_bound_names(node.target), node.iter))
    return found


def _fixed_names(root: ast.AST, known: set[str]) -> set[str]:
    """``known`` and every name ``root``'s own code binds to fixed words."""
    names = set(known)
    bindings = _bindings(root)
    grew = True
    while grew:
        grew = False
        for bound, value in bindings:
            if not bound <= names and holds_fixed_words(value, names):
                names |= bound
                grew = True
    return names


def _project_root() -> Path:
    """The checkout the project's modules live in."""
    return Path(settings.BASE_DIR)


def _resolved_module(node: ast.ImportFrom, module: Path, root: Path) -> str:
    """The absolute name of the module a ``from`` import reads."""
    if not node.level:
        return node.module or ""
    module, root = module.resolve(), root.resolve()
    if not module.is_relative_to(root):
        raise ValueError(f"{module} is outside {root}; its relative import is unread")
    package = ".".join(module.relative_to(root).with_suffix("").parts[:-1])
    return importlib.util.resolve_name("." * node.level + (node.module or ""), package)


def _is_project(name: str, root: Path) -> bool:
    """Whether the module ``name`` is the project's, not a library's."""
    return (root / name.split(".")[0]).exists()


def imported_words(
    module: Path,
    root: Path | None = None,
    holds: Callable[[object], bool] = _holds_words,
) -> list[str]:
    """The names ``module`` reads from another project module whose value is
    words: a string with a letter, or a container holding one (#261).

    ``from x import NAME`` gives ``NAME``; ``import x`` (or ``import x as y``)
    gives each ``x.NAME`` (or ``y.NAME``) the module reads. ``from x import *``
    gives ``"x.*"``, since what it brings in is not written down.

    Args:
        module: The source file.
        root: The checkout; the project's own when omitted.
        holds: Which loaded values count; words by default.

    Returns:
        The names, as the module writes them, in the order they appear.
    """
    root = _project_root() if root is None else root
    tree = ast.parse(module.read_text(encoding="utf-8"))
    names: list[str] = []
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            source = _resolved_module(node, module, root)
            if not _is_project(source, root):
                continue
            loaded = importlib.import_module(source)
            for alias in node.names:
                if alias.name == "*":
                    names.append(f"{source}.*")
                elif holds(getattr(loaded, alias.name, None)):
                    names.append(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if _is_project(alias.name, root):
                    aliases[alias.asname or alias.name] = alias.name
    for node in ast.walk(tree):
        dotted = _dotted(node) if isinstance(node, ast.Attribute) else None
        if dotted is None:
            continue
        receiver, _, attribute = dotted.rpartition(".")
        if receiver in aliases:
            loaded = importlib.import_module(aliases[receiver])
            if holds(getattr(loaded, attribute, None)):
                names.append(dotted)
    return names


def _class_constants(tree: ast.Module) -> set[str]:
    """``self.NAME``, ``cls.NAME`` and ``Class.NAME`` for each class attribute
    bound to fixed words."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for name in _fixed_names(node, set()):
                found.update(
                    f"{receiver}.{name}" for receiver in (*OWN_CLASS_NAMES, node.name)
                )
    return found


def _returners(tree: ast.Module, known: set[str]) -> set[str]:
    """``name()`` for each module function, and ``self.name()``, ``cls.name()``
    and ``Class.name()`` for each method, with a ``return`` of fixed words,
    read to a fixpoint, so ``refuse(_message())`` is read through a helper
    that returns a literal, and through one that returns another's (#261). A
    function defined inside another is not read as a helper. Not followed: a
    lambda bound to a name, and a helper's call wrapped in another call
    (``refuse(str(_message()))``); :func:`literal_words` and :func:`writers`
    still count the literal where it is written.

    Args:
        tree: The module.
        known: The names fixed at module level.
    """
    owned: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, tuple[str, ...]]] = [
        (node, ("",)) for node in tree.body if isinstance(node, DEF_NODES)
    ]
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            receivers = tuple(f"{name}." for name in (*OWN_CLASS_NAMES, node.name))
            owned.extend(
                (method, receivers)
                for method in node.body
                if isinstance(method, DEF_NODES)
            )
    names = set(known)
    grew = True
    while grew:
        grew = False
        for function, receivers in owned:
            marks = {f"{receiver}{function.name}{CALLED}" for receiver in receivers}
            if marks <= names:
                continue
            inner = _fixed_names(function, names)
            if any(
                isinstance(node, ast.Return)
                and node.value is not None
                and fixed_words(node.value, inner)
                for node in _own_nodes(function)
            ):
                names |= marks
                grew = True
    return names - known


def _module_constants(tree: ast.Module, module: Path) -> set[str]:
    """The names bound to fixed words at module level, class attributes,
    phrases imported from other project modules and the functions that
    return fixed words (:func:`_returners`) included."""
    known = set(imported_words(module, holds=_holds_phrase)) | _class_constants(tree)
    names = _fixed_names(tree, known)
    return names | _returners(tree, names)


def _walk_scopes(
    node: ast.AST,
    names: set[str],
    function: str,
    visit: Callable[[ast.AST, set[str], str], None],
) -> None:
    """Hand ``visit`` each node with the names fixed where it stands and the
    name of the function it is in."""
    for child in ast.iter_child_nodes(node):
        visit(child, names, function)
        if isinstance(child, FUNCTION_NODES):
            inner = _fixed_names(child, names)
            name = child.name if not isinstance(child, ast.Lambda) else function
            _walk_scopes(child, inner, name, visit)
        else:
            _walk_scopes(child, names, function, visit)


def literal_refusals(
    module: Path, calls: set[str], structure_keywords: frozenset[str] = frozenset()
) -> list[str]:
    """Each argument of a refusing call in ``module`` whose words are fixed.

    Args:
        module: The source file.
        calls: The names (a function's, or a method's attribute) of the calls
            whose arguments are words for the player. For
            :data:`FORM_ERROR_CALL` the field it names is skipped.
        structure_keywords: Keyword arguments of those calls that carry
            program structure, not words (``field="name"``), and are skipped.

    Returns:
        ``"<file>:<line>"`` for each one; empty when every refusal reads its
        words from configuration.
    """
    tree = ast.parse(module.read_text(encoding="utf-8"))
    found: list[str] = []

    def visit(node: ast.AST, names: set[str], _function: str) -> None:
        if not isinstance(node, ast.Call):
            return
        name = getattr(node.func, "id", getattr(node.func, "attr", None))
        if name not in calls:
            return
        # The field add_error names is structure, not words for the player.
        names_a_field = name == FORM_ERROR_CALL
        arguments = [
            *node.args[1 if names_a_field else 0 :],
            *(
                keyword.value
                for keyword in node.keywords
                if keyword.arg not in structure_keywords
                and not (names_a_field and keyword.arg == FORM_ERROR_FIELD_KEYWORD)
            ),
        ]
        found.extend(
            f"{module.name}:{argument.lineno}"
            for argument in arguments
            if fixed_words(argument, names)
        )

    _walk_scopes(tree, _module_constants(tree, module), MODULE_LEVEL, visit)
    return sorted(found, key=_line_of)


def literal_returns(module: Path, functions: set[str]) -> list[str]:
    """Each ``return`` in ``functions`` of ``module`` whose words are fixed.

    For the functions that build a line the page or the log shows and return
    it, rather than hand it to a refusing call (issue #136).

    Args:
        module: The source file.
        functions: The names of the functions to read.

    Returns:
        ``"<file>:<line>"`` for each one; empty when every line they return
        reads its words from configuration.
    """
    tree = ast.parse(module.read_text(encoding="utf-8"))
    found: list[str] = []

    def visit(node: ast.AST, names: set[str], function: str) -> None:
        if (
            isinstance(node, ast.Return)
            and function in functions
            and node.value is not None
            and fixed_words(node.value, names)
        ):
            found.append(f"{module.name}:{node.lineno}")

    _walk_scopes(tree, _module_constants(tree, module), MODULE_LEVEL, visit)
    return sorted(found, key=_line_of)


def docstrings(tree: ast.AST) -> set[ast.AST]:
    """The docstring constants of a module and its classes and functions."""
    found: set[ast.AST] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        ):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(first.value)
    return found


def _skipped_nodes(tree: ast.Module) -> set[int]:
    """The ids of the nodes :func:`literal_words` does not read: docstrings,
    dict keys (a comprehension's and an f-string key's included), subscripts,
    annotations and format specs, none of which is a sentence."""
    skipped = {id(docstring) for docstring in docstrings(tree)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            skipped.update(
                id(inner)
                for key in node.keys
                if key is not None
                for inner in ast.walk(key)
            )
        if isinstance(node, ast.DictComp):
            skipped.update(id(inner) for inner in ast.walk(node.key))
        if isinstance(node, ast.Subscript):
            skipped.update(id(inner) for inner in ast.walk(node.slice))
        if isinstance(node, ast.arg) and node.annotation is not None:
            skipped.update(id(inner) for inner in ast.walk(node.annotation))
        if isinstance(node, DEF_NODES) and node.returns is not None:
            skipped.update(id(inner) for inner in ast.walk(node.returns))
        if isinstance(node, ast.AnnAssign):
            skipped.update(id(inner) for inner in ast.walk(node.annotation))
        if isinstance(node, ast.FormattedValue) and node.format_spec is not None:
            skipped.update(id(inner) for inner in ast.walk(node.format_spec))
    return skipped


def _strings_by_place(
    tree: ast.Module, functions: frozenset[str] | None
) -> Iterator[tuple[ast.Constant, str, str]]:
    """Each string constant in the places read, with its text and the name of
    the innermost function it is in (:data:`MODULE_LEVEL` outside every function).

    ``functions`` names the functions to read, nested ones included, and
    :data:`MODULE_LEVEL` for the code outside every function; ``None`` reads
    the whole module.
    """

    def visit(
        node: ast.AST, place: str, reading: bool
    ) -> Iterator[tuple[ast.Constant, str, str]]:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, DEF_NODES):
                yield from visit(
                    child,
                    child.name,
                    functions is None
                    or child.name in functions
                    or (reading and place != MODULE_LEVEL),
                )
                continue
            if (
                reading
                and isinstance(child, ast.Constant)
                and isinstance(child.value, str)
            ):
                yield child, child.value, place
            yield from visit(child, place, reading)

    yield from visit(tree, MODULE_LEVEL, functions is None or MODULE_LEVEL in functions)


def _strings_in_order(
    tree: ast.Module, functions: frozenset[str] | None
) -> list[tuple[ast.Constant, str, str]]:
    """:func:`_strings_by_place`'s strings in the order the source has them."""
    return sorted(
        _strings_by_place(tree, functions),
        key=lambda found: (found[0].lineno, found[0].col_offset),
    )


def _line_of(found: str) -> int:
    """The line number a ``"<file>:<line>"`` finding names."""
    return int(found.rsplit(":", 1)[1])


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    """Every node of ``tree`` but its root, with the node that holds it."""
    return {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }


def _called_name(func: ast.expr) -> str | None:
    """The name a call calls: a function's, or a method's through any object."""
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_identifier(text: str) -> bool:
    """Whether ``text`` is shaped like a name the code keys on (a field, a
    key, a lookup suffix): lower case, digits and underscores, no space."""
    return text.isidentifier() and not any(character.isupper() for character in text)


def _stands_for_key(
    node: ast.Constant,
    parents: dict[ast.AST, ast.AST],
    function: str,
    key_readers: frozenset[str],
) -> bool:
    """Whether ``node`` stands where a key stands (#261).

    Those places are: one side of a comparison, or a member of a container
    compared against; a member of a table bound outside every function; an
    argument a key reader takes as its key (:data:`KEY_READERS`, or any
    positional argument to one of ``key_readers``), or a member of a container
    passed there; and the value of a keyword in :data:`KEY_KEYWORDS`. A piece
    of an f-string stands where the f-string does. Dict keys and subscripts,
    f-string keys included, are skipped before this is asked
    (:func:`_skipped_nodes`). Anywhere else the string counts as words, so a
    word in a place no rule names is found rather than missed.

    Args:
        node: An identifier-shaped string.
        parents: Every node's parent.
        function: The innermost function holding ``node``, or
            :data:`MODULE_LEVEL`.
        key_readers: The module's own functions or methods that take field
            names or keys as their positional arguments.
    """
    argument: ast.AST = node
    holder = parents.get(node)
    # A piece of an f-string stands where the f-string stands:
    # getattr(self, f"effective_{name}") reads a key.
    if isinstance(holder, ast.JoinedStr):
        argument, holder = holder, parents.get(holder)
    if isinstance(holder, ast.Dict) and function == MODULE_LEVEL:
        return True
    if isinstance(holder, MEMBER_NODES) and argument is node:
        if function == MODULE_LEVEL:
            return True
        argument, holder = holder, parents.get(holder)
    if isinstance(holder, ast.Compare):
        return True
    if isinstance(holder, ast.keyword):
        return holder.arg in KEY_KEYWORDS
    if not isinstance(holder, ast.Call) or argument not in holder.args:
        return False
    reader = _called_name(holder.func)
    if reader is None:
        return False
    if reader in key_readers:
        return True
    if reader not in KEY_READERS:
        return False
    position = KEY_READERS[reader]
    return position is None or holder.args.index(argument) == position


def _counts_as_words(
    node: ast.Constant,
    text: str,
    parents: dict[ast.AST, ast.AST],
    function: str,
    key_readers: frozenset[str],
) -> bool:
    """Whether a string with a letter is words, by the one rule
    :func:`literal_words` and :func:`writers` share (#261): an
    identifier-shaped string is a key where it stands for one
    (:func:`_stands_for_key`); every other string with a letter is words."""
    return not (
        _is_identifier(text) and _stands_for_key(node, parents, function, key_readers)
    )


def literal_words(
    module: Path,
    structure: frozenset[str] = frozenset(),
    functions: frozenset[str] | None = None,
    key_readers: frozenset[str] = frozenset(),
) -> list[str]:
    """Each string literal in ``module`` that holds a letter, for a module that
    must write no sentence at all (tarmar-studio #230).

    Unlike :func:`literal_refusals`, which reads the arguments of named calls,
    this reads every literal, so a sentence built in any function, handed to
    any call or joined to another is found. What it does not count as words:
    docstrings, dict keys, subscripts (``row["name"]``), annotations, f-string
    format specs (``:g``), any string with no letter in it (joiners of
    punctuation and spaces such as ``", "`` and ``"; "``, which
    :func:`misplaced_joiners` reads), an identifier-shaped string where a key
    stands (:func:`_stands_for_key`), and the values named in ``structure``,
    each once: a second copy of one is a finding (#261).

    Args:
        module: The source file.
        structure: The literals that are program structure, not words (a
            key's suffix), and are skipped the first time each appears.
        functions: The names of the functions to read, nested ones included,
            and :data:`MODULE_LEVEL` for the code outside every function;
            ``None`` reads the whole module.
        key_readers: The module's own functions or methods whose positional
            arguments are field names or keys (:func:`_stands_for_key`).

    Returns:
        ``"<file>:<line>"`` for each one; empty when the module's words all
        come from configuration.
    """
    tree = ast.parse(module.read_text(encoding="utf-8"))
    skipped = _skipped_nodes(tree)
    parents = _parents(tree)
    seen: Counter[str] = Counter()
    found: set[str] = set()
    for node, text, function in _strings_in_order(tree, functions):
        if id(node) in skipped or not _has_letter(text):
            continue
        if not _counts_as_words(node, text, parents, function, key_readers):
            continue
        if text in structure:
            seen[text] += 1
            if seen[text] == 1:
                continue
        found.add(f"{module.name}:{node.lineno}")
    return sorted(found, key=_line_of)


def _places(tree: ast.Module) -> Iterator[tuple[ast.Constant, str, str, str]]:
    """Each string constant in ``tree`` with its text, its place and the name
    of the innermost function it is in (:data:`MODULE_LEVEL` outside every one).

    A place is qualified: ``Class.method`` and ``outer.inner`` for code in a
    function, and for code outside every function, the statement holding it
    as :func:`_statement_name` names it, under its class
    (``Class.ATTRIBUTE``).
    """

    def visit(
        node: ast.AST, prefix: str, place: str, function: str
    ) -> Iterator[tuple[ast.Constant, str, str, str]]:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, DEF_NODES):
                name = f"{prefix}{child.name}"
                yield from visit(child, f"{name}.", name, child.name)
            elif isinstance(child, ast.ClassDef) and function == MODULE_LEVEL:
                inner = f"{prefix}{child.name}."
                for statement in child.body:
                    yield from visit_statement(statement, inner)
                yield from visit_parts(child, prefix, f"{prefix}{child.name}")
            else:
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    yield child, child.value, place, function
                yield from visit(child, prefix, place, function)

    def visit_parts(
        node: ast.ClassDef, prefix: str, place: str
    ) -> Iterator[tuple[ast.Constant, str, str, str]]:
        """A class's bases, keywords and decorators, outside its body."""
        keywords = (keyword.value for keyword in node.keywords)
        for part in (*node.bases, *keywords, *node.decorator_list):
            yield from visit(ast.Expression(body=part), prefix, place, MODULE_LEVEL)

    def visit_statement(
        statement: ast.stmt, prefix: str
    ) -> Iterator[tuple[ast.Constant, str, str, str]]:
        holder = ast.Module(body=[statement], type_ignores=[])
        if isinstance(statement, (*DEF_NODES, ast.ClassDef)):
            yield from visit(holder, prefix, prefix.rstrip("."), MODULE_LEVEL)
        else:
            place = f"{prefix}{_statement_name(statement)}"
            yield from visit(holder, prefix, place, MODULE_LEVEL)

    for statement in tree.body:
        yield from visit_statement(statement, "")


def writers(
    module: Path,
    may_stand: JoinerPlace,
    structure: frozenset[str] = frozenset(),
    key_readers: frozenset[str] = frozenset(),
) -> dict[str, tuple[str, ...]]:
    """The words and misplaced joiners each place in ``module`` writes, by its
    qualified name (#261).

    For a module swept a place at a time, whose places that still write are
    held to a record: any word or joiner added fails it, in a listed place or
    a new one, and any taken away fails it until the record is lowered. A
    place is a function or method (``Class.method``, ``outer.inner``) or, for
    the code outside every function, the statement holding it, under its
    class (``Class.ATTRIBUTE``; ``<line N>`` for a statement that binds no
    name). Words are as :func:`literal_words` reads them, by the same rule
    for an identifier-shaped string (:func:`_stands_for_key`); joiners are as
    :func:`misplaced_joiners` reads them.

    Args:
        module: The source file.
        may_stand: As for :func:`misplaced_joiners`.
        structure: As for :func:`literal_words`, each allowed once in the
            module.
        key_readers: As for :func:`literal_words`.

    Returns:
        Each place that writes, with the strings it writes in source order; a
        place that writes nothing is not in it. The strings themselves, not a
        count: a word run into a joiner in an f-string (``")"`` becoming
        ``"), and more"``) keeps the count and changes the string.
    """
    tree = ast.parse(module.read_text(encoding="utf-8"))
    skipped = _skipped_nodes(tree)
    parents = _parents(tree)
    seen: Counter[str] = Counter()
    found: dict[str, list[str]] = {}
    ordered = sorted(
        _places(tree), key=lambda each: (each[0].lineno, each[0].col_offset)
    )
    for node, text, place, function in ordered:
        if id(node) in skipped or not text:
            continue
        if not _has_letter(text):
            if not may_stand(node, parents, function):
                found.setdefault(place, []).append(text)
            continue
        if not _counts_as_words(node, text, parents, function, key_readers):
            continue
        if text in structure:
            seen[text] += 1
            if seen[text] == 1:
                continue
        found.setdefault(place, []).append(text)
    return {place: tuple(texts) for place, texts in found.items()}


def _statement_name(statement: ast.stmt) -> str:
    """A top-level statement's class name, or the names it binds."""
    if isinstance(statement, ast.ClassDef):
        return statement.name
    targets: list[ast.expr] = []
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, ast.AnnAssign | ast.AugAssign):
        targets = [statement.target]
    bound = sorted(name for target in targets for name in _bound_names(target))
    return ", ".join(bound) if bound else f"<line {statement.lineno}>"


def misplaced_joiners(
    module: Path,
    may_stand: JoinerPlace,
    functions: frozenset[str] | None = None,
) -> list[str]:
    """Each string with no letter in it (a joiner, a bracket, a sign) that
    stands where ``may_stand`` does not allow.

    :func:`literal_words` reads only strings with a letter, so a ``" = "`` or
    a ``"; "`` joining two configured sentences would pass it; this reads
    those and asks where each stands. What :func:`literal_words` skips
    (docstrings, dict keys, subscripts, annotations, format specs) is skipped
    here too.

    Args:
        module: The source file.
        may_stand: Whether a string stands where structure may.
        functions: As for :func:`literal_words`.

    Returns:
        ``"<line> (<function>): <text>"`` for each, empty when none is misplaced.
    """
    tree = ast.parse(module.read_text(encoding="utf-8"))
    skipped = _skipped_nodes(tree)
    parents = _parents(tree)
    return [
        f"{node.lineno} ({place}): {text!r}"
        for node, text, place in _strings_in_order(tree, functions)
        if text
        and not _has_letter(text)
        and id(node) not in skipped
        and not may_stand(node, parents, place)
    ]
