"""Claude Code authentication source resolution shared across runtime layers.

Supports API keys, OAuth tokens, file-backed local subscription credentials
(``~/.claude/.credentials.json`` or ``CLAUDE_CREDENTIALS_PATH``), and opt-in
macOS Keychain credential lookup. Secret payloads are never stored on resolved
metadata or logged.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from raidar.subject.agent.protocol import normalize_auth_mode

CLAUDE_AUTH_MODE_ENV = "CLAUDE_AUTH_MODE"
CLAUDE_FORCE_OAUTH_ENV = "CLAUDE_FORCE_OAUTH"
CLAUDE_CREDENTIALS_PATH_ENV = "CLAUDE_CREDENTIALS_PATH"
CLAUDE_CONFIG_DIR_ENV = "CLAUDE_CONFIG_DIR"
CLAUDE_KEYCHAIN_AUTH_ENV = "CLAUDE_KEYCHAIN_AUTH"
CLAUDE_KEYCHAIN_SERVICE_ENV = "CLAUDE_KEYCHAIN_SERVICE"
CLAUDE_OAUTH_TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
ANTHROPIC_API_KEY_ENV = "ANTHROPIC_API_KEY"
ANTHROPIC_AUTH_TOKEN_ENV = "ANTHROPIC_AUTH_TOKEN"
CREDENTIALS_FILENAME = ".credentials.json"
DEFAULT_KEYCHAIN_SERVICE = "Claude Code-credentials"
VALID_CLAUDE_AUTH_MODES = ("auto", "oauth", "subscription", "api")
_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})
_SECURITY_FRAMEWORK_PATH = "/System/Library/Frameworks/Security.framework/Security"


@dataclass(frozen=True, slots=True)
class ResolvedClaudeAuth:
    """Resolved Claude Code authentication source (never carries secret values)."""

    requested_mode: str
    resolved_mode: str
    source_kind: str
    credentials_path: Path | None
    keychain_service: str | None
    source_label: str


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in _TRUTHY_VALUES


def _valid_credentials_payload(payload: object) -> bool:
    if not isinstance(payload, dict) or not payload:
        return False
    if "claudeAiOauth" in payload:
        oauth = payload["claudeAiOauth"]
        return isinstance(oauth, dict) and bool(oauth)
    return True


def claude_credentials_path(env: Mapping[str, str] | None = None) -> Path:
    """Return the expected file-backed Claude Code credentials path."""
    source = os.environ if env is None else env
    explicit = source.get(CLAUDE_CREDENTIALS_PATH_ENV, "").strip()
    if explicit:
        return Path(explicit).expanduser()
    config_dir = source.get(CLAUDE_CONFIG_DIR_ENV, "").strip()
    if config_dir:
        return Path(config_dir).expanduser() / CREDENTIALS_FILENAME
    return Path.home() / ".claude" / CREDENTIALS_FILENAME


def has_file_backed_claude_auth(credentials_path: Path | None = None) -> bool:
    """Return whether a valid file-backed Claude Code credentials file exists."""
    candidate = credentials_path or claude_credentials_path()
    if not candidate.is_file():
        return False
    try:
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return _valid_credentials_payload(payload)


def claude_keychain_service(env: Mapping[str, str] | None = None) -> str:
    """Return the macOS Keychain service name for Claude Code subscription auth."""
    source = os.environ if env is None else env
    explicit = source.get(CLAUDE_KEYCHAIN_SERVICE_ENV, "").strip()
    if explicit:
        return explicit
    config_dir = source.get(CLAUDE_CONFIG_DIR_ENV, "").strip()
    if config_dir:
        digest = hashlib.sha256(str(Path(config_dir).expanduser()).encode("utf-8")).hexdigest()[:8]
        return f"{DEFAULT_KEYCHAIN_SERVICE}-{digest}"
    return DEFAULT_KEYCHAIN_SERVICE


def is_keychain_auth_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Return whether opt-in macOS Keychain credential staging is enabled."""
    source = os.environ if env is None else env
    return _is_truthy(source.get(CLAUDE_KEYCHAIN_AUTH_ENV)) or bool(
        source.get(CLAUDE_KEYCHAIN_SERVICE_ENV, "").strip()
    )


def _load_keychain_secret_bytes(service: str) -> bytes:
    """Fetch raw generic-password bytes from macOS Security.framework in-process."""
    try:
        security = ctypes.CDLL(_SECURITY_FRAMEWORK_PATH)
    except OSError as exc:
        raise OSError(f"Claude Keychain lookup failed for service {service!r}: {exc}") from exc
    find_fn = security.SecKeychainFindGenericPassword
    find_fn.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    find_fn.restype = ctypes.c_int32
    free_fn = security.SecKeychainItemFreeContent
    free_fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    free_fn.restype = ctypes.c_int32

    service_bytes = service.encode("utf-8")
    pw_len = ctypes.c_uint32(0)
    pw_ptr = ctypes.c_void_p(0)
    status = int(
        find_fn(
            None,
            len(service_bytes),
            service_bytes,
            0,
            None,
            ctypes.byref(pw_len),
            ctypes.byref(pw_ptr),
            None,
        )
    )
    if status != 0 or not pw_ptr.value or pw_len.value == 0:
        raise OSError(f"Claude Keychain entry {service!r} was not found or could not be unlocked.")
    try:
        return ctypes.string_at(pw_ptr.value, pw_len.value).strip()
    finally:
        free_fn(None, pw_ptr)


