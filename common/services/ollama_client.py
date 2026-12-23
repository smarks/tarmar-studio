"""Thin HTTP client for the Ollama REST API.

The one place this project speaks to Ollama over HTTP. The offline CLI used
to keep a second client of its own (the ``ollama`` package), which meant the
same conversation could go out in two different shapes -- and did: the CLI
had hand-rolled its own copy of the structured-output fallback below. Every
call here takes an explicit ``base_url`` so a caller without Django settings
can use it (issue #337), and the module imports nothing of Django's until a
caller asks it for the configured origin, so :mod:`gm.retrieval`, which the
CLI runs without Django, can hold its embedding to a deadline here (issue
#315).
"""

import json
import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import httpx

# One timeout for both calls: a structured extraction prefill over a long
# session is as slow as a streamed reply's first token.
CHAT_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=10.0, pool=10.0)

# Where Ollama listens, and the variable that says otherwise. Declared here
# rather than in settings.py so the offline CLI, which runs without Django,
# reads the same name and the same default (issue #337).
BASE_URL_ENV = "OLLAMA_BASE_URL"
DEFAULT_BASE_URL = "http://localhost:11434"

# Ollama's HTTP status when the loaded runner cannot constrain output: the MLX
# runner answered 501 "structured output is unavailable" to any ``format`` in
# Homebrew's 0.33.3, which shipped without xgrammar; #251 records 0.40.21 on
# the Mac Studio taking it. :func:`_constrained` then sends the schema in the
# prompt.
STRUCTURED_OUTPUT_UNAVAILABLE_STATUS = 501

# When each (Ollama URL, model) last refused ``format`` in this process, by
# :func:`_now`, so later calls go straight to the schema in the prompt rather
# than paying a refused request first (tarmar-studio #251). Trusted for the
# caller's ``refusal_kept_seconds`` only: Ollama runs on another host than the
# app, and an upgrade or a rollback there restarts nothing here, so ``format``
# is asked again once that time has passed.
_FORMAT_REFUSED: dict[tuple[str, str], float] = {}
_FORMAT_REFUSED_LOCK = threading.Lock()
# The clock a refusal is timed by; a test puts its own in its place.
_now = time.monotonic

# Ollama's HTTP status when the model's worker process died under a request:
# it answers 500, reloads the model, and the next request is served
# (tarmar-studio #408, twice on 2026-12-16). Nothing of the reply has arrived
# by then, so :func:`stream_chat` and :func:`chat` ask once more, within the
# same ``stop_at``. Any other status is the caller's to handle.
RUNNER_FAILED_STATUS = 500

#: The ``done_reason`` Ollama ends a reply with when it stopped at the
#: request's ``num_predict`` rather than where the model ended it
#: (tarmar-studio #251); a reply the model ended says ``"stop"``.
DONE_REASON_LENGTH = "length"

# httpcore's ``trace`` events (httpcore 1.0) that carry a newly connected
# network stream as their ``return_value``: the earliest a call's socket can
# be had. A request sent over a reused pooled connection fires neither, and
# httpcore hands its stream over only with the response (issue #935).
CONNECTED_TRACE_EVENTS = frozenset(
    {
        "connection.connect_tcp.complete",
        "connection.connect_unix_socket.complete",
    }
)
# Fired as a request's headers go out, over a fresh connection or a reused one.
REQUEST_SENT_TRACE_EVENT = "http11.send_request_headers.started"

logger = logging.getLogger(__name__)


def base_url_from_environ(environ: Mapping[str, str] | None = None) -> str:
    """The Ollama origin from ``OLLAMA_BASE_URL``, or the local default."""
    source = os.environ if environ is None else environ
    return source.get(BASE_URL_ENV, "").strip() or DEFAULT_BASE_URL


def _base_url(base_url: str | None) -> str:
    """The origin to call: the caller's, or ``settings.OLLAMA_BASE_URL``.

    Django callers pass nothing and get the configured setting. The offline
    CLI has no settings to read, so it passes its own -- which is why every
    call here takes an explicit ``base_url`` rather than reaching for Django
    unconditionally, and Django is imported only on this path.
    """
    if base_url is None:
        from django.conf import settings

        return settings.OLLAMA_BASE_URL.rstrip("/")
    return base_url.rstrip("/")


