"""One Jev decision over HTTP, ported from ``jev.ts`` ``decide``.

``JevClient.decide`` never raises for transport, provider or schema failures:
it returns a ``JevFailure`` with a typed reason and a safe message, never the
provider body (bodies can echo the input). Question blocks are validated before
any network call and malformed ones raise, because they are programmer errors.

The key is read from ``OPENROUTER_API_KEY`` only. Raidar does not reach into a
personal agent-harness install for it (design memo §3.5).
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import queue
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from pydantic import ValidationError

from raidar.judge.protocol import (
    DEFAULT_TIMEOUT_S,
    JEV_ENDPOINT,
    JEV_MODEL,
    JEV_PINNED_MODEL,
    JEV_STATE_CHAR_LIMIT,
    DecisionResponse,
    JevAnswers,
    JevQuestions,
    answer_matches,
    questions_wire,
    safe_model_id,
    validate_questions,
)

API_KEY_ENV = "OPENROUTER_API_KEY"
_HTTP_PAYMENT_REQUIRED = 402


class FailureReason(StrEnum):
    """Why no usable decision exists; mirrors the ``jev.ts`` watchdog failure vocabulary."""

    MISSING_KEY = "missing_key"
    STATE_TOO_LARGE = "state_too_large"
    NETWORK = "network"
    TIMEOUT = "timeout"
    HTTP_ERROR = "http_error"
    CREDITS = "credits"
    INVALID_RESPONSE = "invalid_response"
    MODEL_MISMATCH = "model_mismatch"
    INVALID_ANSWERS = "invalid_answers"
    CACHE_MISS = "cache_miss"
    CACHE_INVALID = "cache_invalid"


@dataclass(frozen=True)
class JevSuccess:
    answers: JevAnswers
    resolved_model: str
    provider_response_id: str
    cost_usd: float
    input_tokens: int
    output_tokens: int
    latency_ms: int


@dataclass(frozen=True)
class JevFailure:
    reason: FailureReason
    error: str
    latency_ms: int
    http_status: int | None = None
    resolved_model: str | None = None


JevResult = JevSuccess | JevFailure


class TransportTimeoutError(Exception):
    """The request timed out or was cancelled."""


class TransportError(Exception):
    """The request did not reach the provider."""


@dataclass(frozen=True)
class TransportResponse:
    status: int
    body: bytes


class Transport(Protocol):
    """Sends one POST. Raises ``TransportTimeoutError`` or ``TransportError``."""

    def post(
        self, url: str, *, headers: Mapping[str, str], body: bytes, timeout_s: float
    ) -> TransportResponse: ...


def _abort_response(response: Any) -> None:
    fp = getattr(response, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    if sock is not None:
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            sock.close()
        return
    close = getattr(response, "close", None)
    if callable(close):
        with contextlib.suppress(Exception):
            close()


@dataclass(frozen=True)
class _PostRequest:
    url: str
    headers: Mapping[str, str]
    body: bytes
    timeout_s: float
    deadline: float


class _ActiveResponse:
    """Thread-safe handle to the in-flight response so timeout can abort it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._response: Any = None
        self.cancelled = threading.Event()

    def attach(self, response: Any) -> bool:
        with self._lock:
            if self.cancelled.is_set():
                return False
            self._response = response
            return True

    def clear(self) -> None:
        with self._lock:
            self._response = None

    def cancel(self) -> None:
        with self._lock:
            self.cancelled.set()
            response = self._response
            self._response = None
        if response is not None:
            _abort_response(response)


class RequestsTransport:
    """POST with a total deadline, like ``AbortSignal.timeout`` in ``jev.ts``.

    Socket timeouts bound the connect and each read, so a response that trickles
    in can run far past them. The request runs on a daemon worker that streams
    the body (capped at ``max_response_bytes``) and stops at the deadline; when
    the caller times out, it cancels and closes any open response so the worker
    unblocks and exits promptly.
    """

    _CHUNK = 16_384
    _MAX_RESPONSE_BYTES = 1_048_576
    _JOIN_GRACE_S = 0.05

    def __init__(self, *, max_response_bytes: int = _MAX_RESPONSE_BYTES) -> None:
        self._max_response_bytes = max_response_bytes

    def post(
        self, url: str, *, headers: Mapping[str, str], body: bytes, timeout_s: float
    ) -> TransportResponse:
        deadline = time.monotonic() + timeout_s
        request = _PostRequest(url, headers, body, timeout_s, deadline)
        outcome: queue.Queue[TransportResponse | Exception] = queue.Queue(maxsize=1)
        active = _ActiveResponse()

        def work() -> None:
            try:
                outcome.put(self._send(request, active))
            except Exception as error:  # handed to the caller, which re-raises it
                outcome.put(error)

        thread = threading.Thread(target=work, name="jev-request", daemon=True)
        thread.start()
        try:
            result = outcome.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            active.cancel()
            thread.join(timeout=self._JOIN_GRACE_S)
            raise TransportTimeoutError from None
        if isinstance(result, Exception):
            raise result
        return result

    def _read_bounded(self, response: Any, deadline: float, active: _ActiveResponse) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = response.read(self._CHUNK)
            if not chunk:
                break
            if active.cancelled.is_set() or time.monotonic() > deadline:
                raise TransportTimeoutError
            total += len(chunk)
            if total > self._max_response_bytes:
                raise TransportError("Jev response exceeded byte limit")
            chunks.append(chunk)
        return b"".join(chunks)

    def _send(self, request: _PostRequest, active: _ActiveResponse) -> TransportResponse:
        http_request = urllib.request.Request(
            request.url,
            data=request.body,
            headers=dict(request.headers),
            method="POST",
        )
        try:
            with urllib.request.urlopen(http_request, timeout=request.timeout_s) as response:
                if not active.attach(response):
                    raise TransportTimeoutError
                try:
                    payload = self._read_bounded(response, request.deadline, active)
                finally:
                    active.clear()
                return TransportResponse(int(response.status), payload)
        except urllib.error.HTTPError as error:
            with contextlib.closing(error):
                if not active.attach(error):
                    raise TransportTimeoutError from error
                try:
                    payload = self._read_bounded(error, request.deadline, active)
                finally:
                    active.clear()
                return TransportResponse(int(error.code), payload)
        except TimeoutError as error:
            raise TransportTimeoutError from error
        except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
            if active.cancelled.is_set() or isinstance(
                getattr(error, "reason", None), TimeoutError
            ):
                raise TransportTimeoutError from error
            raise TransportError from error


