"""What codex recorded of one turn: its final text and the session audit the isolation check reads.

Codex records, at the head of every session rollout (``sessions/**/rollout-*.jsonl``), the skill
roots it found (a ``<skills_instructions>`` message) and the ``AGENTS.md`` text it merged (an
``# AGENTS.md instructions for <dir>`` message with an ``<INSTRUCTIONS>`` block), plus any plugin
recommendation (``<recommended_plugins>``). The turn's final text is the last ``agent_message``
item of the turn's own ``--json`` stream (``codex.txt``, rewritten by every turn), not of the
rollouts, which hold every turn of the session.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from raidar.subject.agent.protocol import (
    classify_provider_error,
    digest,
    split_stream_lines,
    unread_json_lines,
)
from raidar_contract.agent_records import SessionAudit, source_record

HARNESS = "codex"
STREAM_FILE = "codex.txt"
SESSIONS_DIR = "sessions"
SKILL_ROOT = re.compile(r"^- `r\d+` = `(?P<path>[^`]+)`$", re.MULTILINE)
INSTRUCTIONS = re.compile(r"<INSTRUCTIONS>(?P<text>.*?)</INSTRUCTIONS>", re.DOTALL)
SKILLS_BLOCK = "<skills_instructions>"
PLUGINS_BLOCK = "<recommended_plugins>"
AGENTS_BLOCK = "# AGENTS.md instructions for "
DIGESTED_ROLES = frozenset({"developer", "system"})


ROW_TYPES = frozenset({"session_meta", "response_item", "event_msg", "turn_context", "compacted"})
ITEM_TYPES = frozenset(
    {
        "message",
        "reasoning",
        "function_call",
        "function_call_output",
        "custom_tool_call",
        "custom_tool_call_output",
        "local_shell_call",
        "web_search_call",
    }
)
MESSAGE_ROLES = frozenset({"user", "assistant", "developer", "system"})


def _understood_message(payload: dict[str, Any]) -> bool:
    """A message whose role is known and whose every content part is text this audit reads."""
    parts = payload.get("content")
    return (
        payload.get("role") in MESSAGE_ROLES
        and isinstance(parts, list)
        and all(isinstance(part, dict) and isinstance(part.get("text"), str) for part in parts)
    )


def _understood_row(row: dict[str, Any]) -> bool:
    """A rollout row of a known type.

    A ``response_item`` must be a known item kind, and a message must be complete (known role,
    text-only parts): a message variant this audit cannot read could hold instructions, so it is
    unread, never skipped.
    """
    payload = row.get("payload")
    if row.get("type") not in ROW_TYPES or not isinstance(payload, dict):
        return False
    if row["type"] != "response_item":
        return True
    if payload.get("type") not in ITEM_TYPES:
        return False
    return payload["type"] != "message" or _understood_message(payload)


def _rows(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def _message_texts(payload: dict[str, Any]) -> list[str]:
    parts = payload.get("content")
    return [
        part["text"]
        for part in (parts if isinstance(parts, list) else [])
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    ]


def _row_version(row: dict[str, Any]) -> str | None:
    payload = row.get("payload")
    if row.get("type") != "session_meta" or not isinstance(payload, dict):
        return None
    found = payload.get("cli_version")
    return found if isinstance(found, str) else None


def _row_messages(row: dict[str, Any]) -> Iterator[tuple[Any, str]]:
    """``(role, text)`` of every message part of a rollout row."""
    payload = row.get("payload")
    if isinstance(payload, dict) and payload.get("type") == "message":
        for text in _message_texts(payload):
            yield payload.get("role"), text


def codex_session_audit(turn_dir: Path) -> dict[str, Any]:
    """The normalized audit of the codex rollouts under ``turn_dir/sessions`` (module docstring)."""
    rollouts = sorted((turn_dir / SESSIONS_DIR).rglob("rollout-*.jsonl"))
    version: str | None = None
    records = 0
    roots: list[str] = []
    instructions: list[dict[str, str | None]] = []
    messages: list[dict[str, str]] = []
    violations: list[str] = []
    unmeasured: list[str] = []
    if not rollouts:
        unmeasured.append("no rollout recorded")
    for rollout in rollouts:
        unread = unread_json_lines(rollout, _understood_row)
        if unread:
            unmeasured.append(
                f"{unread} line(s) of the rollout {rollout.name} are not JSON objects of a "
                "shape this audit reads: any instruction in them is unread"
            )
        for row in _rows(rollout):
            records += 1
            version = version or _row_version(row)
            messages.extend(_digested_messages(row))
            _classify_row(row, roots, instructions, violations, unmeasured)
    return SessionAudit(
        harness=HARNESS,
        version=version,
        records=records,
        sources=[source_record(turn_dir, rollout) for rollout in rollouts],
        skill_roots=roots,
        instructions=instructions,
        messages=messages,
        violations=violations,
        unmeasured=unmeasured,
    ).record()


def _digested_messages(row: dict[str, Any]) -> list[dict[str, str]]:
    """The role and digest of each of a rollout row's messages from a digested role."""
    return [
        {"role": str(role), "sha256": digest(text)}
        for role, text in _row_messages(row)
        if role in DIGESTED_ROLES
    ]


