#!/usr/bin/env python3
"""Check maintained installer, lock, formatter and dependency-audit parity.

``audit`` mode audits the whole repository on every run. It discovers dependency
manifests and lock files from the git inventory, excluding only fixture programs, and
fails closed:

- ``uv.lock``, ``requirements*.txt``, ``package-lock.json``, and
  ``npm-shrinkwrap.json`` are audited by the pinned ``py-osv-scanner`` against OSV.
- Any other recognised lock format is an ``unknown-lock-format`` failure.
- A manifest that declares dependencies with no lock of its ecosystem beside it, and
  that no lock pins as a uv path source or npm workspace, is a
  ``manifest-without-lock`` failure.
- Every advisory blocks, fixable or not. Only a valid owner-approved entry in
  ``scripts/checks/dependency-audit-exceptions.json`` suppresses one advisory, and only
  while no fixed release exists.

Every audit line starts with the rule ID and takes one of two forms, fields in exactly
this order and separated by single spaces (``ADVISORY_LINE`` and ``FAILURE_LINE``)::

    SECURITY.dependency-audit lock=<lock-path> ecosystem=<osv-ecosystem> package=<name>
        version=<exact-locked-version> advisory=<advisory-id> aliases=<id>,<id>
        fix=<version>,<version>
    SECURITY.dependency-audit failure=<kind> path=<repo-path> reason=<text-to-end-of-line>

(the advisory form is wrapped here; it prints as one line).

- Values hold no whitespace, except ``reason``, which runs to the end of the line.
- ``aliases`` (other advisory IDs such as CVE or GHSA) and ``fix`` are comma-separated
  with no spaces and empty (``aliases=``, ``fix=``) when there are none.
- ``ecosystem`` is the OSV ecosystem name (``PyPI``, ``npm``).
- ``failure`` is ``unknown-lock-format``, ``manifest-without-lock``, ``exception`` (any
  exceptions-file rule violation) or ``auditor`` (an auditor that failed, timed out or
  gave malformed output, or a broken auditor pin).

``py-osv-scanner`` supplies the OSV vulnerability records, alias groups, and fixed
versions directly for both PyPI and npm lockfiles. A malicious package carries an
advisory ID or alias starting with ``MAL-``: when an OSV record marks an advisory
malicious (CWE-506 or a "Malicious ..." summary) and no ``MAL-`` record exists for it,
the checker adds the alias ``MAL-<advisory-id>``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

from git_inventory import is_fixture_program, repo_paths
from osv_report import (
    ADVISORY_LINE as ADVISORY_LINE,
    AUDITOR_PACKAGE as AUDITOR_PACKAGE,
    AUDITORS,
    EXCEPTIONS,
    FAILURE_LINE as FAILURE_LINE,
    MANIFESTS,
    AuditError,
    AuditRunner,
    LockReport,
    advisory_finding,
    audit_lock,
    coverage_findings,
    exception_findings,
    failure,
    lock_ecosystem,
    malicious_aliases as malicious_aliases,
)
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]
LOCK = "orchestrator/uv.lock"
PRETTIER = "3.6.2"


def audit_pin_findings(project_toml: str, lock_toml: str) -> list[str]:
    dev = tomllib.loads(project_toml)["project"].get("optional-dependencies", {}).get("dev", [])
    pins = [
        Requirement(i) for i in dev if canonicalize_name(Requirement(i).name) == AUDITOR_PACKAGE
    ]
    if len(pins) != 1 or not re.fullmatch(r"==[^*,]+", str(pins[0].specifier)):
        msg = f"{AUDITOR_PACKAGE} lacks an exact dev pin: add {AUDITOR_PACKAGE}==VERSION to dev"
        return [failure("auditor", "orchestrator/pyproject.toml", msg)]
    versions = [
        p["version"]
        for p in tomllib.loads(lock_toml).get("package", [])
        if canonicalize_name(p["name"]) == AUDITOR_PACKAGE
    ]
    if not versions or any(v not in pins[0].specifier for v in versions):
        msg = f"locked {AUDITOR_PACKAGE} differs from the dev pin: regenerate uv.lock to match it"
        return [failure("auditor", LOCK, msg)]
    return []


def _run_lock_auditors(
    root: Path, locks: Sequence[str], run: AuditRunner
) -> tuple[dict[str, LockReport], list[str]]:
    reports: dict[str, LockReport] = {}
    findings: list[str] = []
    for lock in locks:
        name = PurePosixPath(lock).name
        if name not in AUDITORS and not name.startswith("requirements"):
            findings.append(failure("unknown-lock-format", lock, f"no auditor for {name}: add one"))
            continue
        try:
            reports[lock] = audit_lock(root, lock, run)
        except AuditError as problem:
            findings.append(failure("auditor", lock, str(problem)))
    return reports, findings


def _read_exceptions_text(root: Path) -> str:
    try:
        return (root / EXCEPTIONS).read_text()
    except OSError:
        return ""


def audit_findings(root: Path, paths: Sequence[str], *, run: AuditRunner, today: date) -> list[str]:
    """Audit every discovered lock; see the module docstring for the finding format."""
    maintained = [path for path in paths if not is_fixture_program(path)]
    locks = sorted(path for path in maintained if lock_ecosystem(path))
    manifests = sorted(path for path in maintained if PurePosixPath(path).name in MANIFESTS)
    findings = coverage_findings(root, locks, manifests)
    reports, auditor_findings = _run_lock_auditors(root, locks, run)
    findings.extend(auditor_findings)
    advisories = [item for report in reports.values() for item in report.advisories]
    remaining, invalid = exception_findings(advisories, reports, _read_exceptions_text(root), today)
    return [*sorted(findings), *map(advisory_finding, remaining), *invalid]


def finding(path: str, rule: str, reason: str, fix: str) -> str:
    clean_reason = " ".join(reason.split()).replace(";", ",")
    return f"{path}: {rule}: {clean_reason}; {fix}"


def option_values(tokens: list[str], option: str) -> set[str]:
    values = {token.split("=", 1)[1] for token in tokens if token.startswith(option + "=")}
    values.update(tokens[index + 1] for index, token in enumerate(tokens[:-1]) if token == option)
    return values


def sync_signature(command: str) -> tuple[str, frozenset[str], frozenset[str], bool]:
    tokens = shlex.split(command)
    extras = option_values(tokens, "--extra")
    if "--all-extras" in tokens:
        extras.add("*")
    project = next(iter(option_values(tokens, "--project")), ".")
    return (
        project,
        frozenset(extras),
        frozenset(option_values(tokens, "--no-extra")),
        bool({"--locked", "--frozen"}.intersection(tokens)),
    )


def dependency_inventory_findings(
    project_toml: str, install_commands: Mapping[str, str]
) -> list[str]:
    declared = set(tomllib.loads(project_toml)["project"].get("optional-dependencies", {}))
    findings = []
    for path, command in install_commands.items():
        _, extras, excluded, _ = sync_signature(command)
        selected = declared if "*" in extras else set(extras)
        unknown = set(extras) - declared - {"*"}
        if selected - excluded != declared or unknown or excluded - declared:
            findings.append(
                finding(
                    path,
                    "PARITY.dependency-inventory",
                    "installer extras differ from declared groups",
                    "select all declared extras with --all-extras and remove unknown exclusions",
                )
            )
    return findings


def guidance_commands(text: str) -> list[str]:
    commands: list[str] = []
    for match in re.finditer(r"```(?:sh|bash|shell)\s*\n(.*?)```", text, re.DOTALL):
        commands.extend(match.group(1).replace("\\\n", " ").splitlines())
    return commands


def _resolve_guidance_command(command: str, make_targets: Mapping[str, str]) -> str | None:
    tokens = shlex.split(command, comments=True)
    if "make" in tokens:
        target = tokens[tokens.index("make") + 1 :]
        if not target:
            return None
        if target[0] in make_targets:
            return make_targets[target[0]]
        return "" if ("setup" in target[0] or "install" in target[0]) else None
    return command if re.search(r"\buv\s+sync\b", command) else None


def install_guidance_findings(
    guidance: Mapping[str, str],
    install_commands: Mapping[str, str],
    make_targets: Mapping[str, str],
) -> list[str]:
    expected = {sync_signature(command) for command in install_commands.values()}
    findings = []
    for path, text in guidance.items():
        for raw_command in guidance_commands(text):
            resolved = _resolve_guidance_command(raw_command, make_targets)
            if resolved is None:
                continue
            if not resolved or sync_signature(resolved) not in expected:
                findings.append(
                    finding(
                        path,
                        "PARITY.install-guidance",
                        "documented installer differs from maintained locked installer",
                        "use make env-setup or the same project, extras "
                        "and --locked/--frozen selection",
                    )
                )
    return findings


def project_requirements(project_toml: str) -> list[Requirement]:
    project = tomllib.loads(project_toml)["project"]
    dependencies = list(project.get("dependencies", []))
    for group in project.get("optional-dependencies", {}).values():
        dependencies.extend(group)
    return [Requirement(dependency) for dependency in dependencies]


def lock_version_findings(projects: Mapping[str, str], lock_toml: str) -> list[str]:
    packages: dict[str, set[str]] = {}
    for package in tomllib.loads(lock_toml).get("package", []):
        packages.setdefault(canonicalize_name(package["name"]), set()).add(package["version"])
    findings = []
    seen: set[str] = set()
    for path, text in projects.items():
        project = tomllib.loads(text)["project"]
        requirements = project_requirements(text)
        requirements.append(Requirement(f"{project['name']}=={project['version']}"))
        for requirement in requirements:
            if str(requirement) in seen:
                continue
            seen.add(str(requirement))
            versions = packages.get(canonicalize_name(requirement.name), set())
            if not versions or set(requirement.specifier.filter(versions)) != versions:
                findings.append(
                    finding(
                        LOCK,
                        "PARITY.lock-version",
                        f"{path} requirement {requirement} differs from locked packages",
                        "synchronize project metadata and regenerate uv.lock",
                    )
                )
    return findings


def _prettier_manifest_valid(path: str, raw: str) -> bool:
    try:
        metadata = json.loads(raw)
        if path == "package.json":
            return bool(metadata.get("devDependencies", {}).get("prettier") == PRETTIER)
        packages = metadata.get("packages", {})
        locked = packages.get("node_modules/prettier", {})
        return (
            packages.get("", {}).get("devDependencies", {}).get("prettier") == PRETTIER
            and locked.get("version") == PRETTIER
            and bool(locked.get("integrity"))
            and bool(locked.get("resolved"))
        )
    except (ValueError, AttributeError):
        return False


def prettier_version_findings(sources: Mapping[str, str]) -> list[str]:
    findings = [
        finding(
            path,
            "PRETTIER.version",
            "Prettier is not exactly locked at 3.6.2",
            "pin prettier 3.6.2 and commit its npm lock record",
        )
        for path in ("package.json", "package-lock.json")
        if not _prettier_manifest_valid(path, sources.get(path, "{}"))
    ]
    findings.extend(
        finding(
            path,
            "PRETTIER.version",
            "npx formatter invocation can fetch outside the locked toolchain",
            "use node_modules/.bin/prettier from npm ci",
        )
        for path, text in sources.items()
        if re.search(r"\bnpx\b[^\n]*\bprettier(?:@[^\s]+)?", text)
    )
    return findings


def prettier_paths(tracked_paths: Sequence[str]) -> list[str]:
    excluded = {"node_modules", ".venv", "venv", "dist", "build", "vendor", "__pycache__"}
    return sorted(
        path
        for path in tracked_paths
        if Path(path).suffix in {".md", ".yaml", ".yml"}
        and Path(path).parts[0] not in {"docs", "var"}
        and not excluded.intersection(Path(path).parts)
        and not is_fixture_program(path)
        and path != "lab/ledger/README.md"
    )


def run_process(
    command: list[str], *, stdin: str | None = None, timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        input=stdin,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def maintained_installers(sources: Mapping[str, str]) -> dict[str, str]:
    installers = {}
    for path, text in sources.items():
        for index, line in enumerate(text.replace("\\\n", " ").splitlines(), 1):
            if re.search(r"\buv\s+sync\b", line) and not line.lstrip().startswith("#"):
                installers[f"{path}:{index}"] = line.strip()
    return installers


def static_findings(paths: list[str]) -> list[str]:
    project_text = (ROOT / "orchestrator/pyproject.toml").read_text()
    lock_text = (ROOT / LOCK).read_text()
    source_paths = sorted(
        {
            path
            for path in paths
            if not path.startswith(("docs/", "var/"))
            and (
                path.startswith(".github/workflows/") or path.endswith(".sh") or path == "Makefile"
            )
        }
        | {"package.json", "package-lock.json"}
    )
    sources = {path: (ROOT / path).read_text() for path in source_paths}
    makefile = sources["Makefile"]
    setup = re.search(r"^env-setup:\n\t([^\n]+)", makefile, re.MULTILINE)
    if setup is None:
        raise ValueError("Makefile has no env-setup installer")
    sync_args = shlex.split(setup.group(1).replace("--sync-arg ", ""))
    setup_command = "uv sync --project orchestrator --frozen " + " ".join(
        sync_args[sync_args.index("setup") + 1 :]
    )
    installers = maintained_installers(sources)
    installers["Makefile"] = setup_command
    readme = {"README.md": (ROOT / "README.md").read_text()}
    contract = {"contract/pyproject.toml": (ROOT / "contract/pyproject.toml").read_text()}
    return [
        *dependency_inventory_findings(project_text, installers),
        *install_guidance_findings(readme, installers, {"env-setup": setup_command}),
        *lock_version_findings({"orchestrator/pyproject.toml": project_text}, lock_text),
        *lock_version_findings(contract, (ROOT / "contract/uv.lock").read_text()),
        *prettier_version_findings(sources),
        *audit_pin_findings(project_text, lock_text),
    ]


def frozen_exclusions(
    released: Mapping[str, str],
    current: Mapping[str, str],
    payload_paths: Sequence[str],
) -> list[str]:
    """Freeze the grading payload and every package whose bytes match its latest release."""
    return sorted(
        set(payload_paths)
        | {folder for folder, digest in released.items() if current.get(folder) == digest}
    )


def _release_folder_and_digest(kind: Any, name: str, register: Any) -> tuple[Path, str]:
    from raidar.contract.paths import agents_root, workflows_root
    from raidar.contract.releases import ReleaseKind
    from raidar.subject.agent.definition import load_agent
    from raidar.subject.package.registry import load_stage_package
    from raidar.subject.releases import tree_workflow_digest

    if kind is ReleaseKind.AGENT:
        return agents_root(ROOT) / f"{name}.yaml", load_agent(agents_root(ROOT), name).digest
    if kind is ReleaseKind.WORKFLOW:
        return workflows_root(ROOT) / name, tree_workflow_digest(name, ROOT, register)
    folder = ROOT / "lab/stages" / name
    return folder, load_stage_package(folder).digest


def _release_digest_maps() -> tuple[dict[str, str], dict[str, str]]:
    from raidar.contract.paths import releases_file
    from raidar.contract.releases import ReleaseKind, load_register

    register = load_register(releases_file(ROOT))
    released: dict[str, str] = {}
    current: dict[str, str] = {}
    for kind in ReleaseKind:
        for name in register.names(kind):
            latest = register.latest(kind, name)
            if latest is None:
                raise ValueError(f"no latest release for {kind}/{name}")
            folder, digest = _release_folder_and_digest(kind, name, register)
            relative = folder.relative_to(ROOT).as_posix()
            released[relative] = register.of(kind)[latest]
            current[relative] = digest
    return released, current


def formatter_scope(paths: Sequence[str]) -> list[str]:
    """Exclude I2's byte-frozen packages and grading payload."""
    from raidar.grading.payload import runtime_files

    released, current = _release_digest_maps()
    payload = [path.relative_to(ROOT).as_posix() for path in runtime_files().values()]
    frozen = frozen_exclusions(released, current, payload)
    return [
        path
        for path in prettier_paths(paths)
        if not (ROOT / path).is_symlink()
        and not any(path == prefix or path.startswith(prefix + "/") for prefix in frozen)
    ]


