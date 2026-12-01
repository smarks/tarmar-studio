"""The world section of the GM prompt is read from the canon (issue #919).

``SECTION_WORLD`` used to be a string in ``gm.engine``. It is canon, so it now
lives in the canon directory as ``gm-prompt/world.md`` and leaves this
repository with the rest of the canon. These tests pin the Tarmar world
section's text by hash, that a canon without the file still gets a world
section, that the default canon's digest has the shape every digest
has, that only a Game Master's prompt carries the GM-only background (#221),
and that the file is prompt text, never a reference page.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase

from battle.tests.magic_fixtures import DEFAULT_MAGIC_RULES
from common.test_helpers import (
    CANON_EXPECTATIONS,
    BaseTestCase,
    skip_unless_canon_expects,
    tracked_text_files,
)
from reference import search_index
from reference.paths import (
    CANON_CHARACTER_RULES_FILE_NAME,
    CANON_DIR_ENV,
    CANON_EQUIPMENT_CATALOG_FILE_NAME,
    CANON_EQUIPMENT_RULES_FILE_NAME,
    CANON_MAGIC_RULES_FILE_NAME,
    CANON_NAME,
    CANON_PROMPT_DIR_NAME,
    CANON_SKILL_RULES_FILE_NAME,
    CONTENT_DIR,
    DEFAULT_CANON_DIR,
    DEFAULT_CANON_NAME,
    DEFAULT_MAGIC_PROMPT_FILE,
    DM_RULES_DIR,
    PUBLIC_RULES_DIR,
    REPO_ROOT,
    TARMAR_CANON_NAME,
    WORLD_PROMPT_FILE,
    iter_content_markdown,
)

from .engine import (
    FALLBACK_WORLD_SECTION,
    GM_ONLY_HEADING,
    SECTION_GM_ONLY_BACKGROUND,
    SECTION_WORLD,
    SECTION_WORLD_FOR_PLAYERS,
    assemble_magic_section,
    gm_only_addendum,
    gm_only_background,
    load_magic_section,
    load_world_section,
    system_prompt,
    system_prompts_by_authority_and_mode,
    world_section_for_players,
)
from .retrieval import iter_corpus_files
from .turn_record import prompt_hash

# ``prompt_hash`` of the Tarmar canon's world section. Each hash it held
# before, oldest first, with the issue that changed it. Only the issue says
# why: the section is the Tarmar canon's and this repository is public, so
# nothing here restates it (#192).
#
# de171e51bd3263729c66a8c7ff4a90ed28d7eea43fe6c89e52e31a2a7a84c249: the old
# ``SECTION_WORLD`` constant byte for byte, as it stood in ``gm.engine`` on
# main at 84ba6c0 before it moved into the canon; changed by #221.
TARMAR_WORLD_SECTION_HASH = (
    "9f5d066058715c7fc41e0df54c1add952183598758c814e2dbdccc5c43115f97"
)

DEFAULT_WORLD_PROMPT_FILE = DEFAULT_CANON_DIR / CANON_PROMPT_DIR_NAME / "world.md"

# Names from the Tarmar canon's digest that must not leak into the default one.
# Each is on a public page; the canon's tests/expectations.json adds those that
# are not (issue #921).
TARMAR_PROPER_NOUNS = (
    "Tarmar",
    "Navel",
    "God King",
    "Splinter",
    "Maja",
    "Solberg",
    "Union",
    "Kalingarne",
    "Emporium",
    "Imperium",
    "Dragon Isles",
    "Northurn",
    "Wayfarer",
    "Pillars",
    "Kanu",
    "Qasha",
    "Eldfaxi",
    "Hurhelm",
    "Kingfort",
    "Stephen's World",
    "Endarkenment",
)


@skipUnless(CANON_NAME == TARMAR_CANON_NAME, "pins the Tarmar canon's digest")
class TarmarWorldSectionTest(SimpleTestCase):
    """The Tarmar canon's ``world.md`` is the pinned text.

    A change to it changes the production prompt, and with it the prompt
    snapshot every later turn records (``GMPromptSnapshot``), so it is made
    on purpose: update the hash, and add the old one to the list beside it
    with the issue that changed it and nothing more. It is not the real
    gate: the real one is ``GMPromptSnapshot`` after deploy, where the first
    turn's prompt hash shows whether production sent what was expected.
    """

    def test_the_world_section_is_the_pinned_text(self) -> None:
        self.assertEqual(prompt_hash(SECTION_WORLD), TARMAR_WORLD_SECTION_HASH)

    def test_the_world_section_has_a_gm_only_background(self) -> None:
        """So :class:`PlayerPromptsLeaveOutTheBackgroundTest` is not vacuous."""
        self.assertTrue(gm_only_background(SECTION_WORLD))


#: Pieces of an invented world section: its opening, a GM-only part with a
#: level-4 heading of its own, a level-3 subsection and the next level-2
#: section.
INVENTED_WORLD_HEAD = "## The World of the Test Marches\nHills and fords."
INVENTED_BACKGROUND = (
    f"{GM_ONLY_HEADING} (never state to players)\n"
    "The fords were cut by the river spirit.\n\n"
    "#### Its Name\nNobody living knows it."
)
INVENTED_PEOPLES = "### Peoples\nMostly shepherds."
INVENTED_NEXT_SECTION = "## GM Guidelines\nStart with the weather."


class GMOnlyBackgroundSplitTest(SimpleTestCase):
    """The world section, split for players and Game Masters (#221)."""

    def test_a_level_two_heading_after_it_ends_it(self) -> None:
        world = (
            f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_BACKGROUND}\n\n\n"
            f"{INVENTED_NEXT_SECTION}"
        )
        self.assertEqual(gm_only_background(world), INVENTED_BACKGROUND)
        self.assertEqual(
            world_section_for_players(world),
            f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_NEXT_SECTION}",
        )

    def test_a_sibling_subsection_after_it_stays_out_of_the_players_version(
        self,
    ) -> None:
        """It fails closed: a level-3 heading does not end the GM-only part."""
        world = (
            f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_BACKGROUND}\n\n"
            f"{INVENTED_PEOPLES}\n\n{INVENTED_NEXT_SECTION}"
        )
        self.assertEqual(
            gm_only_background(world), f"{INVENTED_BACKGROUND}\n\n{INVENTED_PEOPLES}"
        )
        self.assertEqual(
            world_section_for_players(world),
            f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_NEXT_SECTION}",
        )

    def test_a_second_heading_refuses_the_world(self) -> None:
        world = (
            f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_BACKGROUND}\n\n"
            f"{INVENTED_NEXT_SECTION}\n\n{GM_ONLY_HEADING}\nMore of it."
        )
        for split in (gm_only_background, world_section_for_players):
            with self.subTest(split=split.__name__):
                with self.assertRaisesRegex(
                    ValueError, re.escape(f"2 {GM_ONLY_HEADING!r}")
                ):
                    split(world)

    def test_an_indented_heading_is_found(self) -> None:
        indented = f"   {INVENTED_BACKGROUND}"
        world = f"{INVENTED_WORLD_HEAD}\n\n{indented}"
        self.assertEqual(gm_only_background(world), INVENTED_BACKGROUND)
        self.assertEqual(world_section_for_players(world), INVENTED_WORLD_HEAD)

    def test_a_last_subsection_runs_to_the_end(self) -> None:
        world = (
            f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_PEOPLES}\n\n{INVENTED_BACKGROUND}\n"
        )
        self.assertEqual(gm_only_background(world), INVENTED_BACKGROUND)
        self.assertEqual(
            world_section_for_players(world),
            f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_PEOPLES}",
        )

    def test_a_world_without_one_is_unchanged(self) -> None:
        world = f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_PEOPLES}"
        self.assertEqual(gm_only_background(world), "")
        self.assertEqual(world_section_for_players(world), world)
        self.assertEqual(gm_only_addendum(world), "")

    def test_a_deeper_heading_of_the_same_name_is_not_it(self) -> None:
        world = f"{INVENTED_WORLD_HEAD}\n\n#{GM_ONLY_HEADING}\nNot the one."
        self.assertEqual(gm_only_background(world), "")
        self.assertEqual(world_section_for_players(world), world)

    def test_the_addendum_carries_the_background_under_its_own_heading(self) -> None:
        world = f"{INVENTED_WORLD_HEAD}\n\n{INVENTED_BACKGROUND}"
        addendum = gm_only_addendum(world)
        self.assertTrue(addendum.startswith("## "))
        self.assertTrue(addendum.endswith(INVENTED_BACKGROUND))

    def test_the_default_canons_digest_splits(self) -> None:
        digest = load_world_section(DEFAULT_WORLD_PROMPT_FILE)
        background = gm_only_background(digest)
        self.assertTrue(background.startswith(GM_ONLY_HEADING))
        self.assertNotIn(GM_ONLY_HEADING, world_section_for_players(digest))
        self.assertTrue(digest.startswith(world_section_for_players(digest)))


