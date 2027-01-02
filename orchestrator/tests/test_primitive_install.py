"""Contract tests for ``install/1``: root-owned, offline, hash-checked, wheels-only trees."""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Concatenate

import pytest

from raidar.contract import wheel_cache
from raidar.contract.wheels import LockedWheel
from raidar.subject.primitive import calls, install
from tests.dependency_support import make_wheel
from tests.primitive_support import LocalEnvironment, relocate

needs_uv = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is required")
pytestmark = pytest.mark.slow
INDEX = "https://pypi.org/simple"


@dataclass(frozen=True)
class Shipped:
    path: str
    data: bytes
    executable: bool = False
    digest: str | None = None

    @property
    def sha256(self) -> str:
        return self.digest or hashlib.sha256(self.data).hexdigest()


def _lock(wheels: dict[str, Path], extra: str = "") -> str:
    lines = ["version = 1", 'requires-python = ">=3.12"', ""]
    for name, wheel in wheels.items():
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        lines += [
            "[[package]]",
            f'name = "{name}"',
            'version = "1.0"',
            f'source = {{ registry = "{INDEX}" }}',
            extra,
            f'wheels = [{{ url = "{wheel.resolve().as_uri()}", hash = "sha256:{digest}", '
            f"size = {wheel.stat().st_size} }}]",
            "",
        ]
    lines += ["[[package]]", 'name = "tool"', 'version = "0.1.0"', 'source = { virtual = "." }']
    return "\n".join(lines) + "\n"


def _files(lock: str | None, *, source: str = "VALUE = 'raw'\n") -> list[Shipped]:
    files = [Shipped("prompt.md", b"prompt"), Shipped("tool/pyproject.toml", b"[project]\n")]
    files.append(Shipped("tool/src/mod.py", source.encode()))
    if lock is not None:
        files.append(Shipped("tool/uv.lock", lock.encode()))
    return files


def _restore_writable_tree(root: Path) -> None:
    if not root.exists():
        return
    for dirpath, _dirnames, _filenames in os.walk(root):
        os.chmod(dirpath, 0o700)


@pytest.fixture
def container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    relocate(monkeypatch, tmp_path / "container")
    monkeypatch.setattr(wheel_cache, "WHEEL_URL_PREFIXES", ("file://",))
    try:
        yield tmp_path
    finally:
        _restore_writable_tree(tmp_path / "container")


async def _install(
    container: Path, files: list[Shipped], **options: object
) -> install.InstalledPackage:
    return await install.install_package(
        LocalEnvironment(),
        container / "logs",
        install.ShippedPackage(
            reference="ns/pkg",
            package_digest="d" * 64,
            files=files,
            owner=None,
            **options,  # type: ignore[arg-type]
        ),
        cache_root=container / "cache",
    )


def _permissive[**P, R](
    exec_: Callable[Concatenate[LocalEnvironment, str, P], Awaitable[R]],
) -> Callable[Concatenate[LocalEnvironment, str, P], Awaitable[R]]:
    """``exec_`` with every command run under ``umask 000`` first."""

    async def permissive_exec(
        self: LocalEnvironment, command: str, /, *args: P.args, **kwargs: P.kwargs
    ) -> R:
        return await exec_(self, f"umask 000; {command}", *args, **kwargs)

    return permissive_exec


