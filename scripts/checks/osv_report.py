"""OSV JSON report parsing, validation, and advisory normalisation for dependency audits."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from packaging.utils import canonicalize_name

TOKEN = re.compile(r"[^\s;,]+")
MALICIOUS_CWE = "CWE-506"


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
