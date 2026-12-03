"""Give every pytest tier a disposable home and reject Python writes to the caller's home."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterator
from contextvars import ContextVar
from pathlib import Path

import pytest

from raidar.engine.target.config import load_targets, targets_file
from raidar.engine.target.transport import HostSeams, TransportPaths, transport_down

REPOSITORY = Path(__file__).resolve().parents[2]
XDG_DIRECTORIES = {
    "XDG_CACHE_HOME": "cache",
    "XDG_CONFIG_HOME": "config",
    "XDG_DATA_HOME": "data",
    "XDG_STATE_HOME": "state",
    "XDG_RUNTIME_DIR": "runtime",
    "XDG_CONFIG_DIRS": "config-dirs",
    "XDG_DATA_DIRS": "data-dirs",
}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
ENTRY_MUTATIONS = {
    "os.link": ((1, 3),),
    "os.mkdir": ((0, 2),),
    "os.remove": ((0, 1),),
    "os.rename": ((0, 2), (1, 3)),
    "os.rmdir": ((0, 1),),
    "os.symlink": ((1, 2),),
    "shutil.rmtree": ((0, 1),),
}
METADATA_MUTATIONS = {
    "os.chflags": (0, None),
    "os.chmod": (0, 2),
    "os.chown": (0, 3),
    "os.link": (0, 2),
    "os.removexattr": (0, None),
    "os.setxattr": (0, None),
    "os.utime": (0, 3),
}
OPEN_DIR_FD: ContextVar[int | None] = ContextVar("open_dir_fd", default=None)
DOCKER_INPUTS = pytest.StashKey[tuple[Path, Path, Path]]()
DOCKER_ENV = pytest.StashKey[dict[str, str]]()


def _fd_path(fd: int) -> Path:
    if sys.platform == "darwin":
        raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
        return Path(os.fsdecode(raw.partition(b"\0")[0]))
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


def _open_with_dir_fd(
    path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
    flags: int,
    mode: int = 0o777,
    *,
    dir_fd: int | None = None,
) -> int:
    # CPython's open audit event reports flags but omits the directory descriptor.
    token = OPEN_DIR_FD.set(dir_fd)
    try:
        return _OS_OPEN(path, flags, mode, dir_fd=dir_fd)
    finally:
        OPEN_DIR_FD.reset(token)


_OS_OPEN = os.open


class UserDataGuardError(RuntimeError):
    """A test attempted to write to the caller's home."""


class UserDataGuard:
    """Keep a session's home-write check active through fixture teardown."""

    def __init__(self, original_home: Path, scratch: Path, *, repository: Path) -> None:
        self.original_home = original_home
        self.scratch = scratch
        self.repository = repository
        self.active = True

    def close(self) -> None:
        self.active = False

    def audit(self, event: str, args: tuple[object, ...]) -> None:
        if not self.active:
            return
        if event == "open":
            flags = args[2]
            if isinstance(flags, int) and flags & WRITE_FLAGS:
                follow = not (flags & os.O_NOFOLLOW or flags & os.O_CREAT and flags & os.O_EXCL)
                self.check_path(args[0], OPEN_DIR_FD.get(), follow=follow)
            return
        for path_index, fd_index in ENTRY_MUTATIONS.get(event, ()):
            self.check_path(args[path_index], args[fd_index], follow=False)
        if event in METADATA_MUTATIONS:
            path_index, dir_fd_index = METADATA_MUTATIONS[event]
            dir_fd = args[dir_fd_index] if dir_fd_index is not None else None
            # These events omit follow_symlinks. Protect either possible destination.
            self.check_path(args[path_index], dir_fd, follow=False)
            self.check_path(args[path_index], dir_fd)
        elif event == "os.truncate":
            self.check_path(args[0])

    def check_path(self, value: object, dir_fd: object = None, *, follow: bool = True) -> None:
        if isinstance(value, int):
            try:
                path = _fd_path(value)
            except OSError:
                # A pipe, socket or invalid descriptor has no filesystem destination.
                return
            if not path.is_absolute():
                return
        elif isinstance(value, (str, bytes)):
            path = Path(os.fsdecode(value))
            # CPython uses -1 in audit arguments to mean no directory descriptor.
            if not path.is_absolute() and isinstance(dir_fd, int) and dir_fd != -1:
                path = _fd_path(dir_fd) / path
        else:
            return
        path = path.resolve() if follow else path.parent.resolve() / path.name
        if (
            path.is_relative_to(self.original_home)
            and not path.is_relative_to(self.repository)
            and not path.is_relative_to(self.scratch)
        ):
            raise UserDataGuardError(f"Test attempted to write to the original HOME: {path}")


