"""Tests for the Ollama HTTP client (issue #103).

``common/services/*`` was excluded from the coverage gate, so
``stream_chat``'s line-by-line JSONL parsing -- content extraction, blank
line skipping, and early exit on a ``done`` frame -- ran only against a real
Ollama server and was never covered by the test suite (every call site mocks
``ollama_client.stream_chat`` itself). These tests exercise that parsing
directly against a mocked ``open_stream``, plus the client's error and
timeout propagation, now that the exclusion has been lifted.
"""

import json
import threading
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

import httpx
from django.test import TestCase, override_settings

from common.services import ollama_client
from common.test_helpers import (
    ACT_ONCE_SET_SECONDS,
    RUNNER_FAILED_ERROR,
    STAND_IN_HOLD_SECONDS,
    STAND_IN_TIMEOUT,
    FakeMonotonicClock,
    HandFiredDeadlines,
    StallingOllama,
    client_clock,
    format_refusal,
)

# The suite's conftest replaces open_stream for every test; the deadline
# tests below need a real socket (issue #887), so they take the real one,
# captured at import, before any fixture runs.
REAL_OPEN_STREAM = ollama_client.open_stream


def _fake_stream_response(lines: list[str], *, http_error: bool = False) -> MagicMock:
    """Build a fake httpx streaming response yielding the given raw lines."""
    resp = MagicMock()
    resp.iter_lines.return_value = iter(lines)
    if http_error:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "error", request=MagicMock(), response=resp
        )
    else:
        resp.raise_for_status.return_value = None
    return resp


def _wire_stream(mock_stream: MagicMock, resp: MagicMock) -> None:
    """Make the ``open_stream(...)`` mock behave as a context manager.

    A bare MagicMock's ``__exit__`` returns a truthy MagicMock, which would
    suppress any exception raised inside the ``with`` block -- so it must be
    pinned to a falsy value explicitly.
    """
    mock_stream.return_value.__enter__.return_value = resp
    mock_stream.return_value.__exit__.return_value = False


# How long a refusal of ``format`` is trusted in these tests; the production
# default lives in gm.model_config.
KEPT_SECONDS = 600


class StreamChatTest(TestCase):
    @patch("common.services.ollama_client.open_stream")
    def test_yields_content_and_skips_blank_and_contentless_lines(self, mock_stream):
        lines = [
            "",  # blank line: skipped outright
            json.dumps({"message": {"content": "Hello"}}),
            json.dumps({"message": {}}),  # no content key: yields nothing
            json.dumps({"message": {"content": " world"}, "done": True}),
        ]
        _wire_stream(mock_stream, _fake_stream_response(lines))

        result = list(
            ollama_client.stream_chat("llama3", [{"role": "user", "content": "hi"}])
        )

        self.assertEqual(result, ["Hello", " world"])

    @patch("common.services.ollama_client.open_stream")
    def test_stops_at_done_without_consuming_further_lines(self, mock_stream):
        lines = [
            json.dumps({"message": {"content": "a"}, "done": True}),
            json.dumps({"message": {"content": "should never appear"}}),
        ]
        _wire_stream(mock_stream, _fake_stream_response(lines))

        result = list(ollama_client.stream_chat("llama3", []))

        self.assertEqual(result, ["a"])

    @patch("common.services.ollama_client.open_stream")
    def test_on_done_hears_how_the_reply_ended(self, mock_stream):
        """``done_reason`` reaches the caller (tarmar-studio #251)."""
        for sent, heard in (
            ({"done_reason": "length"}, ollama_client.DONE_REASON_LENGTH),
            ({"done_reason": "stop"}, "stop"),
            ({}, ""),
        ):
            with self.subTest(sent=sent):
                lines = [
                    json.dumps({"message": {"content": "a"}}),
                    json.dumps({"message": {"content": ""}, "done": True, **sent}),
                ]
                _wire_stream(mock_stream, _fake_stream_response(lines))
                ended: list[str] = []

                tokens = list(
                    ollama_client.stream_chat("llama3", [], on_done=ended.append)
                )

                self.assertEqual(tokens, ["a"])
                self.assertEqual(ended, [heard])

    @patch("common.services.ollama_client.open_stream")
    def test_an_error_line_after_the_200_is_raised(self, mock_stream):
        """Ollama reports a failure inside a begun stream as a line of its own
        (tarmar-studio #251); read past, the reply ended short and quietly."""
        lines = [
            json.dumps({"message": {"content": "The door"}}),
            json.dumps({"error": "llama runner process has terminated"}),
            json.dumps({"message": {"content": "never read"}, "done": True}),
        ]
        _wire_stream(mock_stream, _fake_stream_response(lines))
        tokens: list[str] = []
        ended: list[str] = []

        with self.assertRaisesRegex(
            ollama_client.StreamReportedError, "llama runner process has terminated"
        ):
            for token in ollama_client.stream_chat("llama3", [], on_done=ended.append):
                tokens.append(token)

        self.assertEqual(tokens, ["The door"])
        self.assertEqual(ended, [])

    @patch("common.services.ollama_client.open_stream")
    def test_an_error_line_before_any_token_is_raised(self, mock_stream):
        _wire_stream(
            mock_stream, _fake_stream_response([json.dumps({"error": "out of memory"})])
        )

        with self.assertRaisesRegex(ollama_client.StreamReportedError, "out of memory"):
            list(ollama_client.stream_chat("llama3", []))

    @patch("common.services.ollama_client.open_stream")
    def test_on_done_is_not_called_for_a_stream_that_never_finished(self, mock_stream):
        lines = [json.dumps({"message": {"content": "a"}})]
        _wire_stream(mock_stream, _fake_stream_response(lines))
        ended: list[str] = []

        list(ollama_client.stream_chat("llama3", [], on_done=ended.append))

        self.assertEqual(ended, [])

    @patch("common.services.ollama_client.open_stream")
    def test_raises_on_http_error_status(self, mock_stream):
        _wire_stream(mock_stream, _fake_stream_response([], http_error=True))

        with self.assertRaises(httpx.HTTPStatusError):
            list(ollama_client.stream_chat("llama3", []))

    @patch("common.services.ollama_client.open_stream")
    def test_propagates_timeout(self, mock_stream):
        mock_stream.side_effect = httpx.TimeoutException("timed out")

        with self.assertRaises(httpx.TimeoutException):
            list(ollama_client.stream_chat("llama3", []))

    @patch("common.services.ollama_client.open_stream")
    def test_sends_expected_method_url_and_payload(self, mock_stream):
        _wire_stream(mock_stream, _fake_stream_response([]))
        messages = [{"role": "user", "content": "hi"}]

        list(
            ollama_client.stream_chat("llama3", messages, options={"temperature": 0.2})
        )

        args, kwargs = mock_stream.call_args
        self.assertEqual(args[0], "POST")
        self.assertTrue(args[1].endswith("/api/chat"))
        self.assertEqual(
            kwargs["json"],
            {
                "model": "llama3",
                "messages": messages,
                "stream": True,
                "options": {"temperature": 0.2},
            },
        )

    @patch("common.services.ollama_client.open_stream")
    def test_omits_options_key_when_not_provided(self, mock_stream):
        _wire_stream(mock_stream, _fake_stream_response([]))

        list(ollama_client.stream_chat("llama3", []))

        _, kwargs = mock_stream.call_args
        self.assertNotIn("options", kwargs["json"])

    @override_settings(OLLAMA_BASE_URL="http://example.com:11434/")
    @patch("common.services.ollama_client.open_stream")
    def test_base_url_trailing_slash_is_stripped(self, mock_stream):
        _wire_stream(mock_stream, _fake_stream_response([]))

        list(ollama_client.stream_chat("llama3", []))

        args, _ = mock_stream.call_args
        self.assertEqual(args[1], "http://example.com:11434/api/chat")

    @patch("common.services.ollama_client.open_stream")
    def test_sends_top_level_think_when_given(self, mock_stream):
        """``think`` is the API-level switch for a thinking model's reasoning
        (Ollama 0.9+); the GM passes ``False`` instead of a ``/no_think``
        prompt prefix (issue #324)."""
        _wire_stream(mock_stream, _fake_stream_response([]))

        list(ollama_client.stream_chat("llama3", [], think=False))

        _, kwargs = mock_stream.call_args
        self.assertIs(kwargs["json"]["think"], False)

    @patch("common.services.ollama_client.open_stream")
    def test_omits_format_when_not_given(self, mock_stream):
        """The streamed chat never asks for structured output: a schema-
        constrained reply is wanted whole, so the GM's foe list (issue #345)
        and the character extraction (#344) both go through ``chat()`` with
        ``response_format``. Nothing may put a ``format`` on this payload.
        """
        _wire_stream(mock_stream, _fake_stream_response([]))
        list(ollama_client.stream_chat("llama3", []))
        _args, kwargs = mock_stream.call_args
        self.assertNotIn("format", kwargs["json"])

    @patch("common.services.ollama_client.open_stream")
    def test_omits_think_when_not_given(self, mock_stream):
        _wire_stream(mock_stream, _fake_stream_response([]))

        list(ollama_client.stream_chat("llama3", []))

        _, kwargs = mock_stream.call_args
        self.assertNotIn("think", kwargs["json"])


