"""The two roles' names are configuration, declared once (issue #198).

Spencer's decision of 2026-12-02: the person running the table is the Game
Master, informally the DM, and the AI carries an ``AI-`` prefix on both. The
names live in ``config/role-names.toml``; pages read them through the
``{% role_name %}`` tag,
scripts through api.js's ``roleName``, and Python through
:mod:`common.roles`. The shipped names are Spencer's to change, so no test
here pins them: the loader tests use files of their own, the rendering tests
run under made-up names, and the guards fail when a template, a script or a
sentence built in code spells a role name itself.
"""

import ast
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path

from django.conf import settings
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from common.role_names import RoleName, RoleNames, RoleNamesError, load_role_names
from common.test_helpers import BaseTestCase, tracked_text_files

ROOT = Path(settings.BASE_DIR)

#: Every way a page has spelled either role: the names in use, the
#: abbreviation "GM" the decision retired, "Games Master", and "Dungeon
#: Master". Upper-case GM and DM only, so code names (``is_dm``, ``gm:chat``,
#: ``dm-rules``) are not role names.
ROLE_WORDS = re.compile(
    r"\b(?:[Gg]ames? [Mm]asters?|[Dd]ungeon [Mm]asters?|GMs?|DMs?)\b"
)

#: Strings that carry a role's letters without naming the role to anyone.
NOT_A_ROLE_NAME = frozenset(
    {
        # The header a turn's id travels in between the server and chat.js.
        "X-GM-Turn",
        # A developer's error: GMEvent rows may not be changed or deleted.
        "GM events are append-only",
    }
)

#: Python that writes for the model rather than for a person: the system
#: prompt and the prompts and notes built for it. The AI's own words for its
#: part stay as they are ("Games Master"): nobody reads them on a page, and
#: changing them needs a behaviour check. ``None`` is the whole module;
#: otherwise the top-level names whose strings are the model's.
MODEL_FACING: dict[str, frozenset[str] | None] = {
    "gm/engine.py": None,
    "gm/character_schema.py": None,
    "gm/fight.py": frozenset({"SET_FOES_PREAMBLE"}),
    "gm/messages.py": frozenset({"_MODE_DESCRIPTIONS"}),
    "gm/summary.py": frozenset({"SUMMARY_REQUEST"}),
    "gm/turn_engine/messages.py": frozenset({"PLANNING_GUIDANCE"}),
    "gm/turn_engine/policy.py": frozenset(
        {"AIDE_PLANNING_GUIDANCE", "AIDE_MANNER", "TurnPolicy"}
    ),
    "gm/turn_engine/state.py": frozenset({"RECORDS_ARE_DATA_NOTE"}),
}

#: Python that no page shows: tests, migrations (frozen history), the
#: operator's scripts and management commands, and the terminal CLI, which
#: runs without the site's settings.
NOT_PAGE_CODE = re.compile(
    r"(^|/)(tests?|migrations|scripts|cli|management)/|(^|/)(test_[^/]*|tests|conftest)\.py$"
)