def chat_payload(
    model: str,
    messages: list[dict[str, str]],
    *,
    stream: bool,
    options: dict[str, Any] | None,
    think: bool | None,
    response_format: dict[str, Any] | None,
) -> dict[str, Any]:
    """The ``/api/chat`` request body every call here sends.

    ``think`` maps to the top-level ``think`` field (Ollama 0.9+), which
    switches a thinking model's reasoning on or off server-side; ``None``
    leaves the field out so the model's default applies. ``response_format``
    is a JSON schema object sent as Ollama's ``format`` field (structured
    outputs): the server constrains generation so the reply's ``content`` is
    a JSON document matching the schema. ``None`` leaves the field out.
    """
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": stream,
    }
    if options:
        payload["options"] = options
    if think is not None:
        payload["think"] = think
    if response_format is not None:
        payload["format"] = response_format
    return payload


class StreamDeadlinePassed(TimeoutError):
    """A call cut off at its ``stop_at`` (#887).

    Raised by :func:`stream_chat` and, since issue #936, by :func:`chat`,
    which reads its one JSON answer over the same kind of connection.
    """


class StreamHungUp(ConnectionError):
    """A stream its caller hung up on with :meth:`HangUp.hang_up` (issue #904)."""


class StreamReportedError(RuntimeError):
    """Ollama ended a stream it had begun with an ``{"error": ...}`` line.

    Once a streamed answer's ``200`` is sent, Ollama can no longer answer
    with an error status, so a failure after that comes as a line of its own
    (tarmar-studio #251). Raised rather than read past, so the stream never
    ends as a quiet, short or empty reply. The message is Ollama's own.
    """