def _fake_chat_response(reply: dict, *, http_error: bool = False) -> MagicMock:
    """A fake non-streaming answer, read over ``open_stream`` as ``chat`` reads it."""
    resp = _fake_stream_response([], http_error=http_error)
    resp.json.return_value = reply
    return resp


class ChatTest(TestCase):
    """The non-streaming call a structured extraction makes (issue #344).

    Read over a streamed response since issue #936, so its connection can be hung
    up at a deadline while the answer is read.
    """

    @patch("common.services.ollama_client.open_stream")
    def test_sends_schema_as_format_and_returns_the_content(self, mock_stream):
        resp = _fake_chat_response(
            {"message": {"content": '{"age": 22}'}, "done": True}
        )
        _wire_stream(mock_stream, resp)
        schema = {"type": "object", "properties": {"age": {"type": "integer"}}}
        messages = [{"role": "user", "content": "hi"}]

        content = ollama_client.chat(
            "llama3",
            messages,
            options={"temperature": 0},
            think=False,
            response_format=schema,
        )

        self.assertEqual(content, '{"age": 22}')
        args, kwargs = mock_stream.call_args
        self.assertEqual(args[0], "POST")
        self.assertTrue(args[1].endswith("/api/chat"))
        self.assertEqual(
            kwargs["json"],
            {
                "model": "llama3",
                "messages": messages,
                "stream": False,
                "options": {"temperature": 0},
                "think": False,
                "format": schema,
            },
        )
        self.assertIs(kwargs["timeout"], ollama_client.CHAT_TIMEOUT)
        resp.read.assert_called_once_with()

    @patch("common.services.ollama_client.open_stream")
    def test_omits_optional_fields_and_tolerates_a_bare_reply(self, mock_stream):
        _wire_stream(mock_stream, _fake_chat_response({"done": True}))

        self.assertEqual(ollama_client.chat("llama3", []), "")

        _, kwargs = mock_stream.call_args
        self.assertEqual(
            kwargs["json"], {"model": "llama3", "messages": [], "stream": False}
        )

    @patch("common.services.ollama_client.open_stream")
    def test_raises_on_http_error_status(self, mock_stream):
        _wire_stream(mock_stream, _fake_chat_response({}, http_error=True))

        with self.assertRaises(httpx.HTTPStatusError):
            ollama_client.chat("llama3", [])


class BaseUrlTest(TestCase):
    """Every call takes an explicit origin, so a Django-free caller can use it."""

    def test_reads_the_environment_with_a_local_default(self):
        self.assertEqual(
            ollama_client.base_url_from_environ({}), ollama_client.DEFAULT_BASE_URL
        )
        self.assertEqual(
            ollama_client.base_url_from_environ({"OLLAMA_BASE_URL": "  "}),
            ollama_client.DEFAULT_BASE_URL,
        )
        self.assertEqual(
            ollama_client.base_url_from_environ({"OLLAMA_BASE_URL": "http://box:1/"}),
            "http://box:1/",
        )

    @override_settings(OLLAMA_BASE_URL="http://configured:11434")
    @patch("common.services.ollama_client.open_stream")
    def test_explicit_base_url_wins_over_settings(self, mock_stream):
        _wire_stream(mock_stream, _fake_chat_response({"message": {"content": "ok"}}))

        ollama_client.chat("llama3", [])
        self.assertEqual(
            mock_stream.call_args.args[1], "http://configured:11434/api/chat"
        )

        ollama_client.chat("llama3", [], base_url="http://cli:11434/")
        self.assertEqual(mock_stream.call_args.args[1], "http://cli:11434/api/chat")


class ListModelsTest(TestCase):
    """``/api/tags``, so the CLI can say 'not pulled' rather than 'not running'."""

    @patch("common.services.ollama_client.httpx.get")
    def test_returns_the_model_names(self, mock_get):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {
            "models": [{"model": "llama3:8b"}, {"model": "nomic-embed-text:latest"}]
        }
        mock_get.return_value = resp

        names = ollama_client.list_models(base_url="http://box:11434")

        self.assertEqual(names, ["llama3:8b", "nomic-embed-text:latest"])
        self.assertEqual(mock_get.call_args.args[0], "http://box:11434/api/tags")

    @patch("common.services.ollama_client.httpx.get")
    def test_a_reply_without_models_is_an_empty_list(self, mock_get):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {}
        mock_get.return_value = resp

        self.assertEqual(ollama_client.list_models(), [])


