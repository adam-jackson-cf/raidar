"""Regressions for real network calls and writes through the session's home boundary."""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest

from tests.process_guard import NetworkGuardError
from tests.user_data_guard_support import XDG_DIRECTORIES, UserDataGuard, UserDataGuardError


def test_fast_tier_refuses_real_dns_and_network_sockets() -> None:
    with pytest.raises(NetworkGuardError, match="socket.getaddrinfo"):
        socket.getaddrinfo("localhost", 80)
    with pytest.raises(NetworkGuardError, match="socket.__new__"):
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)


def test_fast_tier_keeps_local_socketpairs_available() -> None:
    left, right = socket.socketpair()
    with left, right:
        left.sendall(b"local")
        assert right.recv(5) == b"local"


def test_session_redirects_home_and_xdg_to_writable_scratch() -> None:
    home = Path.home()
    for variable in XDG_DIRECTORIES:
        directory = Path(os.environ[variable])
        assert directory.parent == home
        assert directory.is_dir()
    marker = home / "guard-canary"
    marker.touch()
    marker.unlink()


def test_home_guard_refuses_write_through_symlink(tmp_path: Path) -> None:
    original_home = tmp_path / "home"
    original_home.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    file = original_home / "configuration"
    file.write_text("original", encoding="utf-8")
    alias = scratch / "alias"
    alias.symlink_to(file)
    guard = UserDataGuard(original_home, scratch, repository=tmp_path / "repository")
    sys.addaudithook(guard.audit)
    try:
        assert alias.read_text(encoding="utf-8") == "original"
        with pytest.raises(UserDataGuardError, match="original HOME"):
            alias.write_text("new", encoding="utf-8")
        with pytest.raises(UserDataGuardError, match="original HOME"):
            file.unlink()
        assert file.read_text(encoding="utf-8") == "original"
    finally:
        guard.close()
