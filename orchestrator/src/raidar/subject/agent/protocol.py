"""The boundary every native agent (a Harbor installed agent run by Raidar) implements.

The workflow runner drives one native agent per turn and knows nothing of the harness behind it:
what must differ between harnesses is behind these six methods and two classmethods, implemented
by ``raidar.subject.agent.adapters.isolated_codex.IsolatedCodex`` and
``raidar.subject.agent.adapters.isolated_claude.IsolatedClaudeCode`` (private to the adapters:
callers reach a native agent through ``raidar.subject.agent.native``).

- ``isolate`` prepares the turn's home, flags and environment on every dispatch (first turn and
  resumed) and sets ``harness_isolation`` (what was applied, or ``None`` before the first call).
- ``process_facts`` is what the agent process ran with (user, ``PATH``, ``TMPDIR``), read by the
  same shell start-up as the command, for the trial's parity record.
- ``accounting`` turns the turn's populated ``AgentContext`` into ``(turn delta, session total)``:
  a harness whose context holds a running session total subtracts the previous total, one whose
  context holds only the turn's usage adds it to the previous total. Usage the harness did not
  record is unknown (``None``), never zero.
- ``last_message`` is the turn's own final text, read from this turn's records only: a resumed
  turn that said nothing new has no last message, it never inherits the previous turn's reply.
- ``session_store`` names what must stay in place, relative to the agent log root, for the next
  turn to resume. The runner copies logs and never moves or deletes these.
- ``session_audit`` is what the isolation check needs, normalized from the harness's own
  records; see ``SessionAudit``. Records that are missing or cannot show something are
  ``unmeasured``, never a pass.
- ``credentials`` (class-level, no instance) says whether a host environment can authenticate the
  harness and where a file-backed session login is kept; see ``Credentials``.
- ``state_paths`` (class-level) lists the harness state the per-step reset returns to baseline;
  see ``StatePath``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence, Set as AbstractSet
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from pydantic import JsonValue

from raidar.subject.agent.records import Credentials, StatePath
from raidar_contract.agent_records import Tokens

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext

type JsonRecord = dict[str, JsonValue]
"""One JSON-lines row an audit parsed: a JSON object."""
type RowUnderstood = Callable[[JsonRecord], bool]
"""Whether an adapter's audit parser reads a row of this shape."""
type SessionStoreLookup = Callable[[object], tuple[str, ...]]
"""Bound method returning a native agent's persisted session store directory names."""
type StreamPreprocessor = Callable[[str], str]
"""Optional cleanup pass applied to raw CLI stream text before parsing."""
type EventFailureInspector = Callable[
    [Sequence[Mapping[str, object]]], tuple[bool, dict[str, str] | None]
]
"""Inspect parsed stream events and return ``(suppress_non_json_fallback, failure)``."""


class IsolationError(RuntimeError):
    """The container or the agent's configuration would let host settings reach the harness."""


class NativeAgent(Protocol):
    """A Harbor installed agent that Raidar isolates, resumes, meters and audits."""

    harness_isolation: dict[str, Any] | None

    async def isolate(self, environment: BaseEnvironment) -> None: ...

    def process_facts(self) -> dict[str, str | None] | None: ...

    def accounting(
        self, context: AgentContext, previous: Tokens | None
    ) -> tuple[Tokens | None, Tokens | None]: ...

    def last_message(self, turn_dir: Path) -> str | None: ...

    def session_store(self) -> tuple[str, ...]: ...

    def session_audit(self, turn_dir: Path) -> dict[str, Any]: ...

    def provider_failure(self, turn_dir: Path) -> dict[str, str] | None: ...

    @classmethod
    def credentials(cls, env: Mapping[str, str]) -> Credentials: ...

    @classmethod
    def state_paths(cls) -> tuple[StatePath, ...]: ...


def tokens_of(context: AgentContext) -> Tokens | None:
    """The token counts of ``context``; ``None`` when the harness recorded no count."""
    counts = (context.n_input_tokens, context.n_cache_tokens, context.n_output_tokens)
    if any(count is None for count in counts):
        return None
    n_input, n_cached, n_output = cast(tuple[int, int, int], counts)
    return Tokens(n_input, n_cached, n_output, context.cost_usd)


def cumulative_accounting(
    context: AgentContext, previous: Tokens | None
) -> tuple[Tokens | None, Tokens | None]:
    """``(delta, total)`` when the context holds the session's running total."""
    total = tokens_of(context)
    if total is None:
        return None, None
    return (total if previous is None else total.minus(previous)), total


def per_turn_accounting(
    context: AgentContext, previous: Tokens | None
) -> tuple[Tokens | None, Tokens | None]:
    """``(delta, total)`` when the context holds only this turn's usage."""
    delta = tokens_of(context)
    if delta is None:
        return None, None
    return delta, (delta if previous is None else previous.plus(delta))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fixed_session_store(directory: str) -> SessionStoreLookup:
    """Build a ``session_store`` method returning one persisted log subdirectory."""

    def _session_store(_self: object) -> tuple[str, ...]:
        return (directory,)

    return _session_store


def refuse_harbor_native_inputs(
    *,
    error_type: type[IsolationError],
    skills_dir: object,
    skills_destination: str,
    mcp_servers: object,
    mcp_destination: str,
) -> None:
    """Refuse Harbor ``skills_dir`` and ``mcp_servers`` inputs that leak host configuration."""
    if skills_dir:
        raise error_type(
            f"a Harbor skills_dir ({skills_dir}) would be copied into {skills_destination}; "
            "workflow skills go in the workspace"
        )
    if mcp_servers:
        raise error_type(f"Harbor MCP servers would be written into {mcp_destination}")


