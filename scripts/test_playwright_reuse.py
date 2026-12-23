"""The browser suite never reuses a server it did not start (issue #438).

A dev server started by hand calls whatever Ollama its environment or ``.env``
names, ``localhost:11434`` by default: on the Mac Studio, production's shared
host. Playwright reusing one would put the GM specs on it.
"""

import json
import os
import subprocess
from pathlib import Path

import httpx
import pytest

from common.services import ollama_client

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
# Prints the servers the config starts under the environment it is given.
READ_SERVERS = (
    "const config = require('./playwright.config.js');"
    "console.log(JSON.stringify(config.webServer));"
)
# Each variable the config reads to choose how it starts its servers.
CI_ENV = "CI"
E2E_PORT_ENV = "E2E_PORT"
# The runs a config is read for: a Mac on the default port, a worktree or the
# gate on a port of its own, and CI.
RUNS = {
    "default port": {},
    "own port": {E2E_PORT_ENV: "8290"},
    "CI": {CI_ENV: "true", E2E_PORT_ENV: "8290"},
}


def web_servers(overrides: dict[str, str]) -> list[dict[str, object]]:
    """The servers ``playwright.config.js`` starts, with ``overrides`` set.

    Read with neither variable set from outside, then with ``overrides``.
    """
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in (CI_ENV, E2E_PORT_ENV)
    }
    environment.update(overrides)
    printed = subprocess.run(
        ["node", "-e", READ_SERVERS],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(printed.stdout)


@pytest.mark.parametrize("overrides", RUNS.values(), ids=RUNS.keys())
def test_no_server_is_reused(overrides: dict[str, str]) -> None:
    servers = web_servers(overrides)
    assert servers
    assert [server["reuseExistingServer"] for server in servers] == [False] * len(
        servers
    )


@pytest.mark.parametrize("overrides", RUNS.values(), ids=RUNS.keys())
def test_the_app_is_pointed_at_the_fake_ollama_it_starts(
    overrides: dict[str, str],
) -> None:
    fake_ollama, app = web_servers(overrides)
    origin = httpx.URL(app["env"][ollama_client.BASE_URL_ENV])
    assert origin.port == httpx.URL(fake_ollama["url"]).port
    assert origin.port != httpx.URL(ollama_client.DEFAULT_BASE_URL).port