class PlayerPromptsLeaveOutTheBackgroundTest(SimpleTestCase):
    """Under the loaded canon, only a Game Master's prompt has the background.

    A player who pressed was told the GM-only background when the prompt held
    it under an instruction not to (#221). Run under each canon.
    """

    def setUp(self) -> None:
        self.prompts = system_prompts_by_authority_and_mode()
        self.body_lines = [
            line
            for line in gm_only_background(SECTION_WORLD).splitlines()
            if line.strip()
        ]

    def test_the_loaded_canon_has_a_background(self) -> None:
        self.assertTrue(self.body_lines)
        self.assertTrue(SECTION_GM_ONLY_BACKGROUND)

    def test_no_player_prompt_carries_any_of_it(self) -> None:
        self.assertNotIn(GM_ONLY_HEADING, SECTION_WORLD_FOR_PLAYERS)
        for (is_game_master, mode), prompt in self.prompts.items():
            if is_game_master:
                continue
            for line in (GM_ONLY_HEADING, *self.body_lines):
                with self.subTest(mode=mode, line=line[:40]):
                    self.assertNotIn(line, prompt)

    def test_each_game_master_prompt_carries_it_once_after_the_shared_prompt(
        self,
    ) -> None:
        shared = system_prompt()
        for (is_game_master, mode), prompt in self.prompts.items():
            if not is_game_master:
                continue
            with self.subTest(mode=mode):
                self.assertEqual(prompt.count(SECTION_GM_ONLY_BACKGROUND), 1)
                self.assertEqual(prompt.count(GM_ONLY_HEADING), 1)
                self.assertGreater(
                    prompt.index(SECTION_GM_ONLY_BACKGROUND), len(shared)
                )
                self.assertTrue(prompt.startswith(shared))


