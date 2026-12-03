"""Regressions for real network calls and writes through the session's home boundary."""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest

from raidar.engine.target.config import resolve_target
from raidar.engine.target.transport import TransportPaths, ssh_argv
from tests.process_guard import NetworkGuardError
from tests.user_data_guard_support import (
    XDG_DIRECTORIES,
    UserDataGuard,
    UserDataGuardError,
    prepare_docker_environment,
)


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


def test_home_guard_protects_symlink_entry_inside_original_home(tmp_path: Path) -> None:
    original_home = tmp_path / "home"
    original_home.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("outside", encoding="utf-8")
    alias = original_home / "alias"
    alias.symlink_to(outside)
    replacement = tmp_path / "replacement"
    replacement.touch()
    guard = UserDataGuard(original_home, tmp_path / "scratch", repository=tmp_path / "repo")
    sys.addaudithook(guard.audit)
    try:
        with pytest.raises(UserDataGuardError, match="original HOME"):
            alias.unlink()
        with pytest.raises(UserDataGuardError, match="original HOME"):
            alias.rename(tmp_path / "moved")
        with pytest.raises(UserDataGuardError, match="original HOME"):
            replacement.replace(alias)
        assert alias.is_symlink()
    finally:
        guard.close()


def test_home_guard_resolves_relative_mutations_from_directory_fd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_home = tmp_path / "home"
    original_home.mkdir()
    (original_home / "marker").touch()
    home_fd = os.open(original_home, os.O_RDONLY | os.O_DIRECTORY)
    scratch_fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    guard = UserDataGuard(original_home, tmp_path / "scratch", repository=tmp_path / "repo")
    sys.addaudithook(guard.audit)
    try:
        monkeypatch.chdir(tmp_path)
        with pytest.raises(UserDataGuardError, match="original HOME"):
            os.open("created", os.O_WRONLY | os.O_CREAT, dir_fd=home_fd)
        with pytest.raises(UserDataGuardError, match="original HOME"):
            os.unlink("marker", dir_fd=home_fd)
        with pytest.raises(UserDataGuardError, match="original HOME"):
            os.mkdir("directory", dir_fd=home_fd)

        monkeypatch.chdir(original_home)
        os.close(os.open("created", os.O_WRONLY | os.O_CREAT, dir_fd=scratch_fd))
        os.rename("created", "moved", src_dir_fd=scratch_fd, dst_dir_fd=scratch_fd)
        with pytest.raises(UserDataGuardError, match="original HOME"):
            os.rename("moved", "marker", src_dir_fd=scratch_fd, dst_dir_fd=home_fd)
        os.unlink("moved", dir_fd=scratch_fd)
        os.mkdir("directory", dir_fd=scratch_fd)
        assert (tmp_path / "directory").is_dir()
        assert (original_home / "marker").is_file()
    finally:
        guard.close()
        os.close(home_fd)
        os.close(scratch_fd)


def test_docker_session_keeps_ssh_identity_and_isolates_context_state(tmp_path: Path) -> None:
    original_home = tmp_path / "home"
    real_docker = original_home / ".docker"
    meta = real_docker / "contexts/meta"
    meta.mkdir(parents=True)
    metadata = meta / "context.json"
    metadata.write_text("original", encoding="utf-8")
    source_targets = original_home / "targets.toml"
    source_targets.write_text(
        'default = "remote"\n'
        "[targets.remote]\n"
        'data_check = ["check-data"]\n'
        "[targets.remote.transport]\n"
        'kind = "ssh-socket"\n'
        'host = "builder"\n'
        'identity = "~/.ssh/deploy key"\n'
        'remote_socket = "/var/run/docker.sock"\n',
        encoding="utf-8",
    )
    scratch = tmp_path / "sandbox"
    scratch.mkdir()
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("HOME", str(scratch))
        environment.setenv("DOCKER_CONFIG", str(real_docker))
        environment.setenv("RAIDAR_STATE_DIR", str(original_home / "live-tunnel"))
        environment.delenv("RAIDAR_TARGET", raising=False)
        for name, value in prepare_docker_environment(
            source_targets, real_docker, original_home, scratch
        ).items():
            environment.setenv(name, value)
        target = resolve_target()
        assert target.transport is not None
        assert target.data_check == ("check-data",)
        paths = TransportPaths.of(target)
        assert paths.socket.parent == scratch / "run"
        assert str(original_home / ".ssh/deploy key") in ssh_argv(target.transport, paths.socket)
        docker_config = Path(os.environ["DOCKER_CONFIG"])
        assert docker_config.parent == scratch
        (docker_config / "contexts/meta/context.json").write_text("recovered", encoding="utf-8")
        assert metadata.read_text(encoding="utf-8") == "original"
