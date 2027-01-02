"""HTTPS-only stdlib HTTP transport helpers (blocks ``file://`` and non-HTTPS schemes)."""

from __future__ import annotations

import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any


def require_https_url(url: str, *, label: str) -> str:
    """Validate that ``url`` is an ``https://`` URL with a host, refusing other schemes."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"{label} {url!r} must use https://")
    return url


def https_opener() -> urllib.request.OpenerDirector:
    """Build an ``OpenerDirector`` supporting only HTTPS (no ``FileHandler`` or ``FTPHandler``)."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPRedirectHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


def open_https(
    url: str,
    *,
    label: str,
    timeout: float,
    headers: Mapping[str, str] | None = None,
    data: bytes | None = None,
) -> Any:
    """Validate an ``https://`` URL and open it with an HTTPS-only ``OpenerDirector``."""
    target = require_https_url(url, label=label)
    if headers is None and data is None:
        return https_opener().open(target, timeout=timeout)
    request = urllib.request.Request(
        target,
        data=data,
        headers=dict(headers or {}),
        method="POST" if data is not None else "GET",
    )
    return https_opener().open(request, timeout=timeout)
