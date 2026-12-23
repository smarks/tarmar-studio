"""The suite's Ollama guard refuses every path to a real host (#438).

Each probe runs inside a guard of its own, nested in the one conftest puts
around every test, with a tripwire beneath it in place of the real socket
connect. A path the guard missed trips the wire instead of reaching the
Ollama on this machine, so a broken guard fails these tests and never makes
a real call.
"""

import errno
import re
import socket
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

import httpx
from django.test import SimpleTestCase

from common import ollama_guard
from common.services import ollama_client
from gm import retrieval, warmup

# Bound at import, before the conftest's guard replaces the name for a test.
REAL_OPEN_STREAM = ollama_client.open_stream

DEFAULT_ORIGIN = ollama_client.DEFAULT_BASE_URL
DEFAULT_PORT = httpx.URL(DEFAULT_ORIGIN).port
CALL_TIMEOUT = httpx.Timeout(1.0)


def _tripwire(_connection: socket.socket, address: object) -> None:
    """Stand in for the real connect: reaching it means the guard missed."""
    raise AssertionError(f"the real socket connect was reached for {address}")


@contextmanager
def guarded() -> Iterator[None]:
    """A guard of its own over a tripwire, so a miss never reaches Ollama."""
    with (
        patch.object(socket.socket, "connect", _tripwire),
        patch.object(socket.socket, "connect_ex", _tripwire),
        ollama_guard.ollama_refused(),
    ):
        yield


class EveryPathToOllamaIsRefusedTest(SimpleTestCase):
    """Each way the code reaches Ollama is refused and recorded."""

    def assert_refused_at_the_socket(self) -> None:
        """Every refusal so far was a connect to the default origin's port."""
        calls = ollama_guard.take_refused()
        self.assertTrue(calls)
        for call in calls:
            self.assertRegex(call, rf"^connect .*\b{DEFAULT_PORT}\b")

    def test_listing_models_is_refused(self):
        # list_models calls httpx.get, which the client's opener never sees.
        with guarded():
            with self.assertRaises(httpx.ConnectError):
                ollama_client.list_models(base_url=DEFAULT_ORIGIN)
            self.assert_refused_at_the_socket()

    def test_a_bare_httpx_post_is_refused(self):
        with guarded():
            with self.assertRaises(httpx.ConnectError):
                httpx.post(f"{DEFAULT_ORIGIN}/api/chat", json={}, timeout=CALL_TIMEOUT)
            self.assert_refused_at_the_socket()

    def test_a_streamed_chat_is_refused_at_the_opener(self):
        with guarded():
            tokens = ollama_client.stream_chat("model", [], base_url=DEFAULT_ORIGIN)
            with self.assertRaises(httpx.ConnectError):
                next(tokens)
            self.assertEqual(
                ollama_guard.take_refused(), [f"POST {DEFAULT_ORIGIN}/api/chat"]
            )

    def test_the_real_opener_patched_back_is_refused(self):
        # A test that talks to a stand-in patches the real opener back; aimed
        # at a real origin, it is still refused.
        with guarded(), patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM):
            with (
                self.assertRaises(httpx.ConnectError),
                ollama_client.open_stream(
                    "POST",
                    f"{DEFAULT_ORIGIN}/api/chat",
                    json={},
                    timeout=CALL_TIMEOUT,
                    extensions={},
                ),
            ):
                pass
            self.assert_refused_at_the_socket()

    def test_an_embedding_is_refused_at_the_opener(self):
        # gm.retrieval embeds through the client's opener (#315), not a client
        # of its own, so the opener is the layer that refuses it.
        with guarded():
            with self.assertRaises(httpx.ConnectError):
                retrieval.embed_texts(["a"], model="model", base_url=DEFAULT_ORIGIN)
            self.assertEqual(
                ollama_guard.take_refused(), [f"POST {DEFAULT_ORIGIN}/api/embed"]
            )

    def test_a_client_built_by_hand_is_refused_at_the_socket(self):
        # Code that builds its own client never meets the opener.
        with (
            guarded(),
            httpx.Client(base_url=DEFAULT_ORIGIN, timeout=CALL_TIMEOUT) as client,
        ):
            with self.assertRaises(httpx.ConnectError):
                client.post("/api/embed", json={})
            self.assert_refused_at_the_socket()

    def test_the_warm_up_client_is_refused(self):
        with (
            guarded(),
            warmup.create_client(DEFAULT_ORIGIN, read_timeout=1.0) as client,
        ):
            with self.assertRaises(httpx.ConnectError):
                client.get("/api/tags")
            self.assert_refused_at_the_socket()

    def test_urllib_is_refused(self):
        with guarded():
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(f"{DEFAULT_ORIGIN}/api/tags", timeout=1.0)
            self.assert_refused_at_the_socket()

    def test_connect_ex_is_answered_with_a_refusal(self):
        with guarded(), socket.socket() as connection:
            answer = connection.connect_ex(("127.0.0.1", DEFAULT_PORT))
            self.assertEqual(answer, errno.ECONNREFUSED)
            self.assertEqual(
                ollama_guard.take_refused(),
                [f"connect_ex ('127.0.0.1', {DEFAULT_PORT})"],
            )