class HangUp:
    """Hangs up one call's connection from another thread.

    httpx applies a read timeout to each read, not to the whole response, so
    a stream that stalls after its first tokens blocks one read for the whole
    read timeout from the moment of the stall, past any deadline the caller
    had (issue #887), and a caller that gives up on it cannot wake the thread
    blocked in that read either (issue #904). Shutting the socket down
    (unlike closing it) wakes a read blocked on it in another thread, which
    then fails, and the server sees the hang-up, which is how Ollama is told
    to stop.

    :func:`stream_chat` and :func:`chat` (which reads its one answer over a
    streamed response, issue #936) arm it with the call's socket as soon as
    the transport hands one over, and finish it when the response ends.
    Ollama sends its headers only with the first token, so the socket is
    taken when the connection is made (issue #935): a call hung up while the
    prompt is prefilled, or while it waits behind another call, is cut off
    at once rather than when the first token comes. A request sent over a
    reused connection offers no socket until its response headers, and is
    armed then. :meth:`hang_up` may be called from any thread at any time:
    before the call is armed it is remembered and carried out the moment it
    is, and once the stream has ended it cuts nothing. A request and the
    stream's end take one lock, so a stream that ended on its own is never
    cut afterwards (review of #887). One instance serves one call; a call
    sent again in its place takes :meth:`renewed`, which this one's
    :meth:`hang_up` then reaches.

    Attributes:
        fired: Set once the socket has been shut down.
        at_deadline: Whether the hang-up was the call's ``stop_at`` passing,
            rather than a caller asking.
    """

    def __init__(self) -> None:
        self.fired = threading.Event()
        self.at_deadline = False
        self._lock = threading.Lock()
        self._armed = False
        self._connection: socket.socket | None = None
        self._wanted = False
        self._done = False
        self._successor: HangUp | None = None

    def hang_up(self) -> None:
        """Hang up now, or as soon as the response begins."""
        self._request(at_deadline=False)

    def renewed(self) -> "HangUp":
        """The hang-up for a call sent again in this one's place.

        From now on :meth:`hang_up` reaches the new call, and a hang-up
        already asked for -- during this call, or after it ended and before
        the new one was sent -- is carried to it, so the new call is cut off
        the moment it connects (tarmar-studio #251).

        A call already sent again in this one's place (:func:`stream_chat`
        retrying a dead runner, #408) holds the latest request, a hang-up
        asked after it ended included, so a further call is renewed from the
        end of that chain: :func:`stream_chat_structured`'s fallback after a
        retried first request is then hung up as the caller asked.
        """
        with self._lock:
            latest = self._successor
        if latest is not None:
            return latest.renewed()
        successor = HangUp()
        with self._lock:
            self._successor = successor
            wanted, at_deadline = self._wanted, self.at_deadline
        if wanted:
            successor._request(at_deadline=at_deadline)
        return successor

    def _deadline_reached(self) -> None:
        self._request(at_deadline=True)

    def _request(self, *, at_deadline: bool) -> None:
        with self._lock:
            successor = self._successor
            if successor is None:
                if self._wanted:
                    return
                # Noted even once the stream has ended, so a call sent again
                # in its place is hung up too; an ended stream is not cut.
                self._wanted = True
                self.at_deadline = at_deadline
                if self._armed and not self._done:
                    self._shut_down()
                return
        successor._request(at_deadline=at_deadline)

    def _connected(self, network_stream: Any) -> None:
        """Take a new connection's socket, before the request goes out."""
        connection = network_stream.get_extra_info("socket")
        if connection is None:
            logger.debug(
                "The transport offers no socket at connect; the hang-up waits "
                "for the response headers"
            )
            return
        self._take(connection, "connect")

    def _request_sent(self) -> None:
        """Note a request that went out with no socket taken yet.

        That is a reused connection, or a new one whose transport offered no
        socket at connect.
        """
        with self._lock:
            armed = self._armed
        if not armed:
            logger.debug(
                "No socket was taken before the request went out; the hang-up "
                "waits for the response headers"
            )

    def _arm(self, response: httpx.Response) -> None:
        """Take the response's socket, unless one was taken at connect."""
        network_stream = response.extensions.get("network_stream")
        connection = (
            None if network_stream is None else network_stream.get_extra_info("socket")
        )
        self._take(connection, "the response headers")

    def _take(self, connection: socket.socket | None, stage: str) -> None:
        """Arm with ``connection``; hang up at once if already asked to.

        The first socket taken is kept: the response's, when one was taken
        at connect, is the same socket.
        """
        with self._lock:
            if self._armed:
                return
            self._armed = True
            self._connection = connection
            logger.debug("The hang-up holds the call's socket from %s", stage)
            if self._wanted and not self._done:
                self._shut_down()

    def _shut_down(self) -> None:
        """Shut the socket down; the caller holds the lock."""
        if self._connection is None:
            logger.warning("A stream to hang up exposes no socket to shut down")
            return
        self.fired.set()
        try:
            self._connection.shutdown(socket.SHUT_RDWR)
        except OSError as already_closed:
            # The peer closed the socket as the hang-up came; there is
            # nothing left to cut off.
            logger.debug("Hang-up found the stream closed: %s", already_closed)

    def _finish(self) -> None:
        """The stream ended; from now on nothing hangs it up."""
        with self._lock:
            self._done = True


