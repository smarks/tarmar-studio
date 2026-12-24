"""Project-wide pytest configuration.

Three things here: the unit suite must not talk to Ollama, it must not
inherit the git, deploy or proxy variables of whatever process started it,
and it hashes passwords with a cheap hasher.
"""

import os
from collections.abc import Iterator

import pytest
from django.conf import settings
from django.contrib.auth.hashers import get_hashers

from common import ollama_guard
from common.services import ollama_client

REFUSAL_OUTLIVED = (
    "This test ended with a format refusal still remembered for {remembered}. "
    "Make it with common.test_helpers.format_refusal, which forgets it (#433)."
)

INHERITED_VARIABLE_PREFIXES: tuple[str, ...] = ("GIT_", "TARMAR_")

# Inputs a run is meant to inherit despite the prefix. ``TARMAR_CANON_DIR``
# chooses which canon every dm-rules reader serves (issue #917); the suite has
# to be runnable against an outside canon, so it is configuration, not a stray
# deploy variable.
PRESERVED_VARIABLE_NAMES: frozenset[str] = frozenset({"TARMAR_CANON_DIR"})

# Proxies httpx and urllib read from the environment, in any case. Through one,
# a call connects to the proxy, not to Ollama's port, so the suite's Ollama
# guard (common.ollama_guard) would not see it (#438).
PROXY_VARIABLE_NAMES: frozenset[str] = frozenset(
    {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}
)

# Set to "*" for the run, so httpx uses no proxy at all, and an environment
# that names a proxy setting stops urllib's getproxies(), which httpx asks,
# from falling back on macOS's System Settings proxies (httpx 0.28.1,
# httpx/_utils.py lines 33-56). Any other spelling of the name is removed.
NO_PROXY_VARIABLE = "NO_PROXY"
NO_PROXY_EVERYWHERE = "*"

# The hashers the unit suite stores passwords with (issue #492). Production
# keeps Django's default, PBKDF2 at 1.2 million iterations, about 0.16 s of
# CPU per hash on the Mac Studio; every user a test makes paid it, and that was
# two thirds of the suite's CPU (2266 s of user time down to 725 s, measured
# 2026-12-24). No test here is about the hashing itself, and Django's own
# testing guide recommends this. The browser suite's dev server is not run by
# pytest and keeps the production hasher.
TEST_PASSWORD_HASHERS: list[str] = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def pytest_configure(config: pytest.Config) -> None:
    """Give the suite :data:`TEST_PASSWORD_HASHERS` before any test hashes.

    Set here rather than in ``settings.py``, so no server, production or the
    browser suite's, can ever start with it. Django caches the hashers it
    built; the cache is cleared so one warmed before this ran cannot keep
    PBKDF2 on a worker.
    """
    settings.PASSWORD_HASHERS = TEST_PASSWORD_HASHERS
    get_hashers.cache_clear()


def remove_inherited_environment_variables() -> list[str]:
    """Delete every inherited ``GIT_*``, ``TARMAR_*`` and proxy name, then
    set :data:`NO_PROXY_VARIABLE` to :data:`NO_PROXY_EVERYWHERE`.

    Names in :data:`PRESERVED_VARIABLE_NAMES` are kept. A proxy name is one of
    :data:`PROXY_VARIABLE_NAMES` in any case, or :data:`NO_PROXY_VARIABLE` in
    any other case.

    Returns:
        The names removed, in the order ``os.environ`` listed them.
    """
    removed_variable_names = [
        name
        for name in list(os.environ)
        if (
            name.startswith(INHERITED_VARIABLE_PREFIXES)
            and name not in PRESERVED_VARIABLE_NAMES
        )
        or name.upper() in PROXY_VARIABLE_NAMES
        or (name.upper() == NO_PROXY_VARIABLE and name != NO_PROXY_VARIABLE)
    ]
    for variable_name in removed_variable_names:
        del os.environ[variable_name]
    os.environ[NO_PROXY_VARIABLE] = NO_PROXY_EVERYWHERE
    return removed_variable_names


