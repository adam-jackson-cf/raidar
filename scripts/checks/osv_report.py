"""OSV JSON report parsing, lockfile auditing, and advisory normalisation for dependency audits."""

from __future__ import annotations

import json
import posixpath
import re
import shlex
import subprocess
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

TOKEN = re.compile(r"[^\s;,]+")
MALICIOUS_CWE = "CWE-506"
AUDIT = "SECURITY.dependency-audit"
AUDITOR_PACKAGE = "py-osv-scanner"
EXCEPTIONS = "scripts/checks/dependency-audit-exceptions.json"
EXCEPTION_FIELDS = frozenset(
    {"advisory", "package", "version", "lock", "reason", "exposure", "expires"}
)
ADVISORY_LINE = re.compile(
    r"SECURITY\.dependency-audit lock=(?P<lock>\S+) ecosystem=(?P<ecosystem>\S+)"
    r" package=(?P<package>\S+) version=(?P<version>\S+) advisory=(?P<advisory>\S+)"
    r" aliases=(?P<aliases>\S*) fix=(?P<fix>\S*)"
)
FAILURE_KINDS = ("unknown-lock-format", "manifest-without-lock", "exception", "auditor")
FAILURE_LINE = re.compile(
    r"SECURITY\.dependency-audit failure=(?P<kind>" + "|".join(FAILURE_KINDS) + r")"
    r" path=(?P<path>\S+) reason=(?P<reason>\S[^\r\n]*)"
)
LOCAL_SOURCES = frozenset({"editable", "directory", "virtual"})
LOCK_ECOSYSTEMS = {
    "uv.lock": "PyPI",
    "poetry.lock": "PyPI",
    "Pipfile.lock": "PyPI",
    "package-lock.json": "npm",
    "npm-shrinkwrap.json": "npm",
    "pnpm-lock.yaml": "npm",
    "yarn.lock": "npm",
    "bun.lock": "npm",
    "bun.lockb": "npm",
    "Cargo.lock": "crates.io",
    "go.sum": "Go",
    "Gemfile.lock": "RubyGems",
    "composer.lock": "Packagist",
}
MANIFESTS = {
    "pyproject.toml": "PyPI",
    "package.json": "npm",
    "Cargo.toml": "crates.io",
    "go.mod": "Go",
    "Gemfile": "RubyGems",
    "composer.json": "Packagist",
}
NPM_LOCKS = frozenset({"package-lock.json", "npm-shrinkwrap.json"})
NPM_DEPENDENCY_KEYS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)


class AuditRunner(Protocol):
    def __call__(
        self, command: list[str], *, stdin: str | None = None, timeout: float
    ) -> subprocess.CompletedProcess[str]: ...


class AuditError(Exception):
    """An auditor could not produce a complete, well-formed report for one lock."""


@dataclass(frozen=True)
class Advisory:
    lock: str
    ecosystem: str
    package: str
    version: str
    advisory: str
    aliases: tuple[str, ...]
    fixes: tuple[str, ...]


@dataclass(frozen=True)
class LockReport:
    inventory: dict[str, set[str]]
    advisories: list[Advisory]


def failure(kind: str, path: str, reason: str) -> str:
    """One non-advisory audit line; ``reason`` is collapsed onto the line."""
    return f"{AUDIT} failure={kind} path={path} reason={' '.join(reason.split())}"


def package_key(ecosystem: str, name: str) -> str:
    return canonicalize_name(name) if ecosystem == "PyPI" else name


def checked(item: Advisory) -> Advisory:
    """Refuse auditor values that would break the advisory line; drop the ID from aliases."""
    values = [item.package, item.version, item.advisory, *item.aliases, *item.fixes]
    if not all(isinstance(value, str) and TOKEN.fullmatch(value) for value in values):
        raise AuditError("auditor returned a malformed advisory field")
    return replace(item, aliases=tuple(sorted(set(item.aliases) - {item.advisory})))


def _valid_strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and bool(item) for item in value)


def _valid_osv_vuln(vuln: object) -> bool:
    return (
        isinstance(vuln, dict)
        and isinstance(vuln.get("id"), str)
        and bool(vuln["id"])
        and _valid_strings(vuln.get("aliases", []))
        and isinstance(vuln.get("affected", []), list)
    )


def _valid_osv_group(group: object) -> bool:
    return (
        isinstance(group, dict)
        and _valid_strings(group.get("ids"))
        and bool(group["ids"])
        and _valid_strings(group.get("aliases", []))
    )