@dataclass
class _CallBound:
    """One call's ``stop_at`` and hang-up, set up before the request is sent.

    Shared by :func:`stream_chat` and :func:`chat` so both hold the model to
    the same bound (issue #936).

    Attributes:
        timeout: The timeout to send with: the caller's, with the read held
            to the time left when there is a deadline.
        hang_up: The hang-up the call arms with its socket, or ``None`` for
            a call with neither a deadline nor a caller's hang-up.
        read_held_to_deadline: Whether the read timeout was shortened to the
            time left, so a read timeout means the deadline passed.
        timer: Hangs the call up when the deadline passes.

    The bound is not exact before the connection is made: the connect and
    pool timeouts (10 s each in :data:`CHAT_TIMEOUT`) are not held to the
    deadline, and the hang-up has no socket until the connection is made,
    so a call can outlive ``stop_at`` by about 10 s while it connects. Over
    a reused connection the socket comes only with the response headers;
    every call here opens its own connection, so none is reused.
    """

    timeout: httpx.Timeout
    hang_up: HangUp | None
    read_held_to_deadline: bool = False
    timer: threading.Timer | None = None

    def trace(self, event: str, info: Mapping[str, Any]) -> None:
        """httpcore's ``trace`` extension: arm the hang-up at connect (#935).

        Args:
            event: httpcore's event name, such as
                ``connection.connect_tcp.complete``.
            info: The event's details; a connect's ``return_value`` is the
                new network stream.
        """
        if self.hang_up is None:
            return
        if event in CONNECTED_TRACE_EVENTS:
            self.hang_up._connected(info["return_value"])
        elif event == REQUEST_SENT_TRACE_EVENT:
            self.hang_up._request_sent()

    def arm(self, response: httpx.Response) -> None:
        """Hand the hang-up the response's socket, if it has none yet."""
        if self.hang_up is not None:
            self.hang_up._arm(response)

    def explain(self, cut: httpx.TransportError) -> Exception | None:
        """What ``cut`` was, when this bound caused it; ``None`` otherwise.

        A read held to the deadline that timed out is the deadline, whatever
        the hang-up says by the time this runs. A hang-up wakes a read with
        the connection's end, never with a timeout, so a ``ReadTimeout`` is
        the read's own bound running out; a caller who hangs up between that
        and this, as a turn giving up at the same deadline does, did not end
        the call, and the error says what did (issue #955).
        """
        if self.read_held_to_deadline and isinstance(cut, httpx.ReadTimeout):
            return StreamDeadlinePassed("a read waited past the deadline")
        if self.hang_up is not None and self.hang_up.fired.is_set():
            if self.hang_up.at_deadline:
                return StreamDeadlinePassed("the call was cut off at its deadline")
            return StreamHungUp("the call was hung up on")
        return None

    def finish(self) -> None:
        """The call ended; nothing hangs it up from now on."""
        if self.hang_up is not None:
            self.hang_up._finish()
        if self.timer is not None:
            self.timer.cancel()


def _bound_call(
    timeout: httpx.Timeout, stop_at: float | None, hang_up: HangUp | None
) -> _CallBound:
    """Hold a call to ``stop_at``: the read timeout, and a hang-up there.

    Raises:
        StreamDeadlinePassed: ``stop_at`` has already passed; nothing is sent.
    """
    if stop_at is None:
        return _CallBound(timeout=timeout, hang_up=hang_up)
    if hang_up is None:
        hang_up = HangUp()
    left = stop_at - time.monotonic()
    if left <= 0:
        raise StreamDeadlinePassed("the deadline passed before the call was made")
    read_held_to_deadline = timeout.read is None or timeout.read > left
    if read_held_to_deadline:
        timeout = httpx.Timeout(
            connect=timeout.connect,
            read=left,
            write=timeout.write,
            pool=timeout.pool,
        )
    timer = threading.Timer(left, hang_up._deadline_reached)
    timer.daemon = True
    timer.start()
    return _CallBound(
        timeout=timeout,
        hang_up=hang_up,
        read_held_to_deadline=read_held_to_deadline,
        timer=timer,
    )


@contextmanager
def open_stream(
    method: str,
    url: str,
    *,
    json: dict[str, Any],
    timeout: httpx.Timeout,
    extensions: dict[str, Any],
) -> Iterator[httpx.Response]:
    """Send one request on a connection of its own and stream its response.

    The one place a call here opens a connection, and the name the suite's
    conftest replaces so no test reaches a real Ollama. What
    ``httpx.stream`` does, which takes no request ``extensions``, so it
    cannot carry httpcore's ``trace`` (issue #935). A client per call, as
    ``httpx.stream`` made, so no call reuses another's connection.

    Args:
        method: The HTTP method.
        url: The URL to send it to.
        json: The JSON request body.
        timeout: The call's timeouts.
        extensions: The request's extensions, such as ``trace``.

    Yields:
        The response, its body not yet read.
    """
    with (
        httpx.Client(timeout=timeout) as client,
        client.stream(method, url, json=json, extensions=extensions) as response,
    ):
        yield response


def _note_runner_failed(url: str, model: str, response: httpx.Response) -> None:
    """Log a request the model's worker died under, before it is sent again.

    Logged as a warning on every occurrence, so the deaths still show in the
    log once the second request has hidden them from the player
    (tarmar-studio #408). Ollama's own words, when its answer carried any.
    """
    logger.warning(
        "Ollama answered %d to %s for model %s before any of the reply, as it "
        "does when the model's worker dies; asking once more (tarmar-studio "
        "#408): %s",
        response.status_code,
        url,
        model,
        response.text,
    )