def formatter_findings(paths: Sequence[str]) -> list[str]:
    selected = formatter_scope(paths)
    result = run_process(
        [str(ROOT / "node_modules/.bin/prettier"), "--list-different", *selected],
        timeout=120,
    )
    if result.returncode not in (0, 1):
        raise ValueError("Prettier scan failed: " + result.stderr.strip())
    different = result.stdout.splitlines()
    if any(path not in selected for path in different):
        raise ValueError("Prettier reported a path outside its maintained scope")
    return [
        finding(
            path,
            "PRETTIER.format",
            "unformatted bytes sha256=" + hashlib.sha256((ROOT / path).read_bytes()).hexdigest(),
            "format with the locked Prettier unless an intentional identity change is required",
        )
        for path in different
    ]


def pin_violations(
    root_pin: bytes | None, project_pin: bytes | None, interpreter: str
) -> list[str]:
    found = []
    if root_pin is None:
        found.append("missing .python-version")
    if project_pin is None:
        found.append("missing orchestrator/.python-version")
    if root_pin is not None and project_pin is not None and root_pin != project_pin:
        found.append(".python-version and orchestrator/.python-version are not byte-equal")
    pin = root_pin if root_pin is not None else project_pin
    if pin is not None and interpreter != pin.decode().strip():
        found.append(f"running Python {interpreter} differs from pin {pin.decode().strip()}")
    return found