def _valid_osv_package(pkg: object, ecosystem: str) -> bool:
    if not isinstance(pkg, dict) or pkg.get("ecosystem") != ecosystem:
        return False
    return all(isinstance(pkg.get(key), str) and bool(pkg[key]) for key in ("name", "version"))


def _groups_match_vulns(vulns: list[dict[str, Any]], groups: list[dict[str, Any]]) -> bool:
    if vulns and not groups:
        return False
    vuln_ids = {vuln["id"] for vuln in vulns}
    return all(vid in vuln_ids for group in groups for vid in group["ids"])


def _package_entry_problem(entry: object, ecosystem: str) -> str:
    if not isinstance(entry, dict) or not _valid_osv_package(entry.get("package"), ecosystem):
        return "auditor skipped or could not resolve a dependency"
    vulns = entry.get("vulnerabilities", [])
    if not isinstance(vulns, list) or not all(_valid_osv_vuln(vuln) for vuln in vulns):
        return "auditor returned a malformed vulnerability"
    groups = entry.get("groups", [])
    if not isinstance(groups, list) or not all(_valid_osv_group(group) for group in groups):
        return "auditor returned a malformed advisory group"
    if not _groups_match_vulns(vulns, groups):
        return "auditor returned an inconsistent advisory group"
    return ""


def osv_report_packages(text: str, ecosystem: str) -> list[dict[str, Any]]:
    try:
        report = json.loads(text)
    except ValueError:
        raise AuditError("auditor returned invalid JSON") from None
    results = report.get("results") if isinstance(report, dict) else None
    if not isinstance(results, list):
        raise AuditError("auditor returned no usable dependency inventory")
    packages: list[dict[str, Any]] = []
    for result in results:
        if not isinstance(result, dict) or not isinstance(result.get("packages"), list):
            raise AuditError("auditor returned a malformed scan result")
        for entry in result["packages"]:
            if problem := _package_entry_problem(entry, ecosystem):
                raise AuditError(problem)
            packages.append(entry)
    if not packages:
        raise AuditError("auditor returned no usable dependency inventory")
    return packages


def malicious_aliases(ident: str, aliases: Sequence[str], marked: bool) -> tuple[str, ...]:
    """Add ``MAL-<id>`` when an auditor marks an advisory malicious without a MAL- record."""
    if marked and not any(item.startswith("MAL-") for item in (ident, *aliases)):
        return (*aliases, f"MAL-{ident}")
    return tuple(aliases)


def _vuln_marks_malicious(vuln: Mapping[str, Any]) -> bool:
    db = vuln.get("database_specific")
    cwes = (
        [c for k in ("cwe_ids", "cwe") if isinstance(db.get(k), list) for c in db[k]]
        if isinstance(db, dict)
        else []
    )
    return MALICIOUS_CWE in cwes or str(
        vuln.get("summary") or vuln.get("title") or ""
    ).lower().startswith("malicious")


def _affected_matches_package(affected: Mapping[str, Any], ecosystem: str, name: str) -> bool:
    pkg = affected.get("package")
    if not isinstance(pkg, dict):
        return True
    aff_eco, aff_name = pkg.get("ecosystem"), pkg.get("name")
    if (
        isinstance(aff_eco, str)
        and aff_eco.strip()
        and aff_eco.strip().lower() != ecosystem.lower()
    ):
        return False
    return not (isinstance(aff_name, str) and aff_name.strip()) or (
        package_key(ecosystem, aff_name) == package_key(ecosystem, name)
    )


def _range_fixed_versions(version_range: object) -> list[str]:
    if not isinstance(version_range, dict) or str(version_range.get("type", "")).upper() == "GIT":
        return []
    events = version_range.get("events", [])
    return (
        [
            e["fixed"]
            for e in events
            if isinstance(e, dict) and isinstance(e.get("fixed"), str) and e["fixed"]
        ]
        if isinstance(events, list)
        else []
    )


def _affected_fixed_versions(affected: object, ecosystem: str, name: str) -> list[str]:
    if not isinstance(affected, dict) or not _affected_matches_package(affected, ecosystem, name):
        return []
    return [v for r in affected.get("ranges", []) for v in _range_fixed_versions(r)]