class ARefusedCallFailsItsTestTest(SimpleTestCase):
    """A refusal the code swallowed still fails the test that made it."""

    def test_a_refusal_left_in_the_record_fails_the_block(self):
        with self.assertRaisesRegex(AssertionError, "reached for Ollama 1 time"):
            with guarded():
                try:
                    next(
                        ollama_client.stream_chat("model", [], base_url=DEFAULT_ORIGIN)
                    )
                except httpx.ConnectError:
                    pass  # what a caller that falls back does
        self.assertEqual(ollama_guard.take_refused(), [])

    def test_each_layer_s_swallowed_refusal_fails_the_block_alike(self):
        """The opener's refusal of an embedding and the socket's refusal of a
        bare post are recorded the same way, and each fails the block that
        swallowed it, naming the call. A host name can resolve to more than
        one address, and the socket refuses each it tries."""
        calls = {
            "the opener": (
                lambda: retrieval.embed_texts(
                    ["a"], model="model", base_url=DEFAULT_ORIGIN
                ),
                re.escape(f"POST {DEFAULT_ORIGIN}/api/embed"),
            ),
            "the socket": (
                lambda: httpx.post(
                    f"{DEFAULT_ORIGIN}/api/embed", json={}, timeout=CALL_TIMEOUT
                ),
                rf"connect \(.*\b{DEFAULT_PORT}\b.*\)",
            ),
        }
        for layer, (call, named) in calls.items():
            with self.subTest(layer=layer):
                with self.assertRaisesRegex(
                    AssertionError,
                    rf"reached for Ollama \d+ time\(s\) and was refused: .*{named}",
                ):
                    with guarded():
                        try:
                            call()
                        except httpx.ConnectError:
                            pass  # what a caller that falls back does
                self.assertEqual(ollama_guard.take_refused(), [])

    def test_the_record_is_cleared_when_the_block_fails(self):
        with self.assertRaisesRegex(ValueError, "the test's own failure"), guarded():
            with self.assertRaises(httpx.ConnectError):
                ollama_client.list_models(base_url=DEFAULT_ORIGIN)
            raise ValueError("the test's own failure")
        self.assertEqual(ollama_guard.take_refused(), [])


class OnlyOllamaPortsAreRefusedTest(SimpleTestCase):
    """The guard knows the real hosts by port and leaves a stand-in alone."""

    def test_the_default_and_configured_origins_ports(self):
        environ = {ollama_client.BASE_URL_ENV: "http://gpu-box:8080"}
        self.assertEqual(
            ollama_guard.ollama_ports(environ), frozenset({DEFAULT_PORT, 8080})
        )

    def test_an_origin_without_a_port_is_its_schemes(self):
        environ = {ollama_client.BASE_URL_ENV: "https://ollama.example"}
        self.assertEqual(
            ollama_guard.ollama_ports(environ),
            frozenset({DEFAULT_PORT, ollama_guard.SCHEME_PORTS["https"]}),
        )

    def test_an_origin_without_a_scheme_is_refused_by_name(self):
        environ = {ollama_client.BASE_URL_ENV: "localhost:11434"}
        with self.assertRaisesMessage(ValueError, ollama_client.BASE_URL_ENV):
            ollama_guard.ollama_ports(environ)

    def test_a_local_stand_in_still_answers(self):
        # The conftest's guard is in place here, with the real connect under it.
        with socket.create_server(("127.0.0.1", 0)) as listener:
            address = listener.getsockname()
            with socket.socket() as connection:
                connection.connect(address)
            with socket.socket() as connection:
                self.assertEqual(connection.connect_ex(address), 0)
        self.assertEqual(ollama_guard.take_refused(), [])
