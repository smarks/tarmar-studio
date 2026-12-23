"""Keep the unit suite away from every real Ollama host (tarmar-studio #438).

The suite must never reach a real Ollama. On the Mac Studio the default
origin is the shared host production's AI-Game Master runs on, and loading
another model there evicts production's. The root ``conftest.py`` runs every
test inside :func:`ollama_refused`. ``manage.py test`` does not load that
conftest, so :mod:`common.pytest_only_runner` refuses to run the suite at all
rather than run it unguarded.

Two layers, one record:

- ``ollama_client.open_stream``, the client's one connection opener, is
  refused outright: a streamed chat, a chat, and an embedding
  (``gm.retrieval`` embeds through ``ollama_client.post_within``, #315). It
  is the seam a test patches back with the real opener when it talks to a
  local stand-in such as :class:`common.test_helpers.StallingOllama`.
- Every socket connection to an Ollama origin's port is refused, whatever
  opens it: ``list_models``' ``httpx.get``, ``httpx.post``, an
  ``httpx.Client`` such as the one ``gm.warmup`` builds, the real opener a
  test patched back, ``urllib``. A stand-in listens on a port the operating
  system chose for it, so it is untouched.

Each refusal is recorded as well as raised. Code that makes a model call
often catches the error and falls back, which would let a test that reached
for Ollama pass; :func:`ollama_refused` fails that test instead. A test that
means to make a refused call reads the record back with
:func:`take_refused`.
"""

import errno
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import NoReturn
from unittest.mock import patch

import httpx

from common.services import ollama_client

REFUSAL = "Ollama is not reachable from the unit suite"

UNMOCKED = (
    "This test reached for Ollama {count} time(s) and was refused: {calls}. "
    "Mock the model; the suite never calls a real one (#438)."
)

NO_SCHEME = (
    "{variable} must start with http:// or https://, not {origin!r}: the suite "
    "cannot tell which port to keep it away from."
)

# The port an origin with none of its own is served on.
SCHEME_PORTS: Mapping[str, int] = {"http": 80, "https": 443}

# What ``socket.connect`` takes: a host and port tuple, or a path.
type SocketAddress = tuple[object, ...] | str | bytes

_refused: list[str] = []


def ollama_ports(environ: Mapping[str, str] | None = None) -> frozenset[int]:
    """The ports of the Ollama origins this process could reach.

    The client's default origin and the one the environment configures. Read
    from the environment rather than ``settings.OLLAMA_BASE_URL``, because a
    test overrides that setting to point the client at a stand-in, while the
    environment names the real host.

    Args:
        environ: The environment to read; ``os.environ`` when omitted.

    An origin that names no port is refused on its scheme's, so every
    connection on that port fails for the whole run: ``https://box`` closes
    443 to every host.

    Returns:
        Each origin's port, or its scheme's when it names none.

    Raises:
        ValueError: When the configured origin names no ``http`` or ``https``
            scheme, such as ``localhost:11434``.
    """
    origins = (
        ollama_client.DEFAULT_BASE_URL,
        ollama_client.base_url_from_environ(environ),
    )
    return frozenset(_port(httpx.URL(origin)) for origin in origins)


def _port(url: httpx.URL) -> int:
    """``url``'s port, or its scheme's when it names none."""
    if url.scheme not in SCHEME_PORTS:
        raise ValueError(
            NO_SCHEME.format(variable=ollama_client.BASE_URL_ENV, origin=str(url))
        )
    return url.port or SCHEME_PORTS[url.scheme]


def take_refused() -> list[str]:
    """The calls refused since the last take, which clears the record.

    Returns:
        One line per refused call, in the order they were made.
    """
    calls = list(_refused)
    _refused.clear()
    return calls


def _refuse_stream(method: str, url: str, **_options: object) -> NoReturn:
    """Stand in for ``ollama_client.open_stream`` as an absent server would."""
    _refused.append(f"{method} {url}")
    raise httpx.ConnectError(REFUSAL)


def _reaches_ollama(address: SocketAddress, ports: frozenset[int]) -> bool:
    """Whether a socket ``address`` is an internet one on an Ollama port."""
    return isinstance(address, tuple) and len(address) >= 2 and address[1] in ports


@contextmanager
def ollama_refused() -> Iterator[None]:
    """Refuse every call to Ollama inside the block; fail if one was made.

    Raises:
        AssertionError: On leaving the block normally, when a call was refused
            inside it and not taken back with :func:`take_refused`.
    """
    ports = ollama_ports()
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def connect(connection: socket.socket, address: SocketAddress) -> None:
        if _reaches_ollama(address, ports):
            _refused.append(f"connect {address}")
            raise ConnectionRefusedError(errno.ECONNREFUSED, REFUSAL)
        real_connect(connection, address)

    def connect_ex(connection: socket.socket, address: SocketAddress) -> int:
        if _reaches_ollama(address, ports):
            _refused.append(f"connect_ex {address}")
            return errno.ECONNREFUSED
        return real_connect_ex(connection, address)

    with (
        patch.object(ollama_client, "open_stream", _refuse_stream),
        patch.object(socket.socket, "connect", connect),
        patch.object(socket.socket, "connect_ex", connect_ex),
    ):
        try:
            yield
        finally:
            calls = take_refused()
    if calls:
        raise AssertionError(UNMOCKED.format(count=len(calls), calls="; ".join(calls)))