def _osv_fixed_versions(
    members: Sequence[Mapping[str, Any]], ecosystem: str, name: str
) -> tuple[str, ...]:
    fixed: set[str] = set()
    for member in members:
        for affected in member.get("affected", []):
            fixed.update(_affected_fixed_versions(affected, ecosystem, name))
    return tuple(sorted(fixed))


def group_advisory(
    lock: str,
    ecosystem: str,
    pkg: Mapping[str, str],
    group: Mapping[str, Any],
    vulns_by_id: Mapping[str, Mapping[str, Any]],
) -> Advisory:
    members = [vulns_by_id[vid] for vid in group["ids"]]
    ordered = sorted(group["ids"])
    ident = next((item for item in ordered if item.startswith("MAL-")), ordered[0])
    raw_aliases = [
        *group["ids"],
        *group.get("aliases", []),
        *(a for m in members for a in m.get("aliases", [])),
    ]
    aliases = malicious_aliases(ident, raw_aliases, any(_vuln_marks_malicious(m) for m in members))
    fixes = _osv_fixed_versions(members, ecosystem, pkg["name"])
    return checked(Advisory(lock, ecosystem, pkg["name"], pkg["version"], ident, aliases, fixes))


def lock_ecosystem(path: str) -> str | None:
    name = PurePosixPath(path).name
    if name.startswith("requirements") and name.endswith(".txt"):
        return "PyPI"
    return LOCK_ECOSYSTEMS.get(name)


def parent(path: str) -> str:
    return PurePosixPath(path).parent.as_posix()


def _toml_declares_dependencies(name: str, text: str) -> bool:
    data = tomllib.loads(text)
    if name == "Cargo.toml":
        tables = [data, data.get("workspace", {}), *data.get("target", {}).values()]
        return any(v for table in tables for k, v in table.items() if k.endswith("dependencies"))
    project = data.get("project", {})
    poetry = data.get("tool", {}).get("poetry", {})
    return any(
        [
            project.get("dependencies"),
            *project.get("optional-dependencies", {}).values(),
            *data.get("dependency-groups", {}).values(),
            set(poetry.get("dependencies", {})) - {"python"},
            *(group.get("dependencies") for group in poetry.get("group", {}).values()),
        ]
    )


def declares_dependencies(name: str, text: str) -> bool:
    if name in {"package.json", "composer.json"}:
        data = json.loads(text)
        keys = ("require", "require-dev") if name == "composer.json" else NPM_DEPENDENCY_KEYS
        return any(data.get(key) for key in keys)
    if name == "go.mod":
        return re.search(r"^\s*require\b", text, re.MULTILINE) is not None
    if name == "Gemfile":
        return re.search(r"^\s*gem\s", text, re.MULTILINE) is not None
    return _toml_declares_dependencies(name, text)


def local_paths(source: Mapping[str, str]) -> list[str]:
    return [source[kind] for kind in sorted(LOCAL_SOURCES.intersection(source))]


def _uv_lock_members(text: str) -> list[str]:
    packages = tomllib.loads(text).get("package", [])
    return [path for package in packages for path in local_paths(package.get("source", {}))]


def lock_members(lock: str, text: str) -> set[str]:
    """Other directories whose manifests a lock pins: uv path sources and npm workspaces."""
    name = PurePosixPath(lock).name
    if name == "uv.lock":
        relative = _uv_lock_members(text)
    elif name in NPM_LOCKS:
        relative = [
            key
            for key in json.loads(text).get("packages", {})
            if key and "node_modules/" not in key
        ]
    else:
        return set()
    return {posixpath.normpath(posixpath.join(parent(lock), path)) for path in relative}


def coverage_findings(root: Path, locks: Sequence[str], manifests: Sequence[str]) -> list[str]:
    """Manifests with dependencies that no lock of their ecosystem pins."""
    covered = {(parent(lock), lock_ecosystem(lock)) for lock in locks}
    for lock in locks:
        try:
            members = lock_members(lock, (root / lock).read_text())
        except (OSError, ValueError, AttributeError, TypeError):
            continue  # The lock's own audit reports why it cannot be read.
        covered |= {(member, lock_ecosystem(lock)) for member in members}
    findings = []
    for path in manifests:
        if (parent(path), MANIFESTS[PurePosixPath(path).name]) in covered:
            continue
        try:
            declared = declares_dependencies(PurePosixPath(path).name, (root / path).read_text())
        except (OSError, ValueError, AttributeError, TypeError):
            findings.append(
                failure(
                    "manifest-without-lock",
                    path,
                    "unreadable manifest with no lock of its ecosystem: repair the manifest",
                )
            )
            continue
        if declared:
            findings.append(
                failure(
                    "manifest-without-lock",
                    path,
                    "dependencies are declared with no lock of their ecosystem: commit a lock "
                    "file beside the manifest or pin it from a workspace lock",
                )
            )
    return findings