def stream_chat(
    model: str,
    messages: list[dict[str, str]],
    *,
    options: dict[str, Any] | None = None,
    think: bool | None = None,
    base_url: str | None = None,
    timeout: httpx.Timeout | None = None,
    stop_at: float | None = None,
    hang_up: HangUp | None = None,
    on_done: Callable[[str], None] | None = None,
    response_format: dict[str, Any] | None = None,
) -> Generator[str]:
    """Stream chat tokens from Ollama. Yields content strings as they arrive.

    A request answered :data:`RUNNER_FAILED_STATUS` is sent once more
    (tarmar-studio #408). That status comes with the headers, before any
    token, so nothing of the reply has been yielded when it does; a failure
    once the reply has begun is Ollama's error line, which is raised as
    :class:`StreamReportedError` and never sent again. The second request is
    held to the same ``stop_at``, and takes :meth:`HangUp.renewed`, so the
    caller's ``hang_up`` reaches whichever request is running. A second
    failure is raised.

    See :func:`chat_payload` for ``think`` and ``response_format``, and
    :func:`_base_url` for ``base_url``. A runner that refuses
    ``response_format`` answers with its status before any token, so the
    refusal is raised on the first read; :func:`stream_chat_structured`
    catches it there. ``timeout`` replaces :data:`CHAT_TIMEOUT` for a call that
    must end sooner. Closing the generator closes the connection, which is
    how Ollama is told to stop.

    Args:
        stop_at: A ``time.monotonic()`` past which the call does not hold the
            model. Its connection is hung up there, during the prefill
            before the first token (issue #935) or while a read is waiting
            on a stalled stream (issue #887), and the read timeout is held
            to the time left as well.
        hang_up: A :class:`HangUp` another thread can use to end the call at
            any time, such as a turn that has given up on it (issue #904),
            including while the prompt is still prefilled (issue #935).
        on_done: Called once with the reply's ``done_reason`` (``""`` when
            Ollama sends none) as its last chunk is read, before the stream
            ends; :data:`DONE_REASON_LENGTH` is a reply cut at its cap
            (tarmar-studio #251). A callback rather than a return value
            because the tokens stay a plain stream of text for every caller,
            and a generator's return value is lost to a ``for`` loop and to
            the reader thread the turn engine reads a call on. Not called
            for a stream that ends any other way.

    Raises:
        StreamDeadlinePassed: ``stop_at`` passed: before the call, while its
            headers were awaited, or while the stream was read.
        StreamHungUp: ``hang_up`` was used while a read was waiting.
        httpx.HTTPStatusError: On a non-2xx answer.
        StreamReportedError: Ollama sent an error line after the stream began.
    """
    url = f"{_base_url(base_url)}/api/chat"
    payload = chat_payload(
        model,
        messages,
        stream=True,
        options=options,
        think=think,
        response_format=response_format,
    )
    call_timeout = CHAT_TIMEOUT if timeout is None else timeout

    def send(this_hang_up: HangUp | None) -> Generator[str]:
        return _stream_once(url, payload, call_timeout, stop_at, this_hang_up, on_done)

    answer = send(hang_up)
    try:
        first = next(answer, None)
    except httpx.HTTPStatusError as error:
        if error.response.status_code != RUNNER_FAILED_STATUS:
            raise
        _note_runner_failed(url, model, error.response)
        yield from send(None if hang_up is None else hang_up.renewed())
        return
    try:
        if first is not None:
            yield first
            yield from answer
    finally:
        answer.close()


def _stream_once(
    url: str,
    payload: dict[str, Any],
    timeout: httpx.Timeout,
    stop_at: float | None,
    hang_up: HangUp | None,
    on_done: Callable[[str], None] | None,
) -> Generator[str]:
    """One streamed chat request: :func:`stream_chat` without the second try.

    Raises:
        What :func:`stream_chat` raises.
    """
    bound = _bound_call(timeout, stop_at, hang_up)
    try:
        with open_stream(
            "POST",
            url,
            json=payload,
            timeout=bound.timeout,
            extensions={"trace": bound.trace},
        ) as resp:
            if resp.status_code == RUNNER_FAILED_STATUS:
                # Read so the failure's own words can be logged (#408).
                resp.read()
            resp.raise_for_status()
            bound.arm(resp)
            for line in resp.iter_lines():
                if not line:
                    continue
                data = json.loads(line)
                if "error" in data:
                    raise StreamReportedError(str(data["error"]))
                content = data.get("message", {}).get("content", "")
                if content:
                    yield content
                if data.get("done"):
                    if on_done is not None:
                        on_done(str(data.get("done_reason") or ""))
                    return
    except httpx.TransportError as cut:
        explained = bound.explain(cut)
        if explained is None:
            raise
        raise explained from cut
    finally:
        bound.finish()