def import_the_engine_on_a_test_canon(
    directory: Path,
    script: str,
    canon_json: str | None,
    prompt_files: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``script`` in a fresh process on a canon made in ``directory``.

    The canon carries the default canon's character, skill, equipment and
    magic rules files, which every canon must and the prompt sections are
    built from (issues #68, #70, #48), and under ``gm-prompt/`` only the
    files ``prompt_files`` names.

    Args:
        directory: An empty directory the canon is made in.
        script: Python source that imports ``gm.engine``.
        canon_json: The canon's ``canon.json``, or None for none (which makes
            an outside canon the Tarmar canon).
        prompt_files: Each ``gm-prompt/`` file's name and text; none when
            ``None``.

    Returns:
        The finished process.
    """
    canon_directory = directory / "canon"
    canon_directory.mkdir()
    (canon_directory / "scenario-seeds.md").write_text(
        "# Scenario Seeds\n", encoding="utf-8"
    )
    if canon_json is not None:
        (canon_directory / "canon.json").write_text(canon_json, encoding="utf-8")
    for rules_file_name in (
        CANON_CHARACTER_RULES_FILE_NAME,
        CANON_SKILL_RULES_FILE_NAME,
        CANON_EQUIPMENT_CATALOG_FILE_NAME,
        CANON_EQUIPMENT_RULES_FILE_NAME,
        CANON_MAGIC_RULES_FILE_NAME,
    ):
        shutil.copy(
            DEFAULT_CANON_DIR / rules_file_name, canon_directory / rules_file_name
        )
    prompt_directory = canon_directory / CANON_PROMPT_DIR_NAME
    for file_name, file_text in (prompt_files or {}).items():
        prompt_directory.mkdir(exist_ok=True)
        (prompt_directory / file_name).write_text(file_text, encoding="utf-8")
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != "PYTEST_CURRENT_TEST"
    }
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        env={**environment, CANON_DIR_ENV: str(canon_directory.resolve())},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


class WorldSectionFromCanonTest(SimpleTestCase):
    """Where the world section comes from, and what a canon without one gets."""

    def setUp(self) -> None:
        self.temporary_directory = Path(
            self.enterContext(tempfile.TemporaryDirectory())
        )

    def test_the_section_is_the_loaded_canons_file(self) -> None:
        self.assertEqual(WORLD_PROMPT_FILE, DM_RULES_DIR / "gm-prompt" / "world.md")
        self.assertTrue(WORLD_PROMPT_FILE.is_file())
        self.assertEqual(
            SECTION_WORLD, WORLD_PROMPT_FILE.read_text(encoding="utf-8").rstrip("\n")
        )

    def test_the_files_trailing_newlines_do_not_reach_the_prompt(self) -> None:
        world_file = self.temporary_directory / "world.md"
        world_file.write_text("## The World of Elsewhere\nText.\n\n", encoding="utf-8")
        self.assertEqual(
            load_world_section(world_file), "## The World of Elsewhere\nText."
        )

    def test_a_canon_without_the_file_gets_the_fallback(self) -> None:
        missing = self.temporary_directory / "world.md"
        with self.assertLogs("gm.engine", level="WARNING") as logged:
            self.assertEqual(
                load_world_section(missing, canon_name=DEFAULT_CANON_NAME),
                FALLBACK_WORLD_SECTION,
            )
        self.assertIn(str(missing), logged.output[0])
        self.assertTrue(FALLBACK_WORLD_SECTION.startswith("## The World\n"))
        self.assertNotIn("\n\n", FALLBACK_WORLD_SECTION)

    def test_the_tarmar_canon_without_the_file_is_an_error(self) -> None:
        """No fallback: it would quietly change the production prompt."""
        missing = self.temporary_directory / "world.md"
        with self.assertRaisesMessage(
            FileNotFoundError, f"The Tarmar canon has no world digest at {missing}"
        ):
            load_world_section(missing, canon_name=TARMAR_CANON_NAME)

    def test_a_directory_where_the_file_should_be_is_an_error(self) -> None:
        directory = self.temporary_directory / "world.md"
        directory.mkdir()
        with self.assertRaisesMessage(IsADirectoryError, "is not a file"):
            load_world_section(directory)

    def test_a_process_on_a_canon_without_the_file_starts_with_the_fallback(
        self,
    ) -> None:
        completed = import_the_engine_on_a_test_canon(
            self.temporary_directory,
            "from gm import engine\n"
            "assert engine.SECTION_WORLD == engine.FALLBACK_WORLD_SECTION\n"
            "assert engine.FALLBACK_WORLD_SECTION in engine.system_prompt()\n",
            canon_json='{"name": "default"}',
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_a_process_on_a_tarmar_canon_without_the_file_does_not_start(
        self,
    ) -> None:
        # The magic section is read first (#48), so the canon has one.
        completed = import_the_engine_on_a_test_canon(
            self.temporary_directory,
            "from gm import engine\n",
            canon_json=None,
            prompt_files={
                DEFAULT_MAGIC_PROMPT_FILE.name: DEFAULT_MAGIC_PROMPT_FILE.read_text(
                    encoding="utf-8"
                )
            },
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn(
            "FileNotFoundError: The Tarmar canon has no world digest", completed.stderr
        )


class DefaultCanonWorldDigestTest(SimpleTestCase):
    """The default canon's digest, checked whichever canon is loaded."""

    def setUp(self) -> None:
        self.digest = load_world_section(DEFAULT_WORLD_PROMPT_FILE)

    def test_the_default_canon_has_a_digest(self) -> None:
        self.assertTrue(DEFAULT_WORLD_PROMPT_FILE.is_file())
        self.assertNotEqual(self.digest, FALLBACK_WORLD_SECTION)

    def test_it_has_the_subsections_every_digest_has_in_order(self) -> None:
        headings = (
            "## The World of the Corran Reach",
            "### The Lands",
            "### The Powers",
            "### Peoples",
            f"{GM_ONLY_HEADING} (never state to players",
        )
        positions = [self.digest.index(heading) for heading in headings]
        self.assertEqual(positions, sorted(positions))
        self.assertTrue(self.digest.startswith(headings[0]))

    def test_it_names_nothing_from_the_tarmar_canon(self) -> None:
        for name in TARMAR_PROPER_NOUNS:
            with self.subTest(name=name):
                self.assertNotIn(name.lower(), self.digest.lower())

    @skip_unless_canon_expects("proper_nouns")
    def test_it_names_none_of_the_tarmar_canons_unpublished_names(self) -> None:
        for name in CANON_EXPECTATIONS["proper_nouns"]:
            with self.subTest(name=name):
                self.assertNotIn(name.lower(), self.digest.lower())


#: The text files the public may read: every page and data file under the
#: studio's own content tree and the default canon (#208).
PUBLIC_TEXT_SUFFIXES = (".md", ".json")


def public_text_files() -> list[Path]:
    """Every public page and data file: the content tree and the default canon."""
    return sorted(
        path
        for root in (CONTENT_DIR, DEFAULT_CANON_DIR)
        for path in root.rglob("*")
        if path.is_file() and path.suffix in PUBLIC_TEXT_SUFFIXES
    )


def names_a(name: str, text: str) -> bool:
    """Whether ``text`` names ``name`` as a word of its own, in any case.

    A whole word, so an ordinary word that merely begins with a name's letters
    (a mine's pithead) is not taken for it; a name's other forms are listed in
    the canon's ``proper_nouns`` beside it.
    """
    return re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE) is not None