class ChatStructuredTest(TestCase):
    """The schema-constrained call, and the one fallback both GMs share."""

    SCHEMA = {"type": "object", "properties": {"name": {"type": "string"}}}

    @staticmethod
    def _build_messages(*, schema_in_prompt: bool = False) -> list[dict[str, str]]:
        content = "schema in prompt" if schema_in_prompt else "plain"
        return [{"role": "user", "content": content}]

    @patch("common.services.ollama_client.chat")
    def test_sends_the_schema_as_response_format(self, mock_chat):
        mock_chat.return_value = '{"name": "Wren"}'

        reply = ollama_client.chat_structured(
            "llama3",
            self._build_messages,
            self.SCHEMA,
            refusal_kept_seconds=KEPT_SECONDS,
            options={"temperature": 0},
            base_url="http://box:11434",
        )

        self.assertEqual(reply, '{"name": "Wren"}')
        mock_chat.assert_called_once_with(
            "llama3",
            [{"role": "user", "content": "plain"}],
            options={"temperature": 0},
            think=False,
            response_format=self.SCHEMA,
            base_url="http://box:11434",
            stop_at=None,
        )

    @patch("common.services.ollama_client.chat")
    def test_a_runner_that_refuses_format_gets_the_schema_in_the_prompt(
        self, mock_chat
    ):
        refusal = format_refusal(self)
        mock_chat.side_effect = [refusal, '{"name": "Wren"}']

        reply = ollama_client.chat_structured(
            "llama3",
            self._build_messages,
            self.SCHEMA,
            refusal_kept_seconds=KEPT_SECONDS,
        )

        self.assertEqual(reply, '{"name": "Wren"}')
        second = mock_chat.call_args_list[1]
        self.assertEqual(
            second.args[1], [{"role": "user", "content": "schema in prompt"}]
        )
        self.assertIsNone(second.kwargs.get("response_format"))

    @patch("common.services.ollama_client.chat")
    def test_any_other_status_propagates(self, mock_chat):
        mock_chat.side_effect = httpx.HTTPStatusError(
            "down", request=MagicMock(), response=MagicMock(status_code=500)
        )

        with self.assertRaises(httpx.HTTPStatusError):
            ollama_client.chat_structured(
                "llama3",
                self._build_messages,
                self.SCHEMA,
                refusal_kept_seconds=KEPT_SECONDS,
            )
        self.assertEqual(mock_chat.call_count, 1)


class StreamDeadlineTest(TestCase):
    """``stop_at`` hangs up a stream that stalls after its first tokens (#887).

    httpx's read timeout counts from each read, so a stalled read could block
    past any deadline by as long as the stream had already run. These run a
    real local server, because only a real socket shows the hang-up. The
    deadline passes when the test says (issue #955), once the first token is
    in, rather than racing the stand-in on a loaded machine.
    """

    def test_a_stalled_stream_is_cut_off_at_its_deadline(self):
        hang_up = ollama_client.HangUp()
        token_read = threading.Event()
        clock = FakeMonotonicClock()
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A "]) as server,
            HandFiredDeadlines() as deadlines,
            client_clock(clock),
        ):
            deadlines.pass_deadline_once(token_read)
            said: list[str] = []
            with self.assertRaises(ollama_client.StreamDeadlinePassed):
                for token in ollama_client.stream_chat(
                    "model",
                    [],
                    base_url=server.base_url,
                    timeout=STAND_IN_TIMEOUT,
                    stop_at=clock() + 60,
                    hang_up=hang_up,
                ):
                    said.append(token)
                    token_read.set()
            self.assertTrue(server.closed.wait(5))

        self.assertEqual(said, ["A "])
        # The timer was armed for the time left, to hang this call up.
        (timer,) = deadlines.timers
        self.assertEqual(timer.interval, 60)
        self.assertTrue(timer.cancelled)
        self.assertTrue(hang_up.at_deadline)
        # Ollama is told to stop: the server sees the stalled stream hung up,
        # where without the cut-off the read would wait out its 30 s timeout.
        self.assertEqual(server.hang_ups, ["stall"])

    def test_a_stream_that_ends_in_time_is_left_alone(self):
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A ", "recap."], stall=False) as server,
        ):
            said = list(
                ollama_client.stream_chat(
                    "model", [], base_url=server.base_url, stop_at=time.monotonic() + 60
                )
            )
        self.assertEqual(said, ["A ", "recap."])
        self.assertTrue(server.finished.is_set())

    def test_a_transport_error_before_the_deadline_is_not_called_one(self):
        # A connection the server drops is still the error it was.
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A "]) as server,
        ):
            tokens = ollama_client.stream_chat(
                "model", [], base_url=server.base_url, stop_at=time.monotonic() + 60
            )
            self.assertEqual(next(tokens), "A ")
            server.drop_connections()
            with self.assertRaises(httpx.TransportError) as raised:
                next(tokens)
        self.assertNotIsInstance(raised.exception, ollama_client.StreamDeadlinePassed)


class StreamHangUpTest(TestCase):
    """A :class:`HangUp` ends a stalled read from another thread (#904).

    A turn that gives up on a call closes its reader, but a reader blocked in
    a read on a stalled stream would not notice until the read timeout, and
    the call held the model all that while.
    """

    def test_hanging_up_wakes_a_read_waiting_on_a_stalled_stream(self):
        hang_up = ollama_client.HangUp()
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A "]) as server,
        ):
            tokens = ollama_client.stream_chat(
                "model",
                [],
                base_url=server.base_url,
                timeout=STAND_IN_TIMEOUT,
                hang_up=hang_up,
            )
            self.assertEqual(next(tokens), "A ")
            # From another thread, whether the next read has begun or not:
            # either way the hang-up is what ends it.
            asking = threading.Thread(target=hang_up.hang_up)
            asking.start()
            with self.assertRaises(ollama_client.StreamHungUp):
                next(tokens)
            asking.join(ACT_ONCE_SET_SECONDS)
            self.assertTrue(server.closed.wait(5))

        # Without the hang-up this read waits out its 30 s timeout, and the
        # server, having held the stream for nothing, records no hang-up.
        self.assertEqual(server.hang_ups, ["stall"])
        self.assertFalse(hang_up.at_deadline)

    def test_a_hang_up_asked_before_the_headers_is_carried_out_on_them(self):
        connection = MagicMock()
        response = MagicMock()
        response.extensions = {"network_stream": MagicMock()}
        response.extensions["network_stream"].get_extra_info.return_value = connection
        hang_up = ollama_client.HangUp()
        hang_up.hang_up()
        connection.shutdown.assert_not_called()
        hang_up._arm(response)
        connection.shutdown.assert_called_once()
        self.assertTrue(hang_up.fired.is_set())


def _connected_stream(connection: object) -> MagicMock:
    """A network stream as httpcore's connect trace event hands it over."""
    network_stream = MagicMock()
    network_stream.get_extra_info.return_value = connection
    return network_stream