def chat(
    model: str,
    messages: list[dict[str, str]],
    *,
    options: dict[str, Any] | None = None,
    think: bool | None = None,
    response_format: dict[str, Any] | None = None,
    base_url: str | None = None,
    stop_at: float | None = None,
) -> str:
    """One non-streaming chat call; returns the reply's ``content``.

    Used where the whole answer is needed before anything can happen with
    it -- a structured extraction (issue #344) is parsed as JSON, not shown
    token by token. See :func:`chat_payload` for ``think`` and
    ``response_format``, and :func:`_base_url` for ``base_url``.

    An answer of :data:`RUNNER_FAILED_STATUS` is asked for once more, within
    the same ``stop_at``, as :func:`stream_chat` does (tarmar-studio #408).

    The answer is still read over a streamed response, so the connection can
    be hung up at ``stop_at`` while its body is read, as :func:`stream_chat`
    does. Ollama sends a non-streaming answer's headers only once the whole
    answer is written; the connection is hung up at ``stop_at`` while that
    wait goes on too, since the socket is taken at connect (issue #935).

    Args:
        stop_at: A ``time.monotonic()`` past which the call does not hold the
            model; see :func:`stream_chat`.

    Raises:
        StreamDeadlinePassed: ``stop_at`` passed before or during the call.
        httpx.HTTPStatusError: On a non-2xx answer.
    """
    payload = chat_payload(
        model,
        messages,
        stream=False,
        options=options,
        think=think,
        response_format=response_format,
    )
    url = f"{_base_url(base_url)}/api/chat"
    resp = post_within(url, payload, timeout=CHAT_TIMEOUT, stop_at=stop_at)
    if resp.status_code == RUNNER_FAILED_STATUS:
        _note_runner_failed(url, model, resp)
        resp = post_within(url, payload, timeout=CHAT_TIMEOUT, stop_at=stop_at)
    resp.raise_for_status()
    return str(resp.json().get("message", {}).get("content", ""))


def post_within(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: httpx.Timeout,
    stop_at: float | None,
) -> httpx.Response:
    """POST ``payload`` to Ollama and read the whole answer by ``stop_at``.

    What :func:`chat` sends its one answer through, and what
    :mod:`gm.retrieval` embeds a turn's query through (issue #315): the
    connection is hung up at ``stop_at`` however the time went, connecting,
    waiting for the answer or reading it, where httpx's timeouts bound each
    phase on its own. The bound is as exact as :class:`_CallBound` says,
    which for a ``timeout`` no longer than the time left is the whole call.

    Args:
        url: The endpoint, such as ``.../api/chat``.
        payload: The JSON request body.
        timeout: The call's timeouts; the read is held to the time left.
        stop_at: A ``time.monotonic()`` past which the call is cut off, or
            ``None`` for one bounded by ``timeout`` alone.

    Returns:
        The response, read in full; its status is not checked.

    Raises:
        StreamDeadlinePassed: ``stop_at`` passed before or during the call.
        httpx.TransportError: The call failed some other way.
    """
    bound = _bound_call(timeout, stop_at, None)
    try:
        with open_stream(
            "POST",
            url,
            json=payload,
            timeout=bound.timeout,
            extensions={"trace": bound.trace},
        ) as resp:
            bound.arm(resp)
            resp.read()
    except httpx.TransportError as cut:
        explained = bound.explain(cut)
        if explained is None:
            raise
        raise explained from cut
    finally:
        bound.finish()
    return resp