LOGGING_CALLS = frozenset(
    {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
)

TEMPLATE_COMMENT = re.compile(
    r"\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}|\{#.*?#\}|<!--.*?-->", re.S
)


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def template_role_words(text: str) -> list[tuple[int, str]]:
    """(line, text) of each line of a template that spells a role name
    outside its comments."""
    blanked = TEMPLATE_COMMENT.sub(
        lambda match: re.sub(r"[^\n]", " ", match.group()), text
    )
    return [
        (number, line.strip())
        for number, line in enumerate(blanked.splitlines(), start=1)
        if ROLE_WORDS.search(line)
    ]


def script_strings(text: str) -> list[tuple[int, str]]:
    """(line, text) of each string literal, and each text run of a template
    literal, in a script; comments, regular expressions and the code inside
    ``${...}`` are not strings."""
    found: list[tuple[int, str]] = []

    def line_of(index: int) -> int:
        return text.count("\n", 0, index) + 1

    def code(index: int, nested: bool) -> int:
        depth = 0
        while index < len(text):
            if text.startswith("//", index):
                end = text.find("\n", index)
                index = len(text) if end < 0 else end
                continue
            if text.startswith("/*", index):
                index = text.index("*/", index + 2) + 2
                continue
            character = text[index]
            if character == "/" and re.search(
                r"(?:^|[(,=:\[!&|?{};]|\breturn)\s*$", text[max(0, index - 20) : index]
            ):
                end, in_class = index + 1, False
                while in_class or text[end] != "/":
                    if text[end] == "\\":
                        end += 1
                    elif text[end] == "[":
                        in_class = True
                    elif text[end] == "]":
                        in_class = False
                    end += 1
                index = end + 1
                continue
            if character in "'\"":
                end = index + 1
                while text[end] != character:
                    end += 2 if text[end] == "\\" else 1
                found.append((line_of(index), text[index + 1 : end]))
                index = end + 1
                continue
            if character == "`":
                index = template(index + 1)
                continue
            if character == "{":
                depth += 1
            elif character == "}":
                if nested and depth == 0:
                    return index + 1
                depth -= 1
            index += 1
        return index

    def template(index: int) -> int:
        start = index
        while True:
            character = text[index]
            if character == "\\":
                index += 2
                continue
            if character == "`":
                found.append((line_of(start), text[start:index]))
                return index + 1
            if text.startswith("${", index):
                found.append((line_of(start), text[start:index]))
                index = code(index + 2, True)
                start = index
                continue
            index += 1

    code(0, False)
    return found


def script_role_words(text: str) -> list[tuple[int, str]]:
    """(line, string) of each string a script shows that spells a role name.
    A console message is the developer's, not the page's."""
    lines = text.splitlines()
    return [
        (number, string)
        for number, string in script_strings(text)
        if ROLE_WORDS.search(string)
        and string not in NOT_A_ROLE_NAME
        and "console." not in lines[number - 1]
    ]


def _owner(statement: ast.stmt) -> str:
    """The top-level name a module statement binds or defines."""
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return statement.name
    if isinstance(statement, ast.Assign) and isinstance(statement.targets[0], ast.Name):
        return statement.targets[0].id
    if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
        return statement.target.id
    return ""


def python_role_words(
    source: str, model_facing: frozenset[str] = frozenset()
) -> list[tuple[int, str]]:
    """(line, string) of each string in Python source that spells a role name
    and could reach a reader: not a docstring, not a logging call's, and not
    under a top-level name in ``model_facing``."""
    tree = ast.parse(source)
    quiet: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            quiet.add(id(node.value))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in LOGGING_CALLS
        ):
            quiet.update(id(inner) for inner in ast.walk(node))
    for statement in tree.body:
        if _owner(statement) in model_facing:
            quiet.update(id(inner) for inner in ast.walk(statement))
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in quiet
        and node.value not in NOT_A_ROLE_NAME
        and ROLE_WORDS.search(node.value)
    ]


def page_python() -> Iterator[tuple[str, str, frozenset[str]]]:
    """(path, source, model-facing names) of each tracked module a page's
    words can come from."""
    for path, text in tracked_text_files("*.py"):
        name = _relative(path)
        if NOT_PAGE_CODE.search(name) or name.startswith("reference/default_canon/"):
            continue
        if name in MODEL_FACING and MODEL_FACING[name] is None:
            continue
        yield name, text, MODEL_FACING.get(name) or frozenset()


def _role_file(path: Path, human: str, ai: str) -> Path:
    path.write_text(f"[human]\n{human}\n\n[ai]\n{ai}\n", encoding="utf-8")
    return path


FULL_HUMAN = (
    'formal = "Referee"\nformal_plural = "Referees"\n'
    'informal = "Ref"\ninformal_plural = "Refs"'
)