class HangUpBeforeTheHeadersTest(TestCase):
    """A hang-up asked before the first token cuts the call at once (#935).

    Ollama sends its headers with the first token, so a hang-up that waited
    for them held the model through the prefill, and through any wait behind
    another call. The socket is taken from httpcore's ``trace`` extension
    when the connection is made instead.
    """

    TIMEOUT = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)

    def test_a_hang_up_during_the_prefill_cuts_the_call_at_once(self):
        hang_up = ollama_client.HangUp()
        outcome: list[object] = []
        ended = threading.Event()
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A "], prefill=True) as server,
        ):
            tokens = ollama_client.stream_chat(
                "model",
                [],
                base_url=server.base_url,
                timeout=STAND_IN_TIMEOUT,
                hang_up=hang_up,
            )

            def read() -> None:
                try:
                    outcome.extend(tokens)
                except Exception as error:  # handed to the assertions below
                    outcome.append(error)
                ended.set()

            threading.Thread(target=read, daemon=True).start()
            self.assertTrue(server.requested.wait(5))
            hang_up.hang_up()
            self.assertTrue(ended.wait(STAND_IN_HOLD_SECONDS))
            self.assertTrue(server.closed.wait(5))

        # Before #935 the hang-up waited for the headers, which the stand-in
        # holds back until it is hung up on: the server saw no hang-up, and
        # the call ended only when it gave up.
        self.assertEqual(len(outcome), 1)
        self.assertIsInstance(outcome[0], ollama_client.StreamHungUp)
        self.assertEqual(server.hang_ups, ["prefill"])
        self.assertFalse(server.responding.is_set())
        self.assertFalse(hang_up.at_deadline)

    def test_a_hang_up_asked_before_the_call_sends_no_request(self):
        hang_up = ollama_client.HangUp()
        hang_up.hang_up()
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A "], prefill=True) as server,
        ):
            with self.assertRaises(ollama_client.StreamHungUp):
                list(
                    ollama_client.stream_chat(
                        "model",
                        [],
                        base_url=server.base_url,
                        timeout=STAND_IN_TIMEOUT,
                        hang_up=hang_up,
                    )
                )
            # The connection's handler is done, so had a request gone out it
            # would have been read by now.
            self.assertTrue(server.closed.wait(5))

        # The socket is shut at connect, before the request is written, so
        # the model is never asked at all.
        self.assertFalse(server.requested.is_set())
        self.assertEqual(server.hang_ups, [])

    def test_the_socket_is_taken_at_connect(self):
        connection = MagicMock()
        hang_up = ollama_client.HangUp()
        bound = ollama_client._CallBound(timeout=self.TIMEOUT, hang_up=hang_up)
        bound.trace(
            "connection.connect_tcp.complete",
            {"return_value": _connected_stream(connection)},
        )
        bound.trace("http11.send_request_headers.started", {"request": MagicMock()})
        connection.shutdown.assert_not_called()
        hang_up.hang_up()
        connection.shutdown.assert_called_once()
        # The response's stream, when the headers come, changes nothing.
        later = MagicMock()
        response = MagicMock()
        response.extensions = {"network_stream": _connected_stream(later)}
        bound.arm(response)
        later.shutdown.assert_not_called()

    def test_a_hang_up_asked_before_the_connect_is_carried_out_on_it(self):
        connection = MagicMock()
        hang_up = ollama_client.HangUp()
        bound = ollama_client._CallBound(timeout=self.TIMEOUT, hang_up=hang_up)
        hang_up.hang_up()
        with self.assertLogs("common.services.ollama_client", "DEBUG") as logged:
            bound.trace(
                "connection.connect_tcp.complete",
                {"return_value": _connected_stream(connection)},
            )
        connection.shutdown.assert_called_once()
        self.assertTrue(hang_up.fired.is_set())
        self.assertIn("from connect", logged.output[0])

    def test_a_reused_connection_is_armed_on_the_headers(self):
        # httpcore hands over no socket for a request on a pooled connection
        # until its response begins; the hang-up waits for that, as before.
        hang_up = ollama_client.HangUp()
        bound = ollama_client._CallBound(timeout=self.TIMEOUT, hang_up=hang_up)
        hang_up.hang_up()
        with self.assertLogs("common.services.ollama_client", "DEBUG") as logged:
            bound.trace("http11.send_request_headers.started", {"request": MagicMock()})
            connection = MagicMock()
            response = MagicMock()
            response.extensions = {"network_stream": _connected_stream(connection)}
            bound.arm(response)
        connection.shutdown.assert_called_once()
        self.assertIn("No socket was taken", logged.output[0])
        self.assertIn("from the response headers", logged.output[1])

    def test_a_transport_with_no_socket_at_connect_waits_for_the_headers(self):
        hang_up = ollama_client.HangUp()
        bound = ollama_client._CallBound(timeout=self.TIMEOUT, hang_up=hang_up)
        hang_up.hang_up()
        with self.assertLogs("common.services.ollama_client", "DEBUG") as logged:
            bound.trace(
                "connection.connect_tcp.complete",
                {"return_value": _connected_stream(None)},
            )
        self.assertFalse(hang_up.fired.is_set())
        self.assertIn("no socket at connect", logged.output[0])
        # Nor any with the response: the hang-up says it has nothing to cut.
        response = MagicMock()
        response.extensions = {}
        with self.assertLogs("common.services.ollama_client", "WARNING") as warned:
            bound.arm(response)
        self.assertFalse(hang_up.fired.is_set())
        self.assertIn("no socket to shut down", warned.output[0])

    def test_a_call_with_no_hang_up_ignores_the_trace(self):
        network_stream = _connected_stream(MagicMock())
        bound = ollama_client._CallBound(timeout=self.TIMEOUT, hang_up=None)
        bound.trace("connection.connect_tcp.complete", {"return_value": network_stream})
        network_stream.get_extra_info.assert_not_called()

    @patch("common.services.ollama_client.open_stream")
    def test_both_calls_send_the_trace(self, mock_stream):
        _wire_stream(mock_stream, _fake_chat_response({"message": {"content": ""}}))
        clock = FakeMonotonicClock()
        with client_clock(clock):
            list(ollama_client.stream_chat("m", [], stop_at=clock() + 5))
            streamed = mock_stream.call_args.kwargs["extensions"]["trace"]
            ollama_client.chat("m", [], stop_at=clock() + 5)
            answered = mock_stream.call_args.kwargs["extensions"]["trace"]
        for trace in (streamed, answered):
            self.assertIsInstance(trace.__self__, ollama_client._CallBound)