def _toml_value(value: object) -> str:
    # The targets schema uses tables, string arrays and scalar values.
    if isinstance(value, dict):
        entries = (f"{_toml_value(key)} = {_toml_value(item)}" for key, item in value.items())
        return "{ " + ", ".join(entries) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def prepare_docker_environment(
    source_targets: Path,
    source_docker: Path,
    original_home: Path,
    scratch: Path,
) -> dict[str, str]:
    """Copy Docker's inputs and give any recovered SSH tunnel a private socket."""
    docker = scratch / "docker"
    docker.mkdir(mode=0o700)
    for name in ("contexts", "cli-plugins"):
        source = source_docker / name
        if source.is_dir():
            shutil.copytree(source, docker / name)
    if (source_docker / "config.json").is_file():
        shutil.copy2(source_docker / "config.json", docker / "config.json")
    targets = scratch / "targets.toml"
    if source_targets.is_file():
        settings = tomllib.loads(source_targets.read_text(encoding="utf-8"))
        for target in settings.get("targets", {}).values():
            transport = target.get("transport", {})
            identity = transport.get("identity")
            if isinstance(identity, str) and (identity == "~" or identity.startswith("~/")):
                transport["identity"] = str(original_home / identity[2:])
        entries = (
            f"{_toml_value(key)} = {_toml_value(value)}\n" for key, value in settings.items()
        )
        targets.write_text("".join(entries), encoding="utf-8")
    return {
        "DOCKER_CONFIG": str(docker),
        "RAIDAR_STATE_DIR": str(scratch / "run"),
        "RAIDAR_TARGETS_FILE": str(targets),
    }


def pytest_collection_finish(session: pytest.Session) -> None:
    if session.config.getoption("collectonly") or not any(
        item.get_closest_marker("docker") for item in session.items
    ):
        return
    source_targets, source_docker, original_home = session.config.stash[DOCKER_INPUTS]
    # Unix socket paths must be short even when the checkout's TMPDIR is deeply nested.
    workspace = tempfile.TemporaryDirectory(prefix="raidar-test-docker-", dir="/tmp")
    scratch = Path(workspace.name).resolve()
    session.config.add_cleanup(workspace.cleanup)
    docker_env = prepare_docker_environment(source_targets, source_docker, original_home, scratch)
    session.config.stash[DOCKER_ENV] = docker_env
    targets = load_targets(Path(docker_env["RAIDAR_TARGETS_FILE"]))
    host = HostSeams(base=scratch / "run")

    def stop_tunnels() -> None:
        for target in targets.targets.values():
            paths = TransportPaths.of(target, host.base)
            if target.transport is not None and paths.pidfile.is_file():
                transport_down(target, host=host)

    session.config.add_cleanup(stop_tunnels)
    if os.environ.get("RAIDAR_REQUIRE_DOCKER") == "1":
        # The pack command checks reachability and can reconnect. Run it with the test config.
        raidar = Path(sys.executable).with_name("raidar")
        result = subprocess.run(
            [str(raidar), "pack", "build", "python"],
            env={**os.environ, **docker_env},
            check=False,
            timeout=1800,
        )
        if result.returncode:
            raise pytest.UsageError(f"Docker test pack preparation exited with {result.returncode}")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Iterator[None]:
    with pytest.MonkeyPatch.context() as environment:
        if item.get_closest_marker("docker"):
            for name, value in item.config.stash[DOCKER_ENV].items():
                environment.setenv(name, value)
        yield


def pytest_configure(config: pytest.Config) -> None:
    original_home = Path.home().resolve()
    workspace = tempfile.TemporaryDirectory(prefix="raidar-test-home-")
    scratch = Path(workspace.name).resolve()
    environment = pytest.MonkeyPatch()
    guard = UserDataGuard(original_home, scratch, repository=REPOSITORY)

    def restore() -> None:
        guard.close()
        environment.undo()
        workspace.cleanup()

    config.add_cleanup(restore)
    source_docker = Path(os.environ.get("DOCKER_CONFIG") or original_home / ".docker")
    config.stash[DOCKER_INPUTS] = (
        targets_file().resolve(),
        source_docker.expanduser().resolve(),
        original_home,
    )
    environment.setattr(os, "open", _open_with_dir_fd)
    environment.setenv("HOME", str(scratch))
    environment.setenv("DOCKER_CONFIG", str(scratch / ".docker"))
    for variable, name in XDG_DIRECTORIES.items():
        directory = scratch / name
        directory.mkdir(mode=0o700)
        environment.setenv(variable, str(directory))
    sys.addaudithook(guard.audit)