def _resolvers(record: object) -> Iterator[object]:
    if isinstance(record, dict):
        for key, value in record.items():
            if key == "resolver":
                yield value
            yield from _resolvers(value)
    elif isinstance(record, list):
        for value in record:
            yield from _resolvers(value)


def _declared_uv_version(dependencies: list[str]) -> str | None:
    declarations = [
        dependency
        for dependency in dependencies
        if re.match(r"uv(?=[\s\[<>=!~;@]|$)", dependency, re.IGNORECASE)
    ]
    if len(declarations) != 1:
        return None
    exact = re.fullmatch(r"uv==(\d+\.\d+\.\d+)", declarations[0])
    return exact.group(1) if exact is not None else None


def _registry_resolver_violations(repo_root: Path, pin: str) -> list[str]:
    found: list[str] = []
    for relative in repo_paths(repo_root):
        if relative.startswith("lab/problems/registry/") and relative.endswith(".json"):
            record = json.loads((repo_root / relative).read_text(encoding="utf-8"))
            found.extend(
                f"{relative}: resolver {resolver!r} differs from declared uv@{pin}"
                for resolver in _resolvers(record)
                if resolver != f"uv@{pin}"
            )
    return found


def _uv_pin_violations(repo_root: Path) -> list[str]:
    project = tomllib.loads((repo_root / "orchestrator/pyproject.toml").read_text(encoding="utf-8"))
    pin = _declared_uv_version(project.get("project", {}).get("dependencies", []))
    if pin is None:
        return [
            "orchestrator/pyproject.toml [project].dependencies must declare exactly one "
            "exact uv==X.Y.Z pin"
        ]
    lock = tomllib.loads((repo_root / "orchestrator/uv.lock").read_text(encoding="utf-8"))
    locked = [
        package.get("version") for package in lock.get("package", []) if package.get("name") == "uv"
    ]
    found = []
    if locked != [pin]:
        found.append(f"orchestrator/uv.lock: uv versions {locked!r} differ from declared uv {pin}")
    found.extend(_registry_resolver_violations(repo_root, pin))
    return found