def checked_exit(result: subprocess.CompletedProcess[str], advisories: list[Advisory]) -> None:
    if result.returncode not in (0, 1) or (result.returncode and not advisories):
        detail = result.stderr.strip()
        raise AuditError(
            "auditor returned a nonzero exit status" + (": " + detail if detail else "")
        )


def osv_audit(
    lock: str, spec: str, ecosystem: str, expected: dict[str, set[str]], run: AuditRunner
) -> LockReport:
    if not expected:
        return LockReport({}, [])
    base = f"uv run --project orchestrator --extra dev --locked {AUDITOR_PACKAGE} scan"
    cmd = [*shlex.split(base), "--format", "json", "--all-packages", "--lockfile", spec]
    audited = run(cmd, timeout=300)
    if "Skipping malformed" in audited.stderr or "error:" in audited.stderr:
        raise AuditError("auditor reported malformed lockfile or scan error")
    entries = osv_report_packages(audited.stdout, ecosystem)
    advisories: list[Advisory] = []
    inventory: dict[str, set[str]] = {}
    for entry in entries:
        pkg = entry["package"]
        inventory.setdefault(package_key(ecosystem, pkg["name"]), set()).add(pkg["version"])
        vulns_by_id = {v["id"]: v for v in entry.get("vulnerabilities", [])}
        advisories.extend(
            group_advisory(lock, ecosystem, pkg, g, vulns_by_id) for g in entry.get("groups", [])
        )
    checked_exit(audited, advisories)
    if inventory != expected:
        raise AuditError(f"auditor inventory for {lock} differs from lockfile")
    return LockReport(inventory, advisories)


def uv_inventory(packages: object) -> dict[str, set[str]]:
    if not isinstance(packages, list) or not all(isinstance(p, dict) for p in packages):
        raise AuditError("uv.lock has a malformed package list")
    inventory: dict[str, set[str]] = {}
    for pkg in packages:
        if not LOCAL_SOURCES.intersection(pkg.get("source", {})):
            inventory.setdefault(package_key("PyPI", pkg["name"]), set()).add(str(pkg["version"]))
    return inventory


def requirements_inventory(lock: str, text: str) -> dict[str, set[str]]:
    inventory: dict[str, set[str]] = {}
    for raw_line in text.replace("\\\n", " ").splitlines():
        line = re.sub(r"(?:^|\s)#.*$", "", raw_line).strip()
        if not line:
            continue
        if line.startswith("-"):
            raise AuditError(f"{lock} has unsupported requirement option {line.split()[0]}")
        req = Requirement(re.sub(r"\s+--hash(?:=|\s+)\S+", "", line).strip())
        if req.url or not re.fullmatch(r"===?[^*,;\s]+", str(req.specifier)):
            raise AuditError(f"{lock} requirement {req.name} lacks an exact version pin")
        ver = next(iter(req.specifier)).version
        inventory.setdefault(package_key("PyPI", req.name), set()).add(ver)
    return inventory


def audit_uv(root: Path, lock: str, run: AuditRunner) -> LockReport:
    expected = uv_inventory(tomllib.loads((root / lock).read_text()).get("package", []))
    return osv_audit(lock, lock, "PyPI", expected, run)


def audit_requirements(root: Path, lock: str, run: AuditRunner) -> LockReport:
    expected = requirements_inventory(lock, (root / lock).read_text())
    return osv_audit(lock, lock, "PyPI", expected, run)


def npm_inventory(lock: str, packages: object) -> dict[str, set[str]]:
    if not isinstance(packages, dict):
        raise AuditError(f"{lock} has no packages map (lockfileVersion 2 or later)")
    inventory: dict[str, set[str]] = {}
    for key, entry in packages.items():
        if "node_modules/" in key and isinstance(entry, dict) and "version" in entry:
            name = entry.get("name") or key.rsplit("node_modules/", 1)[1]
            inventory.setdefault(str(name), set()).add(str(entry["version"]))
    return inventory