#: Made-up names the rendering tests run under, so a page can only show them
#: by reading the configuration.
MADE_UP = RoleNames(
    human=RoleName(
        formal="Table Keeper",
        formal_plural="Table Keepers",
        informal="TK",
        informal_plural="TKs",
    ),
    ai=RoleName(
        formal="Bot-Table Keeper",
        formal_plural="Bot-Table Keepers",
        informal="Bot-TK",
        informal_plural="Bot-TKs",
    ),
)


class RoleNamesLoaderTest(SimpleTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_the_shipped_file_loads_and_settings_hold_the_named_file(self):
        """The shipped file passes every check; the settings hold whatever file
        ``ROLE_NAMES_FILE`` names, which a deployment may change."""
        load_role_names(ROOT / "config" / "role-names.toml")
        self.assertEqual(load_role_names(settings.ROLE_NAMES_FILE), settings.ROLE_NAMES)

    def test_the_ais_names_are_the_human_names_with_the_prefix(self):
        names = load_role_names(
            _role_file(self.directory / "roles.toml", FULL_HUMAN, 'prefix = "Bot "')
        )
        self.assertEqual(
            names,
            RoleNames(
                human=RoleName("Referee", "Referees", "Ref", "Refs"),
                ai=RoleName("Bot Referee", "Bot Referees", "Bot Ref", "Bot Refs"),
            ),
        )

    def test_the_page_block_carries_every_form_of_both_roles(self):
        names = load_role_names(
            _role_file(self.directory / "roles.toml", FULL_HUMAN, 'prefix = "AI-"')
        )
        self.assertEqual(
            names.as_json(),
            {
                "human": {
                    "formal": "Referee",
                    "formal_plural": "Referees",
                    "informal": "Ref",
                    "informal_plural": "Refs",
                },
                "ai": {
                    "formal": "AI-Referee",
                    "formal_plural": "AI-Referees",
                    "informal": "AI-Ref",
                    "informal_plural": "AI-Refs",
                },
            },
        )

    def test_a_missing_name_stops_the_server(self):
        path = _role_file(
            self.directory / "roles.toml",
            'formal = "Referee"\nformal_plural = "Referees"\ninformal = "Ref"',
            'prefix = "AI-"',
        )
        with self.assertRaisesRegex(RoleNamesError, "informal_plural"):
            load_role_names(path)

    def test_an_unknown_name_stops_the_server(self):
        path = _role_file(
            self.directory / "roles.toml",
            FULL_HUMAN + '\nnickname = "Boss"',
            'prefix = "AI-"',
        )
        with self.assertRaisesRegex(RoleNamesError, "nickname"):
            load_role_names(path)

    def test_an_empty_name_stops_the_server(self):
        path = _role_file(
            self.directory / "roles.toml",
            FULL_HUMAN.replace('"Ref"', '" "'),
            'prefix = "AI-"',
        )
        with self.assertRaisesRegex(RoleNamesError, "informal"):
            load_role_names(path)

    def test_a_missing_table_stops_the_server(self):
        path = self.directory / "roles.toml"
        path.write_text(f"[human]\n{FULL_HUMAN}\n", encoding="utf-8")
        with self.assertRaisesRegex(RoleNamesError, r"\[ai\]"):
            load_role_names(path)

    def test_a_name_with_a_brace_stops_the_server(self):
        """A name is put into sentences built in code; a brace in it would be
        read as a placeholder there."""
        path = _role_file(
            self.directory / "roles.toml",
            FULL_HUMAN.replace('"Ref"', '"Ref{x}"'),
            'prefix = "AI-"',
        )
        with self.assertRaises(RoleNamesError):
            load_role_names(path)

    def test_a_bad_file_stops_the_site_at_startup(self):
        """settings.py turns a bad file into ImproperlyConfigured, so the
        server does not start. Out of process: these settings are loaded."""
        path = _role_file(self.directory / "roles.toml", FULL_HUMAN, "")
        completed = subprocess.run(
            [sys.executable, "-c", "import django; django.setup()"],
            cwd=ROOT,
            env={**os.environ, "ROLE_NAMES_FILE": str(path), "DEBUG": "True"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("ImproperlyConfigured", completed.stderr)
        self.assertIn("missing keys ['prefix']", completed.stderr)

    def test_an_unreadable_file_stops_the_server(self):
        with self.assertRaisesRegex(RoleNamesError, "ROLE_NAMES_FILE"):
            load_role_names(self.directory / "missing.toml")


class NoPageSpellsARoleNameTest(SimpleTestCase):
    """The guard (#198): a role name appears in configuration only."""

    def test_no_template_spells_a_role_name(self):
        spelled = [
            f"{_relative(path)}:{line}: {text}"
            for path, source in tracked_text_files("*.html")
            for line, text in template_role_words(source)
        ]
        self.assertEqual(spelled, [], "\n".join(spelled))

    def test_no_script_spells_a_role_name(self):
        spelled = [
            f"{_relative(path)}:{line}: {text!r}"
            for path, source in tracked_text_files("*.js")
            if "/__tests__/" not in path.as_posix()
            and not path.name.endswith(".min.js")
            and "node_modules" not in path.parts
            and not path.name.endswith(".config.js")
            and not path.name.startswith("jest.")
            and _relative(path).startswith(("static/", "accounts/static/"))
            for line, text in script_role_words(source)
        ]
        self.assertEqual(spelled, [], "\n".join(spelled))

    def test_no_sentence_built_in_python_spells_a_role_name(self):
        spelled = [
            f"{name}:{line}: {text[:100]!r}"
            for name, source, model_facing in page_python()
            for line, text in python_role_words(source, model_facing)
        ]
        self.assertEqual(spelled, [], "\n".join(spelled))

    def test_the_configured_wording_uses_only_the_configured_names(self):
        """The wording files are configuration and may spell a name, but only
        one role-names.toml declares: a retired spelling (GM, Games Master) or
        a name left behind by a rename fails here."""
        names = settings.ROLE_NAMES
        allowed = {
            spelled
            for role in (names.human, names.ai)
            for spelled in (
                role.formal,
                role.formal_plural,
                role.informal,
                role.informal_plural,
            )
        }

        def values(table: object) -> Iterator[str]:
            if isinstance(table, dict):
                for value in table.values():
                    yield from values(value)
            elif isinstance(table, list):
                for value in table:
                    yield from values(value)
            elif isinstance(table, str):
                yield table

        stray = [
            f"{path.name}: {word!r} in {value!r}"
            for path in sorted((ROOT / "config").glob("*.toml"))
            for value in values(tomllib.loads(path.read_text(encoding="utf-8")))
            for word in ROLE_WORDS.findall(value)
            if word not in allowed
        ]
        self.assertEqual(stray, [], "\n".join(stray))


class GuardFindsWhatItShouldTest(SimpleTestCase):
    """The guards' own readers, so a green guard means something."""

    def test_a_template_name_outside_a_comment_is_found(self):
        source = (
            "{# the GM #}<p>Ask the Game Master</p>\n"
            "{% comment %}DM{% endcomment %}<!-- DMs -->\n"
            '<a href="{% url \'gm:chat\' %}" class="is_dm">x</a>\n'
            "{% menu_link 'gm:chat' 'GM' %}\n"
            "<p>the AI game master</p>\n"
        )
        self.assertEqual(
            [line for line, _text in template_role_words(source)], [1, 4, 5]
        )

    def test_a_script_string_is_found_and_comments_and_code_are_not(self):
        source = (
            "// the GM\n"
            "/* a DM */\n"
            "const pattern = /GM's/;\n"
            "const one = 'The GM';\n"
            "const two = `By ${roleName('ai', 'formal')}, a Game Master`;\n"
            "console.warn(`Could not ask after GM turn ${id}`);\n"
            "headers.get('X-GM-Turn');\n"
            'const three = "url // DM";\n'
        )
        self.assertEqual([line for line, _text in script_role_words(source)], [4, 5, 8])

    def test_a_python_string_is_found_and_docstrings_logs_and_prompts_are_not(self):
        source = (
            '"""The GM module."""\n'
            "import logging\n"
            "logger = logging.getLogger(__name__)\n"
            'PROMPT = "You are the Game Master"\n'
            "def refuse():\n"
            '    """Only a DM may."""\n'
            '    logger.warning("GM turn %s failed", 3)\n'
            '    return "only a Game Master can"\n'
            'HEADER = "X-GM-Turn"\n'
        )
        self.assertEqual([line for line, _text in python_role_words(source)], [4, 8])
        self.assertEqual(
            [line for line, _text in python_role_words(source, frozenset({"PROMPT"}))],
            [8],
        )


@override_settings(ROLE_NAMES=MADE_UP)
class RoleNameTagTest(SimpleTestCase):
    """The builtin tag reads the configuration at render time, with or
    without a request, and in an include that passes ``only``."""

    def test_every_form_of_both_roles(self):
        rendered = Template(
            '{% role_name "human" "formal" %}|{% role_name "human" "formal_plural" %}|'
            '{% role_name "human" "informal" %}|{% role_name "human" "informal_plural" %}|'
            '{% role_name "ai" "formal" %}|{% role_name "ai" "informal" %}'
        ).render(Context())
        self.assertEqual(
            rendered, "Table Keeper|Table Keepers|TK|TKs|Bot-Table Keeper|Bot-TK"
        )

    def test_a_name_can_be_a_tag_argument(self):
        rendered = Template(
            '{% role_name "human" "formal" as name %}{{ name|add:"\'s ruling" }}'
        ).render(Context())
        self.assertEqual(rendered, "Table Keeper&#x27;s ruling")

    def test_a_partial_included_with_only_still_names_the_role(self):
        rendered = render_to_string(
            "characters/_stated_total.html",
            {"dice": "3d4", "minimum": 3, "maximum": 12},
        )
        self.assertIn("3d4 rolled at the table (TK)", rendered)

    def test_an_unknown_role_or_form_fails_the_page(self):
        for source in (
            '{% role_name "robot" "formal" %}',
            '{% role_name "ai" "nickname" %}',
        ):
            with self.subTest(source=source), self.assertRaises(AttributeError):
                Template(source).render(Context())


@override_settings(ROLE_NAMES=MADE_UP)
class PagesReadTheConfiguredNamesTest(BaseTestCase):
    """The header badge, the profile's role checkbox, the menu link and the
    chat page show whatever the configuration names (#198)."""

    def test_the_header_badge_names_the_human_role_informally(self):
        self.login_dm()
        page = self.client.get(reverse("profile")).content.decode()
        self.assertIn('<span class="role-badge">TK</span>', page)

    def test_the_profile_role_checkbox_is_labelled_with_the_informal_name(self):
        dm = self.create_admin()
        self.login_as(dm)
        page = self.client.get(reverse("profile")).content.decode()
        self.assertIn('<label for="id_is_dm">TK</label>', page)

    def test_the_chat_page_names_the_ai_in_its_title_and_menu_link(self):
        self.login_dm()
        page = self.client.get(reverse("gm:chat")).content.decode()
        self.assertIn("<title>Bot-Table Keeper — Tarmar Studio</title>", page)
        self.assertRegex(page, rf'<a href="{reverse("gm:chat")}"[^>]*>Bot-TK</a>')

    def test_every_page_hands_scripts_the_names(self):
        self.login_dm()
        page = self.client.get(reverse("gm:chat")).content.decode()
        self.assertIn(
            '<script id="role-names" type="application/json">'
            '{"human": {"formal": "Table Keeper", "formal_plural": "Table Keepers", '
            '"informal": "TK", "informal_plural": "TKs"}, '
            '"ai": {"formal": "Bot-Table Keeper", "formal_plural": "Bot-Table Keepers", '
            '"informal": "Bot-TK", "informal_plural": "Bot-TKs"}}</script>',
            page,
        )