class StreamDeadlineBeforeTheResponseTest(TestCase):
    """``stop_at`` also bounds the wait for the first token (#904)."""

    @patch("common.services.ollama_client.open_stream")
    def test_the_read_timeout_is_held_to_the_time_left(self, mock_stream):
        # The client's clock stands still, so the time left is exactly what
        # the call was given: a real one let a loaded machine spend part of
        # it before the client read it (the sweep of issue #155). It starts
        # at a fixed reading, not the real clock's, whose sum with 2 need not
        # come back as 2 (issue #483).
        _wire_stream(mock_stream, _fake_stream_response([]))
        clock = FakeMonotonicClock()
        with client_clock(clock):
            list(ollama_client.stream_chat("m", [], stop_at=clock() + 2))
        self.assertEqual(mock_stream.call_args.kwargs["timeout"].read, 2)

    @patch("common.services.ollama_client.open_stream")
    def test_a_read_timeout_at_the_deadline_is_the_deadline(self, mock_stream):
        # On the fake clock, so the call is made: a machine held up past a real
        # deadline raised the same error before sending anything.
        mock_stream.side_effect = httpx.ReadTimeout("no first token")
        clock = FakeMonotonicClock()
        with client_clock(clock), self.assertRaises(ollama_client.StreamDeadlinePassed):
            list(ollama_client.stream_chat("m", [], stop_at=clock() + 2))
        mock_stream.assert_called_once()

    def test_a_capped_read_that_timed_out_is_the_deadline_whoever_hangs_up(self):
        # Issue #955: the read held to the deadline times out, and a turn
        # giving up at that same deadline hangs up before the error is
        # explained. The read's own bound ended the call, not the turn.
        hang_up, _connection = HangUpFinishTest.armed()
        bound = ollama_client._CallBound(
            timeout=ollama_client.CHAT_TIMEOUT,
            hang_up=hang_up,
            read_held_to_deadline=True,
        )
        hang_up.hang_up()
        explained = bound.explain(httpx.ReadTimeout("held to the deadline"))
        self.assertIsInstance(explained, ollama_client.StreamDeadlinePassed)

    def test_a_read_a_hang_up_ended_is_the_hang_up(self):
        # A hang-up ends a read with the connection's end, never a timeout.
        hang_up, _connection = HangUpFinishTest.armed()
        bound = ollama_client._CallBound(
            timeout=ollama_client.CHAT_TIMEOUT,
            hang_up=hang_up,
            read_held_to_deadline=True,
        )
        hang_up.hang_up()
        explained = bound.explain(httpx.RemoteProtocolError("peer closed"))
        self.assertIsInstance(explained, ollama_client.StreamHungUp)

    @patch("common.services.ollama_client.open_stream")
    def test_a_read_timeout_shorter_than_the_time_left_stays_one(self, mock_stream):
        # The caller's own read bound ran out first; the deadline did not.
        mock_stream.side_effect = httpx.ReadTimeout("stalled")
        with self.assertRaises(httpx.ReadTimeout) as raised:
            list(
                ollama_client.stream_chat(
                    "m",
                    [],
                    timeout=httpx.Timeout(connect=1.0, read=1.0, write=1.0, pool=1.0),
                    stop_at=time.monotonic() + 60,
                )
            )
        self.assertNotIsInstance(raised.exception, ollama_client.StreamDeadlinePassed)

    @patch("common.services.ollama_client.open_stream")
    def test_a_deadline_already_passed_sends_nothing(self, mock_stream):
        with self.assertRaises(ollama_client.StreamDeadlinePassed):
            list(ollama_client.stream_chat("m", [], stop_at=time.monotonic() - 1))
        mock_stream.assert_not_called()


class ChatDeadlineTest(TestCase):
    """``chat`` takes a ``stop_at`` too, and hangs up there (issue #936).

    ``/fight``'s foe calls were bounded only by the 300 s read timeout. These
    run a real local server, because only a real socket shows the hang-up.
    Two things end a call at its deadline: the timer's hang-up, and the read
    timeout held to the time left. Each is tested alone (issue #955); with
    both live, which came first was a matter of scheduling.
    """

    def test_an_answer_that_never_begins_is_hung_up_at_the_deadline(self):
        # Ollama sends a non-streaming answer's headers once it is written.
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            patch.object(ollama_client, "CHAT_TIMEOUT", STAND_IN_TIMEOUT),
            StallingOllama([], prefill=True) as server,
            HandFiredDeadlines() as deadlines,
        ):
            deadlines.pass_deadline_once(server.requested)
            with self.assertRaises(ollama_client.StreamDeadlinePassed) as raised:
                ollama_client.chat(
                    "model",
                    [],
                    base_url=server.base_url,
                    stop_at=time.monotonic() + 60,
                )
            self.assertTrue(server.closed.wait(5))

        # Hung up, not timed out: the read waits 30 s, and the server sees
        # the hang-up while it is still writing the answer.
        self.assertNotIsInstance(raised.exception.__cause__, httpx.ReadTimeout)
        self.assertEqual(server.hang_ups, ["prefill"])
        self.assertFalse(server.responding.is_set())

    def test_an_answer_that_never_begins_times_out_at_the_deadline(self):
        # The read timeout is held to the time left, so a call whose hang-up
        # never fires (a transport with no socket to shut) still ends there.
        # The client's clock stands still, so the time left is the second the
        # test gave however long the machine took to make the call; the read
        # then waits it out on the real clock.
        clock = FakeMonotonicClock()
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            patch.object(ollama_client, "CHAT_TIMEOUT", STAND_IN_TIMEOUT),
            StallingOllama([], prefill=True) as server,
            HandFiredDeadlines(),
            client_clock(clock),
        ):
            asked_at = time.monotonic()
            with self.assertRaises(ollama_client.StreamDeadlinePassed) as raised:
                ollama_client.chat(
                    "model", [], base_url=server.base_url, stop_at=clock() + 1.0
                )
            waited = time.monotonic() - asked_at
            self.assertTrue(server.closed.wait(5))

        self.assertIsInstance(raised.exception.__cause__, httpx.ReadTimeout)
        # Not back before the time left had passed.
        self.assertGreaterEqual(waited, 1.0)
        self.assertEqual(server.hang_ups, ["prefill"])

    def test_an_answer_that_stalls_once_begun_is_hung_up_at_the_deadline(self):
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            patch.object(ollama_client, "CHAT_TIMEOUT", STAND_IN_TIMEOUT),
            StallingOllama(["{"]) as server,
            HandFiredDeadlines() as deadlines,
        ):
            deadlines.pass_deadline_once(server.responding)
            with self.assertRaises(ollama_client.StreamDeadlinePassed):
                ollama_client.chat(
                    "model",
                    [],
                    base_url=server.base_url,
                    stop_at=time.monotonic() + 60,
                )
            self.assertTrue(server.closed.wait(5))

        self.assertEqual(server.hang_ups, ["stall"])

    def test_an_answer_in_time_is_left_alone(self):
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama([], stall=False) as server,
        ):
            reply = ollama_client.chat(
                "model", [], base_url=server.base_url, stop_at=time.monotonic() + 60
            )
            self.assertTrue(server.closed.wait(5))
        self.assertEqual(reply, "")
        self.assertTrue(server.finished.is_set())
        self.assertEqual(server.hang_ups, [])

    @patch("common.services.ollama_client.open_stream")
    def test_a_deadline_already_passed_sends_nothing(self, mock_stream):
        with self.assertRaises(ollama_client.StreamDeadlinePassed):
            ollama_client.chat("m", [], stop_at=time.monotonic() - 1)
        mock_stream.assert_not_called()

    @patch("common.services.ollama_client.chat")
    def test_the_structured_fallback_shares_the_one_deadline(self, mock_chat):
        refusal = format_refusal(self)
        mock_chat.side_effect = [refusal, "{}"]

        ollama_client.chat_structured(
            "m",
            ChatStructuredTest._build_messages,
            {},
            refusal_kept_seconds=KEPT_SECONDS,
            stop_at=1234.5,
        )

        self.assertEqual(
            [call.kwargs["stop_at"] for call in mock_chat.call_args_list],
            [1234.5, 1234.5],
        )