def _run_pins_mode(repo_root: Path) -> int:
    pins: list[bytes | None] = []
    for relative in (".python-version", "orchestrator/.python-version"):
        try:
            pins.append((repo_root / relative).read_bytes())
        except FileNotFoundError:
            pins.append(None)
    found = pin_violations(pins[0], pins[1], platform.python_version())
    found.extend(_uv_pin_violations(repo_root))
    if not found:
        print("toolchain-pin-check: ok")
        return 0
    print("toolchain-pin-check: toolchain pin rule violated:", file=sys.stderr)
    for line in found:
        print(f"  {line}", file=sys.stderr)
    pin = next((value.decode().strip() for value in pins if value is not None), "<pin>")
    print(
        "Restore byte-equal pin files, then run:\n"
        f"  uv python install {pin}\n"
        "  uv sync --project orchestrator --all-extras --frozen",
        file=sys.stderr,
    )
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("pins", "static", "prettier", "audit"))
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    if args.mode == "pins":
        return _run_pins_mode(args.repo_root)
    try:
        paths = repo_paths(ROOT)
        if args.mode == "static":
            findings = static_findings(paths)
        elif args.mode == "audit":
            findings = audit_findings(ROOT, paths, run=run_process, today=date.today())
        else:
            findings = formatter_findings(paths)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if args.mode == "audit":
            print(failure("auditor", "scripts/checks/check-toolchain-parity.py", str(error)))
            return 1
        rule = "PARITY.lock-version" if args.mode == "static" else "PRETTIER.version"
        print(
            finding(
                "scripts/checks/check-toolchain-parity.py",
                rule,
                str(error).replace("\n", " "),
                "repair the locked toolchain or input files",
            )
        )
        return 1
    print("\n".join(findings)) if findings else None
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