@needs_uv
async def test_fresh_installs_match_despite_different_uploaded_wheel_timestamps(
    container: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = make_wheel(container / "wheels", "demo")
    files = _files(_lock({"demo": wheel}))
    original = install._stage
    timestamps = iter((1_000_000_000, 2_000_000_000))

    def stage(
        host: Path,
        tool: Sequence[install.ShippedFile],
        wheels: Sequence[LockedWheel],
        cache_root: Path | None,
    ) -> None:
        original(host, tool, wheels, cache_root)
        timestamp = next(timestamps)
        for path in (host / "wheels").iterdir():
            os.utime(path, ns=(timestamp, timestamp))

    monkeypatch.setattr(install, "_stage", stage)
    first = await _install(container, files)
    _restore_writable_tree(Path(first.root))
    shutil.rmtree(first.root)
    monkeypatch.setattr(LocalEnvironment, "exec", _permissive(LocalEnvironment.exec))
    second = await _install(container, files)

    assert first.digest == second.digest


@needs_uv
async def test_a_tree_changed_after_install_is_not_verified(container: Path) -> None:
    wheel = make_wheel(container / "wheels", "demo")
    package = await _install(container, _files(_lock({"demo": wheel})))

    lib_dir = Path(package.root) / "venv" / "lib"
    os.chmod(lib_dir, 0o700)
    lib_dir.joinpath("planted.txt").write_text("x")
    os.chmod(lib_dir, 0o555)

    check = await package.verify()
    assert not check.ok
    assert check.digest != check.expected


@needs_uv
async def test_installing_over_an_existing_tree_is_refused(container: Path) -> None:
    files = _files(_lock({}))
    await _install(container, files)

    with pytest.raises(install.InstallError, match="already exists"):
        await _install(container, files)


async def _reuse(
    container: Path, files: list[Shipped] | None = None
) -> install.InstalledPackage | None:
    return await install.reuse_installed(
        LocalEnvironment(),
        container / "logs-2",
        install.ShippedPackage(
            reference="ns/pkg", package_digest="d" * 64, files=files or (), owner=None
        ),
    )


@needs_uv
async def test_a_second_checkpoint_measures_the_same_tree_and_records_it(container: Path) -> None:
    wheel = make_wheel(container / "wheels", "demo")
    files = _files(_lock({"demo": wheel}))
    first = await _install(container, files)

    again = await _reuse(container, files)

    assert again is not None
    assert again.digest == first.digest
    assert again.record["tree_digest"] == first.record["tree_digest"]
    assert [w.name for w in again.wheels] == ["demo"]
    assert (container / "logs-2" / "install" / "ns--pkg.json").is_file()
    assert (await again.verify()).ok


@needs_uv
async def test_a_tree_changed_between_checkpoints_is_measured_as_changed_not_repaired(
    container: Path,
) -> None:
    files = _files(_lock({}))
    first = await _install(container, files)
    planted = Path(first.root) / "tool" / "src" / "planted.py"
    os.chmod(planted.parent, 0o700)
    planted.write_text("x")
    os.chmod(planted.parent, 0o555)

    again = await _reuse(container)

    assert again is not None
    assert again.digest != first.digest  # the caller compares with the locked digest
    assert planted.exists()  # nothing was deleted or repaired


@needs_uv
async def test_a_special_file_in_the_installed_tree_is_refused(container: Path) -> None:
    first = await _install(container, _files(_lock({})))
    tool_dir = Path(first.root) / "tool"
    os.chmod(tool_dir, 0o700)
    os.mkfifo(tool_dir / "fifo")
    os.chmod(tool_dir, 0o555)

    with pytest.raises(install.InstallError, match="special file"):
        await _reuse(container)


@needs_uv
async def test_a_command_may_not_overwrite_an_existing_executable(container: Path) -> None:
    (Path(install.LINKS_DIR) / "taken").write_text("#!/bin/sh\n")

    with pytest.raises(install.InstallError, match="already exists"):
        await _install(container, _files(_lock({})), commands={"taken": ["python"]})
    assert not (Path(calls.STAGES_ROOT) / "ns" / "pkg").exists()


@needs_uv
async def test_a_tampered_staged_file_is_refused_by_the_root_install(container: Path) -> None:
    files = _files(_lock({}))
    files[2] = Shipped("tool/src/mod.py", b"VALUE = 1\n", digest="0" * 64)

    with pytest.raises(install.InstallError, match="does not match its digest"):
        await _install(container, files)
    assert not (Path(calls.STAGES_ROOT) / "ns" / "pkg").exists()


@needs_uv
async def test_a_wheel_that_does_not_match_its_locked_hash_is_never_installed(
    container: Path,
) -> None:
    wheel = make_wheel(container / "wheels", "demo")
    lock = _lock({"demo": wheel}).replace(hashlib.sha256(wheel.read_bytes()).hexdigest(), "a" * 64)

    with pytest.raises(ValueError, match="does not match its locked sha256"):
        await _install(container, _files(lock))
    assert not (Path(calls.STAGES_ROOT) / "ns" / "pkg").exists()