def normalize_auth_mode(
    value: str | None,
    *,
    env_var: str,
    valid_modes: Sequence[str],
    default: str = "auto",
) -> str:
    """Normalize and validate a harness auth mode from an explicit value or environment variable."""
    raw = value if value is not None else os.environ.get(env_var, "")
    normalized = raw.strip().lower()
    if not normalized:
        return default
    if normalized not in valid_modes:
        allowed = ", ".join(valid_modes)
        raise ValueError(f"Unsupported {env_var} '{raw}'. Expected one of: {allowed}.")
    return normalized


def stream_event_types(types: AbstractSet[str]) -> RowUnderstood:
    """Return a row predicate accepting JSON events whose ``type`` is in ``types``."""

    def _matches(event: JsonRecord) -> bool:
        kind = event.get("type")
        return isinstance(kind, str) and kind in types

    return _matches


def unread_json_text(text: str, understood: RowUnderstood) -> int:
    """Non-blank lines of JSON-lines text that are not JSON objects the adapter understands."""
    unread = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            unread += 1
            continue
        unread += not (isinstance(record, dict) and understood(record))
    return unread


def unread_json_lines(path: Path, understood: RowUnderstood) -> int:
    """Non-blank lines of a JSON-lines record that are not JSON objects the adapter understands.

    ``understood`` accepts only the record shapes the adapter's parser reads. An audit that skips
    a line (not JSON, or valid JSON in an unsupported shape such as ``{"foo": "bar"}``) never saw
    what it held, so it reports the count as ``unmeasured``, never as a clean record.
    """
    return unread_json_text(path.read_text(encoding="utf-8", errors="replace"), understood)


_AGENT_OUTCOME_ERROR = re.compile(
    r"context[_\s-]*(?:length|window)|maximum context length|prompt is too long"
    r"|max_output_tokens|output token|content[_\s-]*(?:filter|policy)|safety refusal",
    re.IGNORECASE,
)
_PROVIDER_ERROR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "auth",
        re.compile(
            r"\b(?:401|403|unauthorized|forbidden|invalid[_\s-]*api[_\s-]*key"
            r"|authentication[_\s-]*(?:failed|error)|not logged in|invalid[_\s-]*token"
            r"|expired[_\s-]*token|permission[_\s-]*denied)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "quota",
        re.compile(
            r"\b(?:402|insufficient[_\s-]*quota|quota[_\s-]*exceeded|billing[_\s-]*error"
            r"|credit balance|usage limit|spend limit|payment required)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "rate_limit",
        re.compile(
            r"\b(?:429|rate[_\s-]*limit|too many requests|overloaded_error|resource_exhausted)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "server_error",
        re.compile(
            r"\b(?:500|502|503|504|internal server error|bad gateway|service unavailable"
            r"|gateway timeout|api_error|server_error|overloaded)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "network",
        re.compile(
            r"\b(?:econnrefused|econnreset|enotfound|etimedout|connection refused"
            r"|connection reset|fetch failed|network error|socket hang up)\b",
            re.IGNORECASE,
        ),
    ),
)
_MAX_DETAIL_CHARS = 240


def split_stream_lines(stream: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Split a CLI stream into parsed JSON event dicts and non-JSON text lines."""
    events: list[dict[str, Any]] = []
    non_json: list[str] = []
    for raw in stream.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except ValueError:
                non_json.append(line)
            continue
        non_json.append(line)
    return events, non_json


def classify_provider_error(text: str, *, default_kind: str | None = None) -> dict[str, str] | None:
    """Classify an agent stream error into a structured provider failure, or ``None``.

    Agent-outcome failures (context window, output token limit, safety refusal) always return
    ``None`` so they remain graded agent outcomes rather than infrastructure errors.
    """
    detail = " ".join(text.split())
    if not detail or _AGENT_OUTCOME_ERROR.search(detail):
        return None
    snippet = detail[:_MAX_DETAIL_CHARS]
    for kind, pattern in _PROVIDER_ERROR_PATTERNS:
        if pattern.search(detail):
            return {"kind": kind, "detail": snippet}
    if default_kind is not None:
        return {"kind": default_kind, "detail": snippet}
    return None


def extract_event_error_message(event: Mapping[str, object], *, default: str) -> str:
    """Extract a human-readable error message from a CLI stream event."""
    error = event.get("error")
    if isinstance(error, dict):
        data = error.get("data")
        candidates = (
            data.get("message") if isinstance(data, dict) else None,
            error.get("message"),
            error.get("name"),
        )
        for item in candidates:
            if isinstance(item, str) and item:
                return item
    message = event.get("message")
    if isinstance(message, str) and message:
        return message
    if isinstance(error, str) and error.strip():
        return error
    return default


def stream_provider_failure(
    turn_dir: Path,
    stream_file: str,
    inspect_events: EventFailureInspector,
    *,
    preprocess: StreamPreprocessor | None = None,
) -> dict[str, str] | None:
    """Read a CLI stream file and classify any structured or non-JSON provider failure."""
    try:
        stream = (turn_dir / stream_file).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    cleaned = preprocess(stream) if preprocess is not None else stream
    events, non_json = split_stream_lines(cleaned)
    suppress_fallback, failure = inspect_events(events)
    if failure is not None:
        return failure
    if not suppress_fallback and non_json:
        return classify_provider_error("\n".join(non_json))
    return None