class HangUpFinishTest(TestCase):
    """A finished hang-up never cuts, even with its deadline already due."""

    @staticmethod
    def armed() -> tuple[ollama_client.HangUp, MagicMock]:
        """A hang-up armed with a stand-in socket, as at the response headers."""
        connection = MagicMock()
        response = MagicMock()
        response.extensions = {"network_stream": MagicMock()}
        response.extensions["network_stream"].get_extra_info.return_value = connection
        hang_up = ollama_client.HangUp()
        hang_up._arm(response)
        return hang_up, connection

    def test_a_hang_up_after_the_stream_finished_touches_nothing(self):
        hang_up, connection = self.armed()
        hang_up._finish()
        # What a timer callback already running when the stream ended would do.
        hang_up._deadline_reached()
        hang_up.hang_up()
        connection.shutdown.assert_not_called()
        self.assertFalse(hang_up.fired.is_set())

    def test_a_hang_up_before_the_stream_finished_shuts_the_socket(self):
        hang_up, connection = self.armed()
        hang_up._deadline_reached()
        hang_up._finish()
        connection.shutdown.assert_called_once()
        self.assertTrue(hang_up.fired.is_set())
        self.assertTrue(hang_up.at_deadline)


class HangUpRenewedTest(TestCase):
    """A call sent again in another's place is hung up by the first's hang-up
    (tarmar-studio #251)."""

    @staticmethod
    def arm(hang_up: ollama_client.HangUp) -> MagicMock:
        """Arm ``hang_up`` with a stand-in socket, as at the response headers."""
        connection = MagicMock()
        response = MagicMock()
        response.extensions = {"network_stream": MagicMock()}
        response.extensions["network_stream"].get_extra_info.return_value = connection
        hang_up._arm(response)
        return connection

    def test_a_hang_up_after_renewal_reaches_the_new_call(self):
        first = ollama_client.HangUp()
        first_socket = self.arm(first)
        first._finish()
        second = first.renewed()
        second_socket = self.arm(second)

        first.hang_up()

        first_socket.shutdown.assert_not_called()
        second_socket.shutdown.assert_called_once()
        self.assertTrue(second.fired.is_set())

    def test_a_hang_up_between_the_calls_is_carried_to_the_new_one(self):
        """Asked after the first call ended and before the second was sent."""
        first = ollama_client.HangUp()
        first_socket = self.arm(first)
        first._finish()
        first.hang_up()
        second = first.renewed()

        second_socket = self.arm(second)

        first_socket.shutdown.assert_not_called()
        second_socket.shutdown.assert_called_once()
        self.assertFalse(second.at_deadline)

    def test_a_deadline_carried_over_still_says_it_was_the_deadline(self):
        first = ollama_client.HangUp()
        first._deadline_reached()
        second = first.renewed()

        self.arm(second)

        self.assertTrue(second.fired.is_set())
        self.assertTrue(second.at_deadline)

    def test_a_hang_up_after_a_retried_call_reaches_the_call_after_it(self):
        """A call retried once already (#408) and then sent again (the
        constrained fallback): a hang-up asked after the retry ended, before
        the third call was sent, is carried to the third."""
        first = ollama_client.HangUp()
        first._finish()
        retried = first.renewed()
        self.arm(retried)
        retried._finish()
        first.hang_up()
        third = first.renewed()

        third_socket = self.arm(third)

        third_socket.shutdown.assert_called_once()
        self.assertFalse(third.at_deadline)

    def test_a_hang_up_after_the_third_call_is_sent_reaches_it(self):
        first = ollama_client.HangUp()
        first._finish()
        first.renewed()._finish()
        third = first.renewed()
        third_socket = self.arm(third)

        first.hang_up()

        third_socket.shutdown.assert_called_once()

    def test_a_new_call_nobody_hung_up_on_is_left_alone(self):
        first = ollama_client.HangUp()
        first._finish()
        second = first.renewed()

        second_socket = self.arm(second)

        second_socket.shutdown.assert_not_called()


def _streamed(*lines: dict) -> MagicMock:
    """An ``open_stream`` context answering 200 with these NDJSON lines."""
    response = MagicMock()
    response.iter_lines.return_value = iter(json.dumps(line) for line in lines)
    response.raise_for_status.return_value = None
    return _answered(response)


def _answered(response: object) -> MagicMock:
    """An ``open_stream`` context whose answer is ``response``."""
    context = MagicMock()
    context.__enter__.return_value = response
    context.__exit__.return_value = False
    return context


def _refused(test: TestCase) -> MagicMock:
    """An ``open_stream`` context whose answer refuses ``format`` (#251)."""
    return _answered(format_refusal(test).response)


def _failed(status: int) -> MagicMock:
    """An ``open_stream`` context whose answer is the error status ``status``."""
    response = MagicMock(status_code=status)
    response.raise_for_status.side_effect = httpx.HTTPStatusError(
        "failed", request=MagicMock(), response=response
    )
    return _answered(response)