def list_models(*, base_url: str | None = None) -> list[str]:
    """Every model name Ollama reports from ``GET /api/tags``.

    Used to tell "the server is down" apart from "the server is up but has
    not pulled this model", which are different things to tell a person.

    Args:
        base_url: See :func:`_base_url`.

    Returns:
        The model names, e.g. ``["llama3:8b", "nomic-embed-text:latest"]``.

    Raises:
        httpx.HTTPError: On a transport failure or non-2xx response.
    """
    response = httpx.get(f"{_base_url(base_url)}/api/tags", timeout=CHAT_TIMEOUT)
    response.raise_for_status()
    entries = response.json().get("models", [])
    return [str(entry.get("model", "")) for entry in entries]


def chat_structured(
    model: str,
    build_messages: Callable[..., list[dict[str, str]]],
    schema: dict[str, Any],
    *,
    refusal_kept_seconds: float,
    options: dict[str, Any] | None = None,
    base_url: str | None = None,
    stop_at: float | None = None,
) -> str:
    """Ask the model for schema-constrained JSON, and return its raw reply.

    Non-streaming, reasoning off, ``format`` = ``schema``. A runner that
    refuses ``format`` (see
    :data:`STRUCTURED_OUTPUT_UNAVAILABLE_STATUS`) is asked once more with the
    schema written into the prompt instead, and asked that way at once for
    ``refusal_kept_seconds`` after (:func:`_constrained`, which the turn's
    streamed plan shares).
    The web GM's ``/character`` (issue #344), its ledger's per-turn intent
    read (issue #356) and the offline CLI's ``/character`` all go through
    it, so they cannot drift apart.

    Args:
        model: The model name as Ollama knows it.
        build_messages: Builds the call's messages; called with
            ``schema_in_prompt=True`` on the fallback path.
        schema: The JSON schema to constrain the answer to.
        refusal_kept_seconds: How long a refusal of ``format`` is trusted;
            see :func:`_constrained`.
        options: The ``options`` object for the call.
        base_url: See :func:`_base_url`.
        stop_at: One ``time.monotonic()`` deadline for the call and its
            fallback together, so a runner that refuses ``format`` does not
            double the time the model is held (issue #936).

    Returns:
        The model's reply, unparsed -- each caller owns how it reads and how
        it reports a malformed one.

    Raises:
        httpx.HTTPStatusError: On any non-2xx other than the runner saying it
            cannot constrain output.
        StreamDeadlinePassed: ``stop_at`` passed.
    """

    def ask(
        messages: list[dict[str, str]], response_format: dict[str, Any] | None
    ) -> Iterator[str]:
        yield chat(
            model,
            messages,
            options=options,
            think=False,
            response_format=response_format,
            base_url=base_url,
            stop_at=stop_at,
        )

    return "".join(
        _constrained(
            model,
            build_messages,
            schema,
            base_url=base_url,
            refusal_kept_seconds=refusal_kept_seconds,
            ask=ask,
        )
    )


def stream_chat_structured(
    model: str,
    build_messages: Callable[..., list[dict[str, str]]],
    schema: dict[str, Any],
    *,
    refusal_kept_seconds: float,
    options: dict[str, Any] | None = None,
    base_url: str | None = None,
    stop_at: float | None = None,
    hang_up: HangUp | None = None,
    on_done: Callable[[str], None] | None = None,
) -> Generator[str]:
    """:func:`stream_chat` held to ``schema``, reasoning off (tarmar-studio #251).

    The streamed twin of :func:`chat_structured`, through the same
    :func:`_constrained`: ``format`` = ``schema``, and for a runner that
    refuses it, the messages ``build_messages(schema_in_prompt=True)``
    builds, without ``format``. The refusal comes before any token, so a
    caller reads one stream either way; ``on_done`` hears how the reply that
    was answered ended.

    Args:
        model: The model name as Ollama knows it.
        build_messages: Builds the call's messages; called with
            ``schema_in_prompt=True`` on the fallback path.
        schema: The JSON schema to constrain the answer to.
        refusal_kept_seconds: How long a refusal of ``format`` is trusted;
            see :func:`_constrained`.
        options: The ``options`` object for the call.
        base_url: See :func:`_base_url`.
        stop_at: One deadline for the call and its fallback together.
        hang_up: Hangs up whichever request is running: the fallback takes
            :meth:`HangUp.renewed`.
        on_done: See :func:`stream_chat`.

    Raises:
        httpx.HTTPStatusError: On any non-2xx other than the runner saying it
            cannot constrain output.
        StreamDeadlinePassed: ``stop_at`` passed.
        StreamHungUp: ``hang_up`` was used.
    """
    asked: list[HangUp | None] = []

    def ask(
        messages: list[dict[str, str]], response_format: dict[str, Any] | None
    ) -> Iterator[str]:
        # The first request this call sends takes the caller's hang-up; one
        # sent again in its place takes a renewed one, which the caller's
        # still reaches.
        this_hang_up = hang_up.renewed() if asked and hang_up is not None else hang_up
        asked.append(this_hang_up)
        return stream_chat(
            model,
            messages,
            options=options,
            think=False,
            base_url=base_url,
            stop_at=stop_at,
            hang_up=this_hang_up,
            on_done=on_done,
            response_format=response_format,
        )

    yield from _constrained(
        model,
        build_messages,
        schema,
        base_url=base_url,
        refusal_kept_seconds=refusal_kept_seconds,
        ask=ask,
    )