# Done at import as well as in the fixture below, because conftest is imported
# before collection imports any test module, and so before a module-level
# statement in one of them could start a subprocess.
remove_inherited_environment_variables()


@pytest.fixture(autouse=True, scope="session")
def without_inherited_environment_variables() -> None:
    """Keep the surrounding process's git and deploy variables out of the suite.

    Git exports ``GIT_DIR`` to its hooks -- and ``GIT_INDEX_FILE``,
    ``GIT_WORK_TREE`` and ``GIT_PREFIX`` from a linked worktree -- so the suite
    the pre-commit hook runs inherits them, as does every subprocess a test
    starts. They take precedence over both ``git -C <dir>`` and the process's
    working directory, so a throwaway repository built under ``tmp_path`` acts
    on the repository being committed instead. On 2026-09-25 that put
    ``core.bare=true`` and a test identity into Spencer's own checkout, staged a
    stub ``manage.py`` in its index, and authored six real commits as the
    identity ``scripts/test_gate.py`` gives its temporary checkout (#725).

    ``TARMAR_*`` goes for the second reason ``deploy.sh`` gave: it runs this
    suite as its verification step, having re-executed itself with
    ``TARMAR_DEPLOY_PULLED=1`` and ``TARMAR_DEPLOY_LOCKED=1`` exported, and
    inherited those told a throwaway deploy it had already pulled (#576). The
    other ``TARMAR_*`` names ``deploy.sh`` and the settings read -- profile,
    app directory, dotenv path -- are inputs the tests set for themselves, so
    clearing an ambient one only makes a run more repeatable.

    The proxy variables go, and every host is exempt from any proxy, so that no
    call can route around the Ollama guard below by way of one (#438).

    Three modules used to carry a copy of this fixture each, added one at a
    time as each was bitten. Nothing is restored afterwards: the variables were
    never meant for this process, and a session fixture's teardown runs after
    the last test anyway.
    """
    remove_inherited_environment_variables()


@pytest.fixture(autouse=True)
def ollama_is_unreachable() -> Iterator[None]:
    """Refuse every un-mocked Ollama call, and fail the test that made one.

    A GM turn used to make a second, structured call through
    `ollama_client.chat` on every `/tarmar/gm/stream/` request. The GM view
    tests mocked `stream_chat` for the reply but not that second call, so
    roughly thirty of them were opening a real socket to
    `localhost:11434` and sitting on `CHAT_TIMEOUT`'s ten-second connect
    budget before the caller's `except Exception` swallowed the failure. Ten
    seconds each is most of the suite's wall time.

    Worse than slow, it made the result depend on the machine: a developer
    with Ollama running got a live model deciding what the ledger recorded,
    where CI got a refused connection. Same test, two different code paths.
    On the Mac Studio that live model is production's.

    `common.ollama_guard` holds the guard and says what it covers.
    `manage.py test` refuses to run, because it would skip this fixture
    (#438).
    """
    with ollama_guard.ollama_refused():
        yield


@pytest.fixture(autouse=True)
def no_format_refusal_outlives_its_test() -> Iterator[None]:
    """Fail a test that ends with a ``format`` refusal still remembered.

    ``ollama_client`` remembers a runner that refused structured output for
    the process (tarmar-studio #251), so a refusal one test leaves behind
    sends a later test's structured call straight to its fallback (#433).
    ``common.test_helpers.format_refusal`` forgets the refusal it makes when
    its test ends, and a test's own cleanups run before this teardown; a
    refusal made any other way is caught here. The memory is cleared before
    the failure, so one leak fails one test, not every test after it.
    """
    yield
    remembered = ollama_client.format_refusals()
    if remembered:
        ollama_client.forget_format_refusals()
        pytest.fail(REFUSAL_OUTLIVED.format(remembered=remembered))