class UnpublishedNamesStayOffPublicTextTest(SimpleTestCase):
    """No public page, default canon page, default prompt section or other
    tracked file names one of the Tarmar canon's unpublished names (#208,
    #192), as :class:`DefaultCanonWorldDigestTest` holds the default
    digest."""

    def test_the_public_text_files_are_found(self) -> None:
        files = public_text_files()
        self.assertIn(PUBLIC_RULES_DIR / "magic" / "true-magic.md", files)
        self.assertIn(DEFAULT_CANON_DIR / "magic-mechanics" / "true-magic.md", files)
        self.assertIn(DEFAULT_CANON_DIR / "nav.json", files)

    def test_a_name_is_found_as_a_word_and_not_inside_one(self) -> None:
        self.assertTrue(names_a("Corran", "the corran reach"))
        self.assertTrue(names_a("Corran", "Corran's shore"))
        self.assertFalse(names_a("Corran", "Corrans"))
        self.assertFalse(names_a("Corran", "the Corranreach"))

    @skip_unless_canon_expects("proper_nouns")
    def test_no_public_page_or_default_canon_file_names_one(self) -> None:
        for path in public_text_files():
            text = path.read_text(encoding="utf-8")
            for name in CANON_EXPECTATIONS["proper_nouns"]:
                with self.subTest(path=path.relative_to(REPO_ROOT), name=name):
                    self.assertFalse(names_a(name, text))

    def test_the_tracked_text_files_are_found(self) -> None:
        files = {path for path, _text in tracked_text_files()}
        self.assertIn(REPO_ROOT / "gm" / "engine.py", files)
        self.assertIn(REPO_ROOT / "config" / "characters-refusals.toml", files)
        self.assertIn(PUBLIC_RULES_DIR / "magic" / "true-magic.md", files)
        self.assertNotIn(REPO_ROOT / "static" / "images" / "maja-island.png", files)

    @skip_unless_canon_expects("proper_nouns")
    def test_no_tracked_file_names_one(self) -> None:
        """Not only the pages: a comment, a test or a document names none."""
        naming = [
            (str(path.relative_to(REPO_ROOT)), name)
            for path, text in tracked_text_files()
            for name in CANON_EXPECTATIONS["proper_nouns"]
            if names_a(name, text)
        ]
        self.assertEqual(naming, [])

    @skip_unless_canon_expects("proper_nouns")
    def test_the_default_canons_prompt_names_none(self) -> None:
        sections = {
            "magic": assemble_magic_section(
                load_magic_section(DEFAULT_MAGIC_PROMPT_FILE), DEFAULT_MAGIC_RULES
            ),
            "world": load_world_section(DEFAULT_WORLD_PROMPT_FILE),
        }
        for section_name, text in sections.items():
            for name in CANON_EXPECTATIONS["proper_nouns"]:
                with self.subTest(section=section_name, name=name):
                    self.assertFalse(names_a(name, text))