class StreamChatStructuredTest(TestCase):
    """The plan's streamed, schema-held call, and the fallback it shares with
    :func:`ollama_client.chat_structured` (tarmar-studio #251)."""

    SCHEMA = {"type": "object", "properties": {"actions": {"type": "array"}}}

    @staticmethod
    def _build_messages(*, schema_in_prompt: bool = False) -> list[dict[str, str]]:
        content = "schema in prompt" if schema_in_prompt else "plain"
        return [{"role": "user", "content": content}]

    def ask(self, **call) -> list[str]:
        return list(
            ollama_client.stream_chat_structured(
                "qwen",
                self._build_messages,
                self.SCHEMA,
                refusal_kept_seconds=KEPT_SECONDS,
                **call,
            )
        )

    @staticmethod
    def payloads(mock_stream: MagicMock) -> list[dict]:
        return [sent.kwargs["json"] for sent in mock_stream.call_args_list]

    @patch("common.services.ollama_client.open_stream")
    def test_the_schema_goes_as_format_on_a_stream(self, mock_stream):
        mock_stream.side_effect = [
            _streamed(
                {"message": {"content": '{"actions"'}},
                {"message": {"content": ": []}"}, "done": True, "done_reason": "stop"},
            )
        ]
        ended: list[str] = []

        tokens = self.ask(options={"num_predict": 9}, on_done=ended.append)

        self.assertEqual(tokens, ['{"actions"', ": []}"])
        self.assertEqual(ended, ["stop"])
        (payload,) = self.payloads(mock_stream)
        self.assertEqual(payload["format"], self.SCHEMA)
        self.assertIs(payload["stream"], True)
        self.assertIs(payload["think"], False)
        self.assertEqual(payload["options"], {"num_predict": 9})
        self.assertEqual(payload["messages"], self._build_messages())

    @patch("common.services.ollama_client.open_stream")
    def test_a_refusal_is_asked_again_without_format_before_any_token(
        self, mock_stream
    ):
        mock_stream.side_effect = [
            _refused(self),
            _streamed(
                {"message": {"content": "{}"}, "done": True, "done_reason": "length"}
            ),
        ]
        ended: list[str] = []

        tokens = self.ask(on_done=ended.append)

        self.assertEqual(tokens, ["{}"])
        self.assertEqual(ended, [ollama_client.DONE_REASON_LENGTH])
        refused, resent = self.payloads(mock_stream)
        self.assertEqual(refused["format"], self.SCHEMA)
        self.assertNotIn("format", resent)
        self.assertEqual(
            resent["messages"], self._build_messages(schema_in_prompt=True)
        )

    @patch("common.services.ollama_client.open_stream")
    def test_a_refusal_is_remembered_so_later_calls_send_one_request(self, mock_stream):
        """A refusing runner costs one refused request per process, not one per
        turn."""
        answer = {"message": {"content": "{}"}, "done": True}
        mock_stream.side_effect = [_refused(self), _streamed(answer), _streamed(answer)]

        self.ask()
        self.ask()

        payloads = self.payloads(mock_stream)
        self.assertEqual(len(payloads), 3)
        self.assertNotIn("format", payloads[2])
        self.assertEqual(
            payloads[2]["messages"], self._build_messages(schema_in_prompt=True)
        )

    @patch("common.services.ollama_client.open_stream")
    def test_the_refusal_is_remembered_for_that_model_only(self, mock_stream):
        answer = {"message": {"content": "{}"}, "done": True}
        mock_stream.side_effect = [_refused(self), _streamed(answer), _streamed(answer)]

        self.ask()
        list(
            ollama_client.stream_chat_structured(
                "another-model",
                self._build_messages,
                self.SCHEMA,
                refusal_kept_seconds=KEPT_SECONDS,
            )
        )

        self.assertEqual(self.payloads(mock_stream)[2]["format"], self.SCHEMA)

    @patch("common.services.ollama_client.open_stream")
    def test_any_other_status_propagates_and_is_not_remembered(self, mock_stream):
        # Not 500, which is sent again before it ever reaches the fallback
        # (tarmar-studio #408): a status the client hands back as it came.
        answer = {"message": {"content": "{}"}, "done": True}
        mock_stream.side_effect = [_failed(503), _streamed(answer)]

        with self.assertRaises(httpx.HTTPStatusError):
            self.ask()
        self.ask()

        self.assertEqual(
            [("format" in payload) for payload in self.payloads(mock_stream)],
            [True, True],
        )

    @patch("common.services.ollama_client.open_stream")
    def test_format_is_asked_again_once_the_refusal_has_been_kept_its_time(
        self, mock_stream
    ):
        """Ollama runs on another host, so an upgrade there that takes
        ``format`` restarts nothing here: a refusal is trusted for its time
        only (tarmar-studio #251)."""
        answer = {"message": {"content": "{}"}, "done": True}
        mock_stream.side_effect = [
            _refused(self),
            _streamed(answer),
            _streamed(answer),
            _streamed(answer),
        ]
        refused_at = 1000.0
        # The clock is read when the refusal is noted, then by each later call.
        clock = Mock(
            side_effect=[
                refused_at,
                refused_at + KEPT_SECONDS - 1,
                refused_at + KEPT_SECONDS,
            ]
        )

        with patch.object(ollama_client, "_now", clock):
            self.ask()
            self.ask()
            self.ask()

        self.assertEqual(
            [("format" in payload) for payload in self.payloads(mock_stream)],
            # Refused; resent; still trusted; its time is up, so asked again.
            [True, False, False, True],
        )

    @patch("common.services.ollama_client.open_stream")
    def test_a_refusal_is_logged_as_a_warning(self, mock_stream):
        mock_stream.side_effect = [
            _refused(self),
            _streamed({"message": {"content": "{}"}, "done": True}),
        ]

        with self.assertLogs("common.services.ollama_client", "WARNING") as logged:
            self.ask()

        (line,) = logged.output
        self.assertIn("WARNING", line)
        self.assertIn("qwen", line)
        self.assertIn(f"{KEPT_SECONDS:g} s", line)

    @patch("common.services.ollama_client.open_stream")
    def test_an_error_line_in_a_held_stream_is_raised_not_resent(self, mock_stream):
        """Only a refusal before the stream begins is answered by resending."""
        mock_stream.side_effect = [
            _streamed({"message": {"content": "{"}}, {"error": "runner crashed"})
        ]

        with self.assertRaisesRegex(
            ollama_client.StreamReportedError, "runner crashed"
        ):
            self.ask()

        self.assertEqual(mock_stream.call_count, 1)

    def test_the_resent_request_takes_a_hang_up_the_callers_still_reaches(self):
        sent_hang_ups: list[ollama_client.HangUp | None] = []
        refusal = format_refusal(self)

        def stream_chat(model, messages, *, hang_up, response_format, **_call):
            sent_hang_ups.append(hang_up)
            if response_format is not None:
                raise refusal
            yield "{}"

        callers = ollama_client.HangUp()
        with patch.object(ollama_client, "stream_chat", stream_chat):
            self.assertEqual(self.ask(hang_up=callers), ["{}"])

        first, resent = sent_hang_ups
        self.assertIs(first, callers)
        self.assertIsNot(resent, callers)
        assert resent is not None
        callers.hang_up()
        self.assertTrue(resent._wanted)


class ChatStructuredRemembersTest(TestCase):
    """``chat_structured`` shares the fallback, and so the memory of a refusal."""

    @staticmethod
    def _build_messages(*, schema_in_prompt: bool = False) -> list[dict[str, str]]:
        content = "schema in prompt" if schema_in_prompt else "plain"
        return [{"role": "user", "content": content}]

    @patch("common.services.ollama_client.chat")
    def test_after_a_refusal_it_asks_without_format_at_once(self, mock_chat):
        refusal = format_refusal(self)
        mock_chat.side_effect = [refusal, "first", "second"]

        replies = [
            ollama_client.chat_structured(
                "llama3",
                self._build_messages,
                {},
                refusal_kept_seconds=KEPT_SECONDS,
            )
            for _ in range(2)
        ]

        self.assertEqual(replies, ["first", "second"])
        self.assertEqual(mock_chat.call_count, 3)
        third = mock_chat.call_args_list[2]
        self.assertIsNone(third.kwargs["response_format"])
        self.assertEqual(third.args[1], self._build_messages(schema_in_prompt=True))


class ARefusalEndsWithTheTestThatMadeItTest(TestCase):
    """The client remembers a refusal for the process, and no runner resets a
    module's state between tests: under ``manage.py test`` one test's refusal
    sent every later structured call straight to its fallback (#433)."""

    @patch("common.services.ollama_client.chat")
    def test_the_next_test_asks_with_format_again(self, mock_chat):
        # Stands for the test that makes the refusal; this one is the next.
        maker = unittest.FunctionTestCase(lambda: None)
        mock_chat.side_effect = [format_refusal(maker), "{}", "{}"]

        def ask() -> str:
            return ollama_client.chat_structured(
                "llama3",
                ChatStructuredTest._build_messages,
                {},
                refusal_kept_seconds=KEPT_SECONDS,
            )

        ask()
        maker.doCleanups()
        ask()

        self.assertEqual(
            [call.kwargs["response_format"] for call in mock_chat.call_args_list],
            [{}, None, {}],
        )