def state_text(state: Any) -> str:
    """The state exactly as serialised into the request body."""
    return json.dumps(state, ensure_ascii=False, allow_nan=False, sort_keys=True)


def api_key_from_env(environ: Mapping[str, str] | None = None) -> str | None:
    value = (environ if environ is not None else os.environ).get(API_KEY_ENV, "").strip()
    return value or None


@dataclass(frozen=True)
class Exchange:
    """One decision attempt as it crossed the wire, for callers that record it.

    ``request_body`` is None when nothing was sent (state too large); ``response`` is None when
    the transport raised (``transport_error`` then names the failure, never a body).
    """

    result: JevResult
    request_body: bytes | None
    response: TransportResponse | None
    transport_error: str | None = None


class JevClient:
    """Jev client for one model id. The key never leaves the Authorization header."""

    def __init__(
        self,
        api_key: str,
        *,
        transport: Transport | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        model: str = JEV_MODEL,
    ) -> None:
        if not api_key:
            raise ValueError("JevClient needs an API key")
        self._api_key = api_key
        self._transport = transport or RequestsTransport()
        self._timeout_s = timeout_s
        self._model = model

    @property
    def api_key(self) -> str:
        return self._api_key

    @property
    def model(self) -> str:
        """The model id every request names."""
        return self._model

    def decide(self, state: Any, questions: JevQuestions) -> JevResult:
        return self.exchange(state, questions).result

    def exchange(self, state: Any, questions: JevQuestions) -> Exchange:
        """One attempt, with the raw request body and response it produced."""
        validate_questions(questions)
        started = time.monotonic()
        serialised = state_text(state)
        if len(serialised) > JEV_STATE_CHAR_LIMIT:
            return Exchange(
                JevFailure(
                    FailureReason.STATE_TOO_LARGE,
                    f"Jev state is {len(serialised)} characters, over {JEV_STATE_CHAR_LIMIT}.",
                    0,
                ),
                None,
                None,
            )
        body = json.dumps(
            {"model": self._model, "state": state, "questions": questions_wire(questions)},
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
        ).encode("utf-8")
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        try:
            response = self._transport.post(
                JEV_ENDPOINT, headers=headers, body=body, timeout_s=self._timeout_s
            )
        except TransportTimeoutError:
            failure = _failure(FailureReason.TIMEOUT, "Jev request timed out.", started)
            return Exchange(failure, body, None, "TransportTimeoutError")
        except TransportError:
            failure = _failure(
                FailureReason.NETWORK, "Jev request failed to reach OpenRouter.", started
            )
            return Exchange(failure, body, None, "TransportError")
        return Exchange(_interpret(response, questions, started), body, response)


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _failure(
    reason: FailureReason,
    error: str,
    started: float,
    *,
    http_status: int | None = None,
    resolved_model: str | None = None,
) -> JevFailure:
    return JevFailure(reason, error, _elapsed_ms(started), http_status, resolved_model)


def _interpret(response: TransportResponse, questions: JevQuestions, started: float) -> JevResult:
    if not 200 <= response.status < 300:
        if response.status == _HTTP_PAYMENT_REQUIRED:
            return _failure(
                FailureReason.CREDITS,
                "OpenRouter is out of credits or at its spending limit (HTTP 402).",
                started,
                http_status=response.status,
            )
        return _failure(
            FailureReason.HTTP_ERROR,
            f"Jev Decisions API returned HTTP {response.status}.",
            started,
            http_status=response.status,
        )
    try:
        parsed = DecisionResponse.model_validate_json(response.body)
    except ValidationError:
        return _failure(
            FailureReason.INVALID_RESPONSE, "Jev returned an invalid decision response.", started
        )
    resolved = safe_model_id(parsed.model)
    if resolved != JEV_PINNED_MODEL:
        return _failure(
            FailureReason.MODEL_MISMATCH,
            "Jev resolved to an unexpected model version; re-evaluate before trusting it.",
            started,
            resolved_model=resolved,
        )
    for question_id, question in questions.items():
        if not answer_matches(question, parsed.answers.get(question_id)):
            return _failure(
                FailureReason.INVALID_ANSWERS,
                f'Jev answer for "{question_id}" is missing or does not match the question.',
                started,
                resolved_model=resolved,
            )
    answers = {question_id: parsed.answers[question_id] for question_id in questions}
    return JevSuccess(
        answers=answers,
        resolved_model=resolved,
        provider_response_id=parsed.id,
        cost_usd=parsed.usage.cost,
        input_tokens=int(parsed.usage.input_tokens),
        output_tokens=int(parsed.usage.output_tokens),
        latency_ms=_elapsed_ms(started),
    )
