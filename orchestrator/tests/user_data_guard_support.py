"""Give every pytest tier a disposable home and reject Python writes to the caller's home."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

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
MUTATED_PATHS = {
    "os.chflags": (0,),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.link": (0, 1),
    "os.mkdir": (0,),
    "os.remove": (0,),
    "os.rename": (0, 1),
    "os.rmdir": (0,),
    "os.setxattr": (0,),
    "os.removexattr": (0,),
    "os.symlink": (1,),
    "os.truncate": (0,),
    "os.utime": (0,),
    "shutil.rmtree": (0,),
}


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
                self.check_path(args[0])
            return
        for index in MUTATED_PATHS.get(event, ()):
            self.check_path(args[index])

    def check_path(self, value: object) -> None:
        if not isinstance(value, (str, bytes)):
            return
        path = Path(os.fsdecode(value)).resolve()
        if (
            path.is_relative_to(self.original_home)
            and not path.is_relative_to(self.repository)
            and not path.is_relative_to(self.scratch)
        ):
            raise UserDataGuardError(f"Test attempted to write to the original HOME: {path}")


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
    environment.setenv("HOME", str(scratch))
    for variable, name in XDG_DIRECTORIES.items():
        directory = scratch / name
        directory.mkdir(mode=0o700)
        environment.setenv(variable, str(directory))
    sys.addaudithook(guard.audit)