class RunnerFailedTest(TestCase):
    """A request the model's worker died under is sent once more (#408).

    Ollama answers ``500`` before any of the reply when the worker dies, then
    reloads the model, and the next request is served. These run the local
    stand-in, so the status comes over a real socket the way Ollama sends it.
    """

    def stream(self, server: StallingOllama, **call) -> list[str]:
        return list(
            ollama_client.stream_chat(
                "model",
                [],
                base_url=server.base_url,
                timeout=STAND_IN_TIMEOUT,
                stop_at=time.monotonic() + 60,
                **call,
            )
        )

    def test_a_failure_before_the_reply_is_asked_again_and_answered_once(self):
        ended: list[str] = []
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A ", "reply."], stall=False, failures=1) as server,
            self.assertLogs("common.services.ollama_client", "WARNING") as logged,
        ):
            said = self.stream(server, on_done=ended.append)

        self.assertEqual(said, ["A ", "reply."])
        # Heard once, for the request that was answered; the stand-in names
        # no done_reason.
        self.assertEqual(ended, [""])
        self.assertEqual(server.statuses, [ollama_client.RUNNER_FAILED_STATUS, 200])
        # The death still shows in the log, in the words the server sent:
        # the stand-in's here, Ollama's error body on the Mac Studio.
        (warning,) = logged.output
        self.assertIn(str(ollama_client.RUNNER_FAILED_STATUS), warning)
        self.assertIn(RUNNER_FAILED_ERROR, warning)

    def test_a_second_failure_is_raised_and_nothing_more_is_sent(self):
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A "], stall=False, failures=3) as server,
            self.assertLogs("common.services.ollama_client", "WARNING"),
            self.assertRaises(httpx.HTTPStatusError) as raised,
        ):
            self.stream(server)

        self.assertEqual(
            raised.exception.response.status_code, ollama_client.RUNNER_FAILED_STATUS
        )
        self.assertEqual(server.statuses, [ollama_client.RUNNER_FAILED_STATUS] * 2)

    def test_a_failure_once_the_reply_has_begun_is_raised_not_sent_again(self):
        said: list[str] = []
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            StallingOllama(["A "], stall=False, error="worker died") as server,
            self.assertRaisesRegex(ollama_client.StreamReportedError, "worker died"),
        ):
            for token in ollama_client.stream_chat(
                "model", [], base_url=server.base_url, timeout=STAND_IN_TIMEOUT
            ):
                said.append(token)

        self.assertEqual(said, ["A "])
        self.assertEqual(server.statuses, [200])

    @patch("common.services.ollama_client.open_stream")
    def test_any_other_status_is_raised_and_not_sent_again(self, mock_stream):
        mock_stream.side_effect = [_failed(503), _streamed({"done": True})]

        with self.assertRaises(httpx.HTTPStatusError):
            list(ollama_client.stream_chat("m", []))

        self.assertEqual(mock_stream.call_count, 1)

    @patch("common.services.ollama_client.open_stream")
    def test_the_second_request_is_held_to_what_is_left_of_the_deadline(
        self, mock_stream
    ):
        # The client's clock stands still but for the 1.5 s the failed
        # request took, so the time left is exact: the clock starts at a
        # fixed reading, where a real one of about 510 s made the first
        # timeout 2.000000000000057 (issue #483).
        clock = FakeMonotonicClock()
        stop_at = clock() + 2

        answers = [
            _failed(ollama_client.RUNNER_FAILED_STATUS),
            _streamed({"message": {"content": "late"}, "done": True}),
        ]

        def answer_the_first_after_a_while(*_args, **_kwargs):
            if len(answers) == 2:
                clock.advance(1.5)
            return answers.pop(0)

        mock_stream.side_effect = answer_the_first_after_a_while
        with (
            client_clock(clock),
            self.assertLogs("common.services.ollama_client", "WARNING"),
        ):
            said = list(ollama_client.stream_chat("m", [], stop_at=stop_at))

        self.assertEqual(said, ["late"])
        first, second = (
            sent.kwargs["timeout"].read for sent in mock_stream.call_args_list
        )
        self.assertEqual((first, second), (2, 0.5))

    @patch("common.services.ollama_client.open_stream")
    def test_a_deadline_gone_by_the_failure_sends_nothing_more(self, mock_stream):
        clock = FakeMonotonicClock()
        stop_at = clock() + 2

        def fail_past_the_deadline(*_args, **_kwargs):
            clock.advance(3)
            return _failed(ollama_client.RUNNER_FAILED_STATUS)

        mock_stream.side_effect = fail_past_the_deadline
        with (
            client_clock(clock),
            self.assertLogs("common.services.ollama_client", "WARNING"),
            self.assertRaises(ollama_client.StreamDeadlinePassed),
        ):
            list(ollama_client.stream_chat("m", [], stop_at=stop_at))

        self.assertEqual(mock_stream.call_count, 1)

    @patch("common.services.ollama_client.open_stream")
    def test_the_callers_hang_up_reaches_the_second_request(self, mock_stream):
        mock_stream.side_effect = [
            _failed(ollama_client.RUNNER_FAILED_STATUS),
            _streamed({"message": {"content": "ok"}, "done": True}),
        ]
        callers = ollama_client.HangUp()
        with self.assertLogs("common.services.ollama_client", "WARNING"):
            said = list(ollama_client.stream_chat("m", [], hang_up=callers))

        self.assertEqual(said, ["ok"])
        first, second = (
            sent.kwargs["extensions"]["trace"].__self__.hang_up
            for sent in mock_stream.call_args_list
        )
        self.assertIs(first, callers)
        self.assertIsNot(second, callers)
        callers.hang_up()
        self.assertTrue(second._wanted)

    def test_a_chat_is_asked_again_once_and_answered(self):
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            patch.object(ollama_client, "CHAT_TIMEOUT", STAND_IN_TIMEOUT),
            StallingOllama([], stall=False, failures=1) as server,
            self.assertLogs("common.services.ollama_client", "WARNING") as logged,
        ):
            reply = ollama_client.chat(
                "model", [], base_url=server.base_url, stop_at=time.monotonic() + 60
            )

        self.assertEqual(reply, "")
        self.assertEqual(server.statuses, [ollama_client.RUNNER_FAILED_STATUS, 200])
        self.assertIn(RUNNER_FAILED_ERROR, logged.output[0])

    def test_a_chats_second_request_is_held_to_the_same_deadline(self):
        """Both of a chat's requests are sent with the caller's one
        ``stop_at``, so asking again never gives the model longer."""
        failed = Mock(status_code=ollama_client.RUNNER_FAILED_STATUS, text="died")
        answered = Mock(status_code=200)
        answered.json.return_value = {"message": {"content": "ok"}}
        stop_at = time.monotonic() + 30
        with (
            patch.object(
                ollama_client, "post_within", side_effect=[failed, answered]
            ) as posted,
            self.assertLogs("common.services.ollama_client", "WARNING"),
        ):
            reply = ollama_client.chat("model", [], stop_at=stop_at)

        self.assertEqual(reply, "ok")
        self.assertEqual(
            [sent.kwargs["stop_at"] for sent in posted.call_args_list],
            [stop_at, stop_at],
        )

    def test_a_chat_failing_twice_is_raised_and_nothing_more_is_sent(self):
        with (
            patch.object(ollama_client, "open_stream", REAL_OPEN_STREAM),
            patch.object(ollama_client, "CHAT_TIMEOUT", STAND_IN_TIMEOUT),
            StallingOllama([], stall=False, failures=3) as server,
            self.assertLogs("common.services.ollama_client", "WARNING"),
            self.assertRaises(httpx.HTTPStatusError),
        ):
            ollama_client.chat("model", [], base_url=server.base_url)

        self.assertEqual(server.statuses, [ollama_client.RUNNER_FAILED_STATUS] * 2)