class PromptTextIsNotAPageTest(BaseTestCase):
    """``gm-prompt/`` is prompt text: not indexed, retrieved or served."""

    PAGE_PATH = "dm-rules/gm-prompt/world"

    def test_content_iteration_leaves_the_prompt_directory_out(self) -> None:
        content_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        canon_directory = content_root / "dm-rules"
        (canon_directory / "gm-prompt").mkdir(parents=True)
        (canon_directory / "gm-prompt" / "world.md").write_text(
            "## The World\n", encoding="utf-8"
        )
        (canon_directory / "scenario-seeds.md").write_text(
            "# Scenario Seeds\n", encoding="utf-8"
        )
        sources = [
            path.as_posix() for path, _file in iter_content_markdown(content_root)
        ]
        self.assertEqual(sources, ["dm-rules/scenario-seeds.md"])

    def test_the_loaded_canons_prompt_is_in_no_corpus_or_index(self) -> None:
        sources = [source for source, _file in iter_corpus_files(CONTENT_DIR)]
        self.assertTrue(any(source.startswith("dm-rules/") for source in sources))
        self.assertFalse(
            [source for source in sources if source.startswith("dm-rules/gm-prompt/")]
        )
        self.assertNotIn(self.PAGE_PATH, search_index.build_index())

    def test_the_reference_view_does_not_serve_it(self) -> None:
        self.login_as(self.create_dm())
        response = self.client.get(f"/tarmar/reference/{self.PAGE_PATH}/")
        self.assertContains(response, "Content not found")
        self.assertNotContains(response, GM_ONLY_HEADING.lstrip("#").strip())
