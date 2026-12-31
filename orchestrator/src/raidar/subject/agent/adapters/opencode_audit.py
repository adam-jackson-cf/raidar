"""What OpenCode recorded of one turn: final text, usage, session audit and errors.

OpenCode's ``opencode run --format=json`` stream (``opencode.txt``, rewritten on every turn)
emits newline-delimited JSON events: ``step_start``, ``step_finish``, ``text``, ``reasoning``,
``tool_use``, ``user`` and ``error``. Usage is summed deterministically across ``step_finish``
events and priced through Raidar's shared LiteLLM table (never from OpenCode's self-reported
cost). Benign Bun shutdown ``EPIPE`` noise is filtered so it never triggers false unread-line
or provider-failure reports.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from raidar.subject.agent.pricing import price_tokens
from raidar.subject.agent.protocol import (
    classify_provider_error,
    extract_event_error_message,
    split_stream_lines,
    stream_event_types,
    unread_json_text,
)
from raidar_contract.agent_records import SessionAudit, Tokens, source_record

HARNESS = "opencode"
STREAM_FILE = "opencode.txt"
STORE_DIR = "opencode"
DEFAULT_PROVIDER_NAME = "local_openai"
DEFAULT_LOCAL_API_KEY = "local-dummy-key"
OPENCODE_BASE_URL_ENV = "OPENCODE_BASE_URL"
OPENCODE_API_KEY_ENV = "OPENCODE_API_KEY"
OPENCODE_UPSTREAM_MODEL_ENV = "OPENCODE_UPSTREAM_MODEL"
OPENAI_API_KEY_ENV = "OPENAI_API_KEY"
OPENAI_BASE_URL_ENV = "OPENAI_BASE_URL"


def resolve_opencode_base_url(
    get_env: Callable[[str], str | None],
    *,
    explicit: str | None = None,
) -> str | None:
    """Resolve an OpenAI-compatible base URL from explicit config or environment."""
    value = (
        explicit or get_env(OPENCODE_BASE_URL_ENV) or get_env(OPENAI_BASE_URL_ENV) or ""
    ).strip()
    return value or None


STREAM_TYPES = frozenset(
    {"step_start", "step_finish", "text", "reasoning", "tool_use", "user", "error"}
)
_BUN_EPIPE_BLOCK_RE = re.compile(
    r"(?:\d+\s*\|\s*[^\n]*\n)+\s*\^\n"
    r"error:\s*EPIPE:\s*broken pipe,\s*write\n"
    r"(?:\s+at\s+\S+\s+\((?:node:events|internal:streams/destroy):\d+:\d+\)\n?)+",
    re.MULTILINE,
)


def strip_bun_shutdown_epipe(text: str) -> str:
    """Remove benign Bun shutdown EPIPE stack blocks from a stream."""
    return _BUN_EPIPE_BLOCK_RE.sub("", text.replace("\r\n", "\n"))


def is_sole_bun_shutdown_epipe(stderr: str) -> bool:
    """Return whether ``stderr`` consists solely of benign Bun shutdown EPIPE blocks."""
    if not stderr or not stderr.strip():
        return False
    return not strip_bun_shutdown_epipe(stderr).strip()


def parse_terminal_stdout_event(stdout: str) -> tuple[str, str]:
    """Return ``(event_type, part_reason)`` for the last JSON event in ``stdout``."""
    for line in reversed(stdout.splitlines()):
        text = line.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
        except ValueError:
            continue
        if isinstance(obj, dict):
            ev_type = str(obj.get("type") or "")
            part = obj.get("part")
            reason = str(part.get("reason") or "") if isinstance(part, dict) else ""
            return ev_type, reason
    return "", ""


def _read_stream(turn_dir: Path) -> str | None:
    path = turn_dir / STREAM_FILE
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _step_tokens(part: dict[str, Any], model_name: str | None) -> Tokens | None:
    tokens = part.get("tokens")
    if not isinstance(tokens, dict):
        return None
    raw_input = tokens.get("input")
    raw_output = tokens.get("output")
    if not isinstance(raw_input, int) or not isinstance(raw_output, int):
        return None
    cache = tokens.get("cache")
    cache_read = cache.get("read", 0) if isinstance(cache, dict) else 0
    cache_write = cache.get("write", 0) if isinstance(cache, dict) else 0
    if not isinstance(cache_read, int) or not isinstance(cache_write, int):
        return None
    prompt = raw_input + cache_read + cache_write
    cost = (
        price_tokens(
            model_name,
            prompt=prompt,
            completion=raw_output,
            cache_read=cache_read,
            cache_write=cache_write,
        )
        if model_name
        else None
    )
    return Tokens(prompt, cache_read, raw_output, cost)


def opencode_turn_usage(turn_dir: Path, *, model_name: str | None = None) -> Tokens | None:
    """Sum token usage across ``step_finish`` events of the turn's ``opencode.txt``.

    Returns ``None`` when no ``step_finish`` event exists or any event lacks integer counts.
    """
    stream = _read_stream(turn_dir)
    if stream is None:
        return None
    events, _ = split_stream_lines(stream)
    finishes = [event for event in events if event.get("type") == "step_finish"]
    if not finishes:
        return None
    total: Tokens | None = None
    for event in finishes:
        part = event.get("part")
        if not isinstance(part, dict):
            return None
        step_usage = _step_tokens(part, model_name)
        if step_usage is None:
            return None
        total = step_usage if total is None else total.plus(step_usage)
    return total


def opencode_last_message(turn_dir: Path) -> str | None:
    """Return the turn's final assistant ``text`` event, or ``None`` if absent/errored."""
    stream = _read_stream(turn_dir)
    if stream is None:
        return None
    events, _ = split_stream_lines(stream)
    last_text: str | None = None
    for event in events:
        kind = event.get("type")
        if kind == "error":
            last_text = None
            continue
        if kind == "text":
            part = event.get("part")
            if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"]:
                last_text = str(part["text"])
    return last_text