def read_claude_keychain_credentials(service: str) -> bytes:
    """Read and validate raw Claude Code OAuth JSON bytes from macOS Keychain.

    Errors never include secret bytes or raw Keychain output.
    """
    raw = _load_keychain_secret_bytes(service)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OSError(
            f"Claude Keychain entry {service!r} does not contain valid credentials JSON."
        ) from exc
    if not _valid_credentials_payload(payload):
        raise OSError(f"Claude Keychain entry {service!r} does not contain a usable OAuth payload.")
    return raw


def _resolve_oauth_source(
    *,
    requested_mode: str,
    source: Mapping[str, str],
    cred_path: Path,
    has_file: bool,
) -> ResolvedClaudeAuth | None:
    if source.get(CLAUDE_OAUTH_TOKEN_ENV, "").strip():
        return ResolvedClaudeAuth(
            requested_mode=requested_mode,
            resolved_mode="oauth",
            source_kind="oauth-token",
            credentials_path=None,
            keychain_service=None,
            source_label=CLAUDE_OAUTH_TOKEN_ENV,
        )
    if has_file:
        return ResolvedClaudeAuth(
            requested_mode=requested_mode,
            resolved_mode="oauth",
            source_kind="credentials-file",
            credentials_path=cred_path,
            keychain_service=None,
            source_label="file-backed Claude Code subscription cache",
        )
    if is_keychain_auth_enabled(source):
        return ResolvedClaudeAuth(
            requested_mode=requested_mode,
            resolved_mode="oauth",
            source_kind="keychain",
            credentials_path=None,
            keychain_service=claude_keychain_service(source),
            source_label="macOS Keychain Claude Code subscription",
        )
    return None


def _resolve_api_source(
    *, requested_mode: str, source: Mapping[str, str]
) -> ResolvedClaudeAuth | None:
    if source.get(ANTHROPIC_API_KEY_ENV, "").strip():
        return ResolvedClaudeAuth(
            requested_mode=requested_mode,
            resolved_mode="api",
            source_kind="api-key",
            credentials_path=None,
            keychain_service=None,
            source_label=ANTHROPIC_API_KEY_ENV,
        )
    if source.get(ANTHROPIC_AUTH_TOKEN_ENV, "").strip():
        return ResolvedClaudeAuth(
            requested_mode=requested_mode,
            resolved_mode="api",
            source_kind="auth-token",
            credentials_path=None,
            keychain_service=None,
            source_label=ANTHROPIC_AUTH_TOKEN_ENV,
        )
    return None


def _resolve_auto_claude_auth(
    *,
    requested_mode: str,
    source: Mapping[str, str],
    cred_path: Path,
    has_file: bool,
) -> ResolvedClaudeAuth:
    if has_file:
        return ResolvedClaudeAuth(
            requested_mode=requested_mode,
            resolved_mode="oauth",
            source_kind="credentials-file",
            credentials_path=cred_path,
            keychain_service=None,
            source_label="file-backed Claude Code subscription cache",
        )
    if (
        oauth := _resolve_oauth_source(
            requested_mode=requested_mode,
            source=source,
            cred_path=cred_path,
            has_file=False,
        )
    ) is not None:
        return oauth
    if (api := _resolve_api_source(requested_mode=requested_mode, source=source)) is not None:
        return api
    raise OSError(
        "claude-code runs require credentials: set ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, "
        f"{CLAUDE_OAUTH_TOKEN_ENV}, or provide file-backed credentials at {cred_path}."
    )


def resolve_claude_auth(env: Mapping[str, str] | None = None) -> ResolvedClaudeAuth:
    """Resolve the Claude Code auth source according to the configured mode."""
    source = os.environ if env is None else env
    force_oauth = _is_truthy(source.get(CLAUDE_FORCE_OAUTH_ENV))
    requested_mode = normalize_auth_mode(
        source.get(CLAUDE_AUTH_MODE_ENV),
        env_var=CLAUDE_AUTH_MODE_ENV,
        valid_modes=VALID_CLAUDE_AUTH_MODES,
        default="oauth" if force_oauth else "auto",
    )
    cred_path = claude_credentials_path(source)
    has_file = has_file_backed_claude_auth(cred_path)

    if requested_mode in {"oauth", "subscription"}:
        found = _resolve_oauth_source(
            requested_mode=requested_mode,
            source=source,
            cred_path=cred_path,
            has_file=has_file,
        )
        if found is not None:
            return found
        prefix = f"{CLAUDE_FORCE_OAUTH_ENV} is set but " if force_oauth else ""
        raise OSError(
            f"{prefix}{CLAUDE_OAUTH_TOKEN_ENV} is not set and no file-backed Claude Code "
            f"subscription credentials were found at {cred_path}."
        )

    if requested_mode == "api":
        found = _resolve_api_source(requested_mode=requested_mode, source=source)
        if found is not None:
            return found
        raise OSError("Claude Code API auth requires ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN.")

    return _resolve_auto_claude_auth(
        requested_mode=requested_mode,
        source=source,
        cred_path=cred_path,
        has_file=has_file,
    )