def audit_npm(root: Path, lock: str, run: AuditRunner) -> LockReport:
    expected = npm_inventory(lock, json.loads((root / lock).read_text()).get("packages"))
    spec = (
        f"package-lock.json:{lock}" if PurePosixPath(lock).name == "npm-shrinkwrap.json" else lock
    )
    return osv_audit(lock, spec, "npm", expected, run)


AUDITORS = {
    "uv.lock": audit_uv,
    "package-lock.json": audit_npm,
    "npm-shrinkwrap.json": audit_npm,
}


def audit_lock(root: Path, lock: str, run: AuditRunner) -> LockReport:
    name = PurePosixPath(lock).name
    auditor = AUDITORS.get(name) or audit_requirements
    try:
        return auditor(root, lock, run)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AuditError(f"audit tool failed ({type(error).__name__})") from None
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise AuditError(f"unreadable lock or report ({type(error).__name__})") from None


def advisory_finding(item: Advisory) -> str:
    return (
        f"{AUDIT} lock={item.lock} ecosystem={item.ecosystem} package={item.package}"
        f" version={item.version} advisory={item.advisory}"
        f" aliases={','.join(item.aliases)} fix={','.join(item.fixes)}"
    )


def exception_problem(entry: object, today: date) -> str:
    if not isinstance(entry, dict):
        return "is not an object"
    missing = sorted(EXCEPTION_FIELDS - set(entry))
    extra = sorted(set(entry) - EXCEPTION_FIELDS)
    if missing or extra:
        return f"fields differ: missing {missing or 'none'} extra {extra or 'none'}"
    if not all(isinstance(value, str) and value.strip() for value in entry.values()):
        return "fields must be non-empty strings"
    try:
        expires = date.fromisoformat(entry["expires"])
    except ValueError:
        return f"expires {entry['expires']} is not an ISO date"
    return f"expired on {expires.isoformat()}" if expires < today else ""


def _parse_exceptions_document(text: str) -> tuple[list[Any] | None, str]:
    try:
        data = json.loads(text)
    except ValueError:
        return None, "exceptions file is not valid JSON"
    if (
        not isinstance(data, dict)
        or set(data) != {"schemaVersion", "exceptions"}
        or data["schemaVersion"] != 1
        or not isinstance(data["exceptions"], list)
    ):
        return None, "exceptions file must hold schemaVersion 1 and an exceptions list"
    return data["exceptions"], ""


def exception_findings(
    advisories: list[Advisory],
    reports: Mapping[str, LockReport],
    text: str,
    today: date,
) -> tuple[list[Advisory], list[str]]:
    """Suppress advisories that a valid owner-approved exception names; report invalid ones."""
    entries, parse_error = _parse_exceptions_document(text)
    if entries is None:
        return advisories, [failure("exception", EXCEPTIONS, parse_error)]
    suppressed: set[Advisory] = set()
    findings = []
    for index, entry in enumerate(entries):
        problem = exception_problem(entry, today)
        if not problem:
            problem, matched = exception_match(entry, advisories, reports, suppressed)
            suppressed |= matched
        if problem:
            findings.append(failure("exception", EXCEPTIONS, f"exception {index} {problem}"))
    return [item for item in advisories if item not in suppressed], findings


def _matching_advisories(
    entry: Mapping[str, str], advisories: Sequence[Advisory], key: str
) -> set[Advisory]:
    lock, version, advisory = entry["lock"], entry["version"], entry["advisory"]
    return {
        item
        for item in advisories
        if item.lock == lock
        and package_key(item.ecosystem, item.package) == key
        and item.version == version
        and advisory in (item.advisory, *item.aliases)
    }


def exception_match(
    entry: Mapping[str, str],
    advisories: Sequence[Advisory],
    reports: Mapping[str, LockReport],
    suppressed: set[Advisory],
) -> tuple[str, set[Advisory]]:
    lock, version = entry["lock"], entry["version"]
    if lock not in reports:
        return f"names {lock}, which has no completed audit", set()
    key = package_key(lock_ecosystem(lock) or "", entry["package"])
    if version not in reports[lock].inventory.get(key, set()):
        return f"version {entry['package']}=={version} no longer matches {lock}", set()
    matched = _matching_advisories(entry, advisories, key)
    if not matched:
        return f"{entry['advisory']} matches no current finding", set()
    fixed = sorted({fix for item in matched for fix in item.fixes})
    if fixed:
        return f"{entry['advisory']} now has a fix ({', '.join(fixed)})", set()
    if matched & suppressed:
        return f"{entry['advisory']} duplicates another exception", set()
    return "", matched