def opencode_session_audit(turn_dir: Path, *, version: str | None = None) -> dict[str, Any]:
    """Normalized session audit over the turn's ``opencode.txt`` stream."""
    stream = _read_stream(turn_dir)
    unmeasured: list[str] = []
    sources: list[dict[str, str]] = []
    records = 0
    if stream is None:
        unmeasured.append("no opencode stream recorded")
    else:
        cleaned = strip_bun_shutdown_epipe(stream)
        events, _ = split_stream_lines(cleaned)
        records = len(events)
        sources.append(source_record(turn_dir, turn_dir / STREAM_FILE))
        unread = unread_json_text(cleaned, stream_event_types(STREAM_TYPES))
        if unread:
            unmeasured.append(
                f"{unread} line(s) of the opencode stream are not JSON objects of a shape "
                "this audit reads: anything in them is unread"
            )
        if not events:
            unmeasured.append("opencode stream recorded no JSON events")
    return SessionAudit(
        harness=HARNESS,
        version=version,
        records=records,
        sources=sources,
        skill_roots=[],
        instructions=[],
        messages=[],
        violations=[],
        unmeasured=unmeasured,
    ).record()


def scan_opencode_provider_events(
    events: Sequence[Mapping[str, object]],
) -> tuple[bool, dict[str, str] | None]:
    """Inspect parsed OpenCode stream events for an unrecovered provider error."""
    completed = False
    last_error: str | None = None
    for event in events:
        kind = event.get("type")
        if kind == "error":
            completed = False
            last_error = extract_event_error_message(event, default="opencode error")
        elif kind == "step_finish":
            completed = True
            last_error = None
    failure = (
        classify_provider_error(last_error, default_kind="provider_error")
        if last_error is not None
        else None
    )
    return completed, failure