def _constrained(
    model: str,
    build_messages: Callable[..., list[dict[str, str]]],
    schema: dict[str, Any],
    *,
    base_url: str | None,
    refusal_kept_seconds: float,
    ask: Callable[[list[dict[str, str]], dict[str, Any] | None], Iterator[str]],
) -> Generator[str]:
    """Ask with ``format`` = ``schema``; for a runner that refuses it, ask
    without, with the schema in the prompt.

    The one place that fallback lives: :func:`chat_structured` and
    :func:`stream_chat_structured` both come through here, so they cannot
    drift apart. A refusal is remembered for the (Ollama URL, model) pair,
    and calls in the next ``refusal_kept_seconds`` send the fallback at once,
    so a runner that refuses ``format`` costs one refused request per process
    in that time, not one per call; after it ``format`` is asked again, so an
    Ollama upgraded meanwhile is used (tarmar-studio #251).

    Args:
        model: The model name as Ollama knows it.
        build_messages: Builds the messages; called with
            ``schema_in_prompt=True`` for the fallback.
        schema: The JSON schema to constrain the answer to.
        base_url: See :func:`_base_url`.
        refusal_kept_seconds: How long a refusal is trusted.
        ask: Sends one request: the messages, and the ``format`` to send or
            ``None``. Nothing is sent until its iterator is first read,
            which is where a refusal is raised.

    Yields:
        What the answered request yields.

    Raises:
        httpx.HTTPStatusError: On any non-2xx other than the runner saying it
            cannot constrain output.
    """
    refused_key = (_base_url(base_url), model)
    with _FORMAT_REFUSED_LOCK:
        refused_at = _FORMAT_REFUSED.get(refused_key)
        if refused_at is not None and _now() - refused_at >= refusal_kept_seconds:
            del _FORMAT_REFUSED[refused_key]
            refused_at = None
    if refused_at is None:
        try:
            answer = ask(build_messages(), schema)
            first = next(answer, None)
        except httpx.HTTPStatusError as error:
            if error.response.status_code != STRUCTURED_OUTPUT_UNAVAILABLE_STATUS:
                raise
            with _FORMAT_REFUSED_LOCK:
                _FORMAT_REFUSED[refused_key] = _now()
            logger.warning(
                "Model %s at %s takes no structured output; sending the schema "
                "in the prompt for the next %g s",
                model,
                refused_key[0],
                refusal_kept_seconds,
            )
        else:
            try:
                if first is not None:
                    yield first
                    yield from answer
            finally:
                close = getattr(answer, "close", None)
                if close is not None:
                    close()
            return
    yield from ask(build_messages(schema_in_prompt=True), None)


def format_refusals() -> tuple[tuple[str, str], ...]:
    """The runners remembered as refusing ``format``, by origin and model.

    For tests: the root conftest fails a test that ends with any (#433).
    """
    with _FORMAT_REFUSED_LOCK:
        return tuple(_FORMAT_REFUSED)


def forget_format_refusals() -> None:
    """Forget every runner that refused ``format``, so each is asked again.

    For tests: ``common.test_helpers.format_refusal``, the one way a test makes
    a runner refuse, calls it when that test ends, so no other test starts
    from a process that has seen the refusal, under any runner (#433).
    """
    with _FORMAT_REFUSED_LOCK:
        _FORMAT_REFUSED.clear()