def _classify_row(
    row: dict[str, Any],
    roots: list[str],
    instructions: list[dict[str, str | None]],
    violations: list[str],
    unmeasured: list[str],
) -> None:
    """Classify every message of a rollout row (``_classify``)."""
    for _role, text in _row_messages(row):
        _classify(text, roots, instructions, violations, unmeasured)


def _classify(
    text: str,
    roots: list[str],
    instructions: list[dict[str, str | None]],
    violations: list[str],
    unmeasured: list[str],
) -> None:
    if text.startswith(PLUGINS_BLOCK):
        violations.append("plugin recommendations reached the agent")
    elif text.startswith(SKILLS_BLOCK):
        roots.extend(SKILL_ROOT.findall(text))
    elif text.startswith(AGENTS_BLOCK):
        merged = INSTRUCTIONS.search(text)
        if merged is None:
            unmeasured.append("an AGENTS.md message has no <INSTRUCTIONS> block")
            return
        folder = text.removeprefix(AGENTS_BLOCK).split("\n", 1)[0].strip() or None
        text = "".join(
            line
            for line in merged["text"].splitlines(keepends=True)
            if line.strip() != "--- project-doc ---"
        )
        instructions.append({"path": folder, "text": text})


def codex_last_message(turn_dir: Path) -> str | None:
    """The turn's last ``agent_message`` text from its own ``--json`` stream, else ``None``."""
    try:
        stream = (turn_dir / STREAM_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found: str | None = None
    for line in stream.splitlines():
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        text = _agent_message(event) if isinstance(event, dict) else None
        if text is not None:
            found = text
    return found


def _agent_message(event: dict[str, Any]) -> str | None:
    item = event.get("item")
    if (
        event.get("type") == "item.completed"
        and isinstance(item, dict)
        and item.get("type") == "agent_message"
        and isinstance(text := item.get("text"), str)
    ):
        return text
    return None


def _event_error_message(event: dict[str, Any]) -> str:
    error = event.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return str(error["message"])
    if isinstance(event.get("message"), str):
        return str(event["message"])
    if isinstance(error, str):
        return error
    return str(event.get("type") or "codex error")


def _scan_codex_events(events: list[dict[str, Any]]) -> tuple[bool, bool, str | None]:
    completed = False
    saw_message = False
    terminal_failed: str | None = None
    last_error: str | None = None
    for event in events:
        kind = event.get("type")
        if kind == "turn.completed":
            completed, last_error, terminal_failed = True, None, None
        elif kind == "turn.failed":
            terminal_failed = _event_error_message(event)
        elif kind == "error":
            completed, last_error = False, _event_error_message(event)
        elif _agent_message(event) is not None:
            saw_message = True
    message = (
        terminal_failed if terminal_failed is not None else (None if completed else last_error)
    )
    return completed, saw_message, message


def codex_provider_failure(turn_dir: Path) -> dict[str, str] | None:
    """Structured provider failure from ``codex.txt``, guarding recovered reconnect retries."""
    try:
        stream = (turn_dir / STREAM_FILE).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    events, non_json = split_stream_lines(stream)
    completed, saw_message, message = _scan_codex_events(events)
    if message is not None:
        return classify_provider_error(message, default_kind="provider_error")
    if not completed and not saw_message and non_json:
        return classify_provider_error("\n".join(non_json))
    return None
