#!/usr/bin/env python3
"""Validate maintained Python structure and class shape."""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from git_inventory import is_fixture_program, python_paths, repo_paths

CLASS_MAX_LINES = 700
CLASS_MAX_PUBLIC_METHODS = 20
CLASS_MAX_INIT_ARGS = 8
CLASS_MAX_INSTANCE_ATTRIBUTES = 12

MAINTAINED_ROOTS: tuple[str, ...] = (
    "contract/src/raidar_contract/",
    "contract/conformance/",
    "orchestrator/hatch_build.py",
    "orchestrator/src/raidar/",
    "orchestrator/tests/",
    "scripts/checks/", "scripts/release/",
    ".agents/skills/",
)
SCRIPT_ROOTS = ("scripts/checks/", "scripts/release/")
TEST_ROOTS = ("orchestrator/tests/",)
SKILL_ROOTS = (".agents/skills/",)
# The repository deliberately keeps test cases flat; support and fixture owners
# are separate groups, rather than implicitly accepting arbitrary test paths.
CANONICAL_TEST_GROUPS = {
    "behaviour": ("orchestrator/tests/test_*.py",),
    "support": ("orchestrator/tests/*_support.py", "orchestrator/tests/process_guard.py"),
    "fixtures": ("orchestrator/tests/fixtures/**", "orchestrator/tests/review_fixtures/**"),
}
SCRIPT_NAME_EXCEPTIONS = {
    "scripts/checks/check_toolchain_pins.py", "scripts/checks/git_inventory.py",
    "scripts/checks/osv_report.py",
}
GENERIC_NAME_ALLOWLIST: set[str] = set()
SOURCE_ROOTS = ("orchestrator/src/raidar/", "contract/src/raidar_contract/", "lab/stages/")
ADAPTER_IMPORT_ALLOWLIST = {
    "orchestrator/src/raidar/grading/runtime/raidar_oracle_plugin.py",
    "orchestrator/src/raidar/scoring/code_quality/measurement.py",
    "orchestrator/src/raidar/scoring/framework/registry.py",
}
CONTRACT_FILES = {
    "contract/src/raidar_contract/agent.py",
    "contract/src/raidar_contract/call.py",
    "orchestrator/src/raidar/judge/protocol.py",
    "orchestrator/src/raidar/subject/agent/protocol.py",
    "orchestrator/src/raidar/scoring/framework/context.py",
}
# These exact annotations carry untyped JSON records, not executable collaborators.
# Bindings and spelling are both pinned: a new field/parameter is never exempt.
CONTRACT_DATA_ANNOTATIONS = {
    "orchestrator/src/raidar/judge/protocol.py": {
        # Parser inputs are untrusted JSON values, refined by the parser itself.
        "parse_questions.raw": "Any",
        "parse_answers.raw": "Any",
    },
    "orchestrator/src/raidar/scoring/framework/context.py": {
        # Recorded agent results and scorer/problem configuration are JSON documents.
        "StepInputs.agent_result": "Mapping[str, Any] | None",
        "AssessContext.config": "Mapping[str, Any]",
        "AssessContext.problem_config": "Mapping[str, Any]",
    },
    "orchestrator/src/raidar/subject/agent/protocol.py": {
        # Harness isolation is serialized evidence, never an injected collaborator.
        "NativeAgent.harness_isolation": "dict[str, Any] | None",
    },
}
LOOP_DEPTH_ROOTS = SOURCE_ROOTS + SCRIPT_ROOTS
# Exact process seam owners. Nested functions do not inherit approval.
SEAM_SUBPROCESS_WRAPPERS: dict[str, set[str]] = {
    "orchestrator/src/raidar/cli/agent.py": {"agent_setup_auth"},
    "orchestrator/src/raidar/cli/env_harbor.py": {"compose_preflight_reason", "env_setup"},
    "orchestrator/src/raidar/cli/process.py": {"run_or_raise"},
    "orchestrator/src/raidar/cli/repo_state.py": {
        "repo_paths_from_git_cmd",
        "repo_name_status_from_git_cmd",
        "has_unstaged_changes",
    },
    "orchestrator/src/raidar/cli/stage_lock.py": {"_uv"},
    "orchestrator/src/raidar/design/problem/variant_shim.py": {"main"},
    "orchestrator/src/raidar/engine/job/detach.py": {"launch", "supervise"},
    "orchestrator/src/raidar/engine/target/transport.py": {"run_command", "spawn_detached"},
    "orchestrator/src/raidar/engine/trial/cleanup.py": {"_run"},
    "orchestrator/src/raidar/engine/trial/environment.py": {
        "RunScopedDockerEnvironment._resolve_main_container",
        "RunScopedDockerEnvironment._run_engine_command",
        "RunScopedDockerEnvironment.download_dir_with_exclusions",
    },
    "orchestrator/src/raidar/grading/closure.py": {"run_docker"},
    "orchestrator/src/raidar/grading/resolver.py": {"UvResolver.identity", "UvResolver._compile"},
    "orchestrator/src/raidar/grading/sandbox.py": {
        "DockerCopySandbox._exec",
        "DockerCopySandbox._start_and_wait",
        "sweep_grader_orphans",
    },
    "orchestrator/src/raidar/scoring/code_quality/measurement.py": {"run_process"},
    "orchestrator/src/raidar/subject/agent/adapters/claude_auth.py": {
        "read_claude_keychain_credentials",
    },
    "orchestrator/src/raidar/subject/release_check.py": {"_git"},
    "orchestrator/src/raidar/subject/environment/python/image.py": {"run_docker"},
    "orchestrator/src/raidar/subject/environment/python/provisioner.py": {"run_command"},
    "orchestrator/src/raidar/subject/primitive/gate_tool.py": {
        "_git",
        "_spawn",
        "prerequisites",
        "_version",
    },
    "orchestrator/src/raidar/subject/primitive/payload/install_tree.py": {"_run"},
    "orchestrator/src/raidar/subject/workflow/package_checks.py": {"uv_lock_stale"},
    "orchestrator/src/raidar/subject/workflow/stage_container.py": {"PackContainer._run"},
    "lab/stages/raidar/verify/tool/src/verify_tool/checks.py": {"run"},
    "lab/stages/raidar/test-evidence/tool/src/test_evidence_tool/scope.py": {"run_command"},
    "scripts/checks/check-mypy-coverage.py": {"main"},
    "scripts/checks/check-ruff-suppressions.py": {"main"},
    "scripts/checks/check-ruff.py": {"main"},
    "scripts/checks/git_inventory.py": {"_git_paths"},
    "scripts/release/bump-version.py": {
        "git_output",
        "get_commits_since_last_bump",
        "render_lock_update",
    },
    "scripts/release/verify-version-wiring.py": {"_git"},
    "scripts/checks/check-toolchain-parity.py": {"run_process"},
    "scripts/checks/run-affected-seams.py": {"main"},
    "scripts/checks/check-repository-paths.py": {"dependency_findings"},
}
EXCLUDED_PREFIXES = ("docs/", "lab/experiments/")
# Catch-all words never name a directory or a module stem (exact whole names only, so compound
# names such as snapshot_compat stay valid).
GENERIC_NAME_PARTS = frozenset(
    {
        "common",
        "compat",
        "fallback",
        "helpers",
        "legacy",
        "manager",
        "misc",
        "new",
        "old",
        "stuff",
        "temp",
        "utils",
    }
)
SNAKE_CASE = re.compile(r"_*[a-z][a-z0-9_]*")
# ``*Analyzer`` classes under these roots inherit an approved base (PYQ210) and implement the
# base's entrypoint (PYQ211). Scorers use a structural Protocol and are not ``*Analyzer``
# classes, so no base is approved: introducing a nominal analyzer hierarchy approves one here.
ANALYZER_ROOTS = (
    "orchestrator/src/raidar/scoring/",
    "orchestrator/src/raidar/evaluation/analysis/",
    "orchestrator/src/raidar/engine/health/",
)
ANALYZER_BASES: frozenset[str] = frozenset()
ANALYZER_ENTRYPOINTS: dict[str, str] = {}
ALLOWED_TEST_ROOT_FILES = {
    "orchestrator/tests/__init__.py",
    "orchestrator/tests/conftest.py",
}
SCRIPT_NAME_ALLOWLIST = {
    "bump-version.py",
    "check-ruff.py",
    "check-ruff-suppressions.py",
    "check-mypy-coverage.py",
    "check-python-fanout.py",
    "check-python-quality.py",
    "check-structure.py",
    "check-test-hygiene.py",
    "check-feature-map.py",
    "check-test-integrity.py",
    "check-repository-paths.py",
    "verify-version-wiring.py",
    "check_toolchain_pins.py",
    "check-toolchain-parity.py",
    "check-analyzer-scope.py",
    "run-affected-seams.py",
}

# V2: only these lab-owned paths may install dependencies; no workflow installs independently.
INSTALL_MODULES = frozenset(
    {
        "cli/env_harbor.py",
        "design/problem/harbor_engine.py",
        "engine/trial/workspace.py",
        "grading/closure.py",
        "subject/environment/python/provisioner.py",
        "subject/primitive/install.py",
        "subject/primitive/payload/install_tree.py",
    }
)
INSTALL_COMMAND = re.compile(r"\b(?:pip\s+install|uv\s+sync)\b")
PRODUCT_PREFIX = "orchestrator/src/raidar/"
CALLS_MODULE = "subject/primitive/calls.py"


@dataclass(frozen=True)
class Diagnostic:
    code: str
    relpath: str
    line: int
    message: str

    def render(self) -> str:
        return f"{self.relpath}:{self.line}: {self.code} {self.message}"


def repo_relative_path(repo_root: Path, path: Path) -> str:
    return path.relative_to(repo_root).as_posix()


def path_matches_prefix(relpath: str, prefix: str) -> bool:
    normalized_prefix = prefix.rstrip("/")
    return relpath == normalized_prefix or relpath.startswith(f"{normalized_prefix}/")


def is_excluded_relpath(relpath: str) -> bool:
    normalized = Path(relpath).as_posix()
    return normalized.startswith(EXCLUDED_PREFIXES) or is_fixture_program(normalized)


def _is_maintained_root(relpath: str) -> bool:
    return any(path_matches_prefix(relpath, root) for root in MAINTAINED_ROOTS) or bool(
        re.match(r"^lab/stages/[^/]+/[^/]+/tool/src/", relpath)
    )


def is_maintained_python_relpath(relpath: str) -> bool:
    normalized = Path(relpath).as_posix()
    if not normalized.endswith(".py") or is_excluded_relpath(normalized):
        return False
    return _is_maintained_root(normalized)


def discover_maintained_python_files(repo_root: Path) -> list[Path]:
    return sorted(
        repo_root / relpath
        for relpath in python_paths(repo_root)
        if not is_excluded_relpath(relpath)
    )


def _is_snake_case_name(name: str) -> bool:
    return SNAKE_CASE.fullmatch(name) is not None


def _root_diagnostics(relpath: str) -> list[Diagnostic]:
    if _is_maintained_root(relpath):
        return []
    return [
        Diagnostic(
            "PYQ100",
            relpath,
            1,
            "Python file is outside canonical maintained roots; "
            "move it into an owned root or register its owner",
        )
    ]


def _python_dir_parts(relpath: str) -> tuple[str, ...]:
    """Stage namespaces and names are data labels, not Python import packages."""
    parts = Path(relpath).parts[:-1]
    if relpath.startswith("lab/stages/"):
        return parts[:2] + parts[4:]
    if relpath.startswith("orchestrator/tests/fixtures/stages/"):
        return parts[:4] + parts[6:]
    return parts


def _generic_name_diagnostics(relpath: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    parts = Path(relpath).parts[:-1]
    # Stage namespace/name segments are data labels, not Python package names.
    label_indices: set[int] = set()
    if relpath.startswith("lab/stages/"):
        label_indices = {2, 3}
    elif relpath.startswith("orchestrator/tests/fixtures/stages/"):
        label_indices = {4, 5}
    for index, part in enumerate(parts):
        if index in label_indices:
            continue
        prefix = "/".join(parts[: index + 1])
        if part in GENERIC_NAME_PARTS and prefix not in GENERIC_NAME_ALLOWLIST:
            diagnostics.append(
                Diagnostic(
                    "PYQ103",
                    relpath,
                    1,
                    f"generic catch-all directory '{part}' is not approved; "
                    "rename it for its owner or approve its exact path",
                )
            )
    stem = Path(relpath).stem
    if stem in GENERIC_NAME_PARTS and relpath not in GENERIC_NAME_ALLOWLIST:
        diagnostics.append(
            Diagnostic(
                "PYQ104",
                relpath,
                1,
                f"generic catch-all module '{stem}' is not approved; "
                "rename it for its responsibility or approve its exact path",
            )
        )
    return diagnostics


def _module_name_diagnostics(relpath: str) -> list[Diagnostic]:
    if any(path_matches_prefix(relpath, root) for root in SCRIPT_ROOTS):
        return []
    stem = Path(relpath).stem
    if _is_snake_case_name(stem):
        return []
    return [
        Diagnostic(
            "PYQ107",
            relpath,
            1,
            f"Python module '{Path(relpath).name}' is not snake_case; "
            "rename the module to snake_case",
        )
    ]


def _package_dir_diagnostics(relpath: str) -> list[Diagnostic]:
    if any(path_matches_prefix(relpath, root) for root in SKILL_ROOTS):
        return []
    diagnostics: list[Diagnostic] = []
    ignored_parts = {
        "checks",
        "orchestrator",
        "raidar",
        "release",
        "scripts",
        "src",
        "tests",
    }
    parts = _python_dir_parts(relpath)
    for part in parts:
        if part in ignored_parts or _is_snake_case_name(part):
            continue
        diagnostics.append(
            Diagnostic(
                "PYQ105",
                relpath,
                1,
                f"Python package directory '{part}' is not snake_case; "
                "rename the directory to snake_case",
            )
        )
    return diagnostics


def structure_diagnostics_for_relpath(relpath: str) -> list[Diagnostic]:
    normalized = Path(relpath).as_posix()
    if is_excluded_relpath(normalized):
        return []
    diagnostics = _root_diagnostics(normalized)
    if diagnostics:
        return diagnostics
    if normalized in ALLOWED_TEST_ROOT_FILES:
        return []
    diagnostics.extend(_policy_path_diagnostics(normalized))
    diagnostics.extend(_package_dir_diagnostics(normalized))
    diagnostics.extend(_module_name_diagnostics(normalized))
    diagnostics.extend(_generic_name_diagnostics(normalized))
    return diagnostics


def _script_name_diagnostic(relpath: str) -> Diagnostic | None:
    if not any(path_matches_prefix(relpath, root) for root in SCRIPT_ROOTS):
        return None
    if relpath in SCRIPT_NAME_EXCEPTIONS:
        return None
    name = Path(relpath).name
    if name in SCRIPT_NAME_ALLOWLIST and re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\.py", name):
        return None
    msg = "command is not approved kebab-case; rename it and register its command basename"
    return Diagnostic("PYQ101", relpath, 1, msg)


def _matches_canonical_test_group(relpath: str) -> bool:
    return any(
        fnmatchcase(relpath, pat) and ("**" in pat or relpath.count("/") == pat.count("/"))
        for patterns in CANONICAL_TEST_GROUPS.values()
        for pat in patterns
    )


def _skill_path_diagnostics(relpath: str) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    for root in SKILL_ROOTS:
        if not path_matches_prefix(relpath, root):
            continue
        skill = relpath.removeprefix(root.rstrip("/") + "/").split("/")[0]
        if re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", skill) is None:
            msg = f"skill directory '{skill}' is not kebab-case; rename the skill directory"
            findings.append(Diagnostic("PYQ106", relpath, 1, msg))
    return findings


def _policy_path_diagnostics(relpath: str) -> list[Diagnostic]:
    script_finding = _script_name_diagnostic(relpath)
    findings = [script_finding] if script_finding is not None else []
    in_tests = any(path_matches_prefix(relpath, root) for root in TEST_ROOTS)
    if in_tests and not _matches_canonical_test_group(relpath):
        msg = "test path has no canonical group; move it into an owned group or map its behaviour"
        findings.append(Diagnostic("PYQ102", relpath, 1, msg))
    return findings + _skill_path_diagnostics(relpath)


def _is_owned_test_path(relpath: str) -> bool:
    return relpath.startswith(("orchestrator/tests/", "contract/conformance/")) or bool(
        re.match(r"^lab/stages/[^/]+/[^/]+/tests/", relpath)
    )


def _decorated_tier_problems(
    functions: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
) -> list[str]:
    tier_markers = {
        f"pytest.mark.{tier}" for tier in ("slow", "quality", "docker", "security", "perf")
    }
    problems: list[str] = []
    for node in functions:
        for decorator in node.decorator_list:
            marker = decorator.func if isinstance(decorator, ast.Call) else decorator
            rendered = ast.unparse(marker)
            if rendered in tier_markers:
                problems.append(f"{rendered} decorates {node.name}")
    return problems


def placement_problems(relpath: str, tree: ast.Module) -> list[str]:
    """File-level test ownership and tier markers shared by repository checks."""
    functions = [
        node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    problems: list[str] = []
    if any(node.name.startswith("test_") for node in functions) and not _is_owned_test_path(
        relpath
    ):
        problems.append("test functions live outside an owned test directory")
    if relpath.startswith("orchestrator/tests/"):
        problems.extend(_decorated_tier_problems(functions))
    return problems


def _skill_directory_selected(directory: Path, selected: Sequence[Path]) -> bool:
    return not selected or any(
        scope == directory or scope in directory.parents or directory in scope.parents
        for scope in selected
    )


def _skill_directory_diagnostics(repo_root: Path, raw_paths: Sequence[str]) -> list[Diagnostic]:
    selected = [repo_root / raw for raw in raw_paths]
    findings: list[Diagnostic] = []
    directories = sorted(
        {
            repo_root / root / relative.removeprefix(root).split("/", 1)[0]
            for relative in repo_paths(repo_root)
            for root in SKILL_ROOTS
            if relative.startswith(root) and "/" in relative.removeprefix(root)
        }
    )
    for directory in directories:
        if _skill_directory_selected(directory, selected):
            findings.extend(_policy_path_diagnostics(repo_relative_path(repo_root, directory)))
    return findings


def structure_diagnostics(repo_root: Path, paths: Sequence[Path]) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for path in paths:
        diagnostics.extend(structure_diagnostics_for_relpath(repo_relative_path(repo_root, path)))
    return diagnostics


def _public_methods(
    class_node: ast.ClassDef,
) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in class_node.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and not node.name.startswith("_")
    ]


def _init_arg_count(method: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    args = list(method.args.posonlyargs) + list(method.args.args)
    if args and args[0].arg == "self":
        args = args[1:]
    return len(args) + len(method.args.kwonlyargs)


def _self_attributes(class_node: ast.ClassDef) -> set[str]:
    attributes: set[str] = set()
    for node in ast.walk(class_node):
        if not isinstance(node, ast.Attribute):
            continue
        if not isinstance(node.ctx, ast.Store):
            continue
        if isinstance(node.value, ast.Name) and node.value.id == "self":
            attributes.add(node.attr)
    return attributes


def _class_shape_diagnostics(class_node: ast.ClassDef, relpath: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    end = getattr(class_node, "end_lineno", class_node.lineno) or class_node.lineno
    line_count = end - class_node.lineno + 1
    if line_count > CLASS_MAX_LINES:
        msg = f"class '{class_node.name}' has {line_count} lines > {CLASS_MAX_LINES}"
        diagnostics.append(Diagnostic("PYQ200", relpath, class_node.lineno, msg))
    public_methods = _public_methods(class_node)
    if len(public_methods) > CLASS_MAX_PUBLIC_METHODS:
        msg = (
            f"class '{class_node.name}' has {len(public_methods)} public methods "
            f"> {CLASS_MAX_PUBLIC_METHODS}"
        )
        diagnostics.append(Diagnostic("PYQ201", relpath, class_node.lineno, msg))
    attributes = _self_attributes(class_node)
    if len(attributes) > CLASS_MAX_INSTANCE_ATTRIBUTES:
        msg = (
            f"class '{class_node.name}' assigns {len(attributes)} instance attributes "
            f"> {CLASS_MAX_INSTANCE_ATTRIBUTES}"
        )
        diagnostics.append(Diagnostic("PYQ203", relpath, class_node.lineno, msg))
    return diagnostics


def _constructor_diagnostics(class_node: ast.ClassDef, relpath: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for method in class_node.body:
        if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if method.name == "__init__":
            arg_count = _init_arg_count(method)
            if arg_count > CLASS_MAX_INIT_ARGS:
                msg = (
                    f"constructor for '{class_node.name}' has {arg_count} parameters "
                    f"> {CLASS_MAX_INIT_ARGS}"
                )
                diagnostics.append(Diagnostic("PYQ202", relpath, method.lineno, msg))
    return diagnostics


def _base_names(class_node: ast.ClassDef) -> set[str]:
    """Each base as written and by its last dotted name; a subscripted generic by its origin."""
    names: set[str] = set()
    for base in class_node.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        dotted = ast.unparse(target)
        names.update({dotted, dotted.rsplit(".", 1)[-1]})
    return names


def _analyzer_base_diagnostic(
    class_node: ast.ClassDef, relpath: str, bases: set[str]
) -> Diagnostic | None:
    in_analyzer_root = any(path_matches_prefix(relpath, root) for root in ANALYZER_ROOTS)
    missing_base = not (ANALYZER_BASES & bases)
    if not (in_analyzer_root and class_node.name.endswith("Analyzer") and missing_base):
        return None
    return Diagnostic(
        "PYQ210",
        relpath,
        class_node.lineno,
        f"analyzer class '{class_node.name}' inherits no approved analyzer base; "
        "inherit a base listed in ANALYZER_BASES",
    )


def _analyzer_diagnostics(class_node: ast.ClassDef, relpath: str) -> list[Diagnostic]:
    bases = _base_names(class_node)
    base_finding = _analyzer_base_diagnostic(class_node, relpath, bases)
    diagnostics = [base_finding] if base_finding is not None else []
    defined = {
        node.name
        for node in class_node.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    diagnostics.extend(
        Diagnostic(
            "PYQ211",
            relpath,
            class_node.lineno,
            f"analyzer class '{class_node.name}' does not define {entrypoint}; "
            f"implement {entrypoint} on the class",
        )
        for base, entrypoint in ANALYZER_ENTRYPOINTS.items()
        if base in bases and entrypoint not in defined
    )
    return diagnostics


def class_interface_diagnostics_for_source(source: str, relpath: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    tree = ast.parse(source, filename=relpath)
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        diagnostics.extend(_class_shape_diagnostics(node, relpath))
        diagnostics.extend(_constructor_diagnostics(node, relpath))
        diagnostics.extend(_analyzer_diagnostics(node, relpath))
    diagnostics.extend(_seam_diagnostics(tree, relpath))
    diagnostics.extend(_contract_diagnostics(tree, relpath))
    return diagnostics


def _record_import_aliases(node: ast.AST, names: dict[str, str]) -> None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            root = alias.name.split(".")[0]
            names[alias.asname or root] = alias.name if alias.asname else root
    elif isinstance(node, ast.ImportFrom) and node.module:
        for alias in node.names:
            names[alias.asname or alias.name] = f"{node.module}.{alias.name}"


def _import_names(tree: ast.AST) -> dict[str, str]:
    """Resolve aliases without mistaking unrelated .run methods for processes."""
    names: dict[str, str] = {}
    pending = list(ast.iter_child_nodes(tree))
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        pending.extend(ast.iter_child_nodes(node))
        _record_import_aliases(node, names)
    return names


def _qualified_name(node: ast.AST, names: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return names.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return f"{_qualified_name(node.value, names)}.{node.attr}"
    return ""


_PROCESS_CALLS = frozenset(
    {
        "subprocess.run",
        "subprocess.Popen",
        "subprocess.call",
        "subprocess.check_call",
        "subprocess.check_output",
        "subprocess.getoutput",
        "subprocess.getstatusoutput",
        "asyncio.create_subprocess_exec",
        "asyncio.create_subprocess_shell",
        "os.system",
        "os.popen",
    }
)
_DYNAMIC_IMPORT_CALLS = frozenset({"importlib.import_module", "__import__", "builtins.__import__"})


def _call_seam_diagnostics(
    node: ast.Call,
    names: dict[str, str],
    owner: str,
    relpath: str,
    scopes: tuple[bool, bool, set[str]],
) -> list[Diagnostic]:
    process_scope, dynamic_scope, allowed = scopes
    name = _qualified_name(node.func, names)
    findings: list[Diagnostic] = []
    if process_scope and name in _PROCESS_CALLS and owner not in allowed:
        findings.append(
            Diagnostic(
                "PYQ220",
                relpath,
                node.lineno,
                f"{name} is outside an approved process wrapper; "
                "move the call into an exact mapped seam function",
            )
        )
    if dynamic_scope and relpath not in ADAPTER_IMPORT_ALLOWLIST and name in _DYNAMIC_IMPORT_CALLS:
        findings.append(
            Diagnostic(
                "PYQ221",
                relpath,
                node.lineno,
                "dynamic import is outside an approved adapter; "
                "use a static import or register the exact adapter module",
            )
        )
    return findings


def _seam_diagnostics(tree: ast.AST, relpath: str) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    imported = _import_names(tree)
    scopes = (
        any(path_matches_prefix(relpath, root) for root in SOURCE_ROOTS + SCRIPT_ROOTS),
        any(path_matches_prefix(relpath, root) for root in SOURCE_ROOTS),
        SEAM_SUBPROCESS_WRAPPERS.get(relpath, set()),
    )

    def visit(node: ast.AST, names: dict[str, str], owner: str = "") -> None:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = f"{owner}.{node.name}" if owner else node.name
            names = names | _import_names(node)
        elif isinstance(node, ast.Lambda):
            owner = f"{owner}.<lambda>"
        if isinstance(node, ast.Call):
            findings.extend(_call_seam_diagnostics(node, names, owner, relpath, scopes))
        for child in ast.iter_child_nodes(node):
            visit(child, names, owner)

    visit(tree, imported)
    return findings


def _annotation_tree(annotation: ast.AST) -> ast.AST:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            return ast.parse(annotation.value, mode="eval").body
        except SyntaxError:
            return annotation
    return annotation


def _contract_alias_entry(node: ast.stmt) -> tuple[str, ast.AST] | None:
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
        return (target.id, node.value) if isinstance(target, ast.Name) else None
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
        return node.target.id, node.value
    if isinstance(node, ast.TypeAlias) and isinstance(node.name, ast.Name):
        return node.name.id, node.value
    return None


def _contract_aliases(tree: ast.Module) -> dict[str, ast.AST]:
    aliases: dict[str, ast.AST] = {}
    for node in tree.body:
        entry = _contract_alias_entry(node)
        if entry is not None:
            aliases[entry[0]] = entry[1]
    return aliases


def _annotation_part_matches(
    part: ast.AST,
    names: dict[str, str],
    aliases: dict[str, ast.AST],
    wanted: set[str],
    seen: frozenset[str],
) -> bool:
    if _qualified_name(part, names) in wanted:
        return True
    if isinstance(part, ast.Constant) and isinstance(part.value, str):
        parsed = _annotation_tree(part)
        return parsed is not part and _annotation_contains(parsed, names, aliases, wanted, seen)
    return (
        isinstance(part, ast.Name)
        and part.id in aliases
        and part.id not in seen
        and _annotation_contains(aliases[part.id], names, aliases, wanted, seen | {part.id})
    )


def _annotation_contains(
    annotation: ast.AST,
    names: dict[str, str],
    aliases: dict[str, ast.AST],
    wanted: set[str],
    seen: frozenset[str] = frozenset(),
) -> bool:
    annotation = _annotation_tree(annotation)
    return any(
        _annotation_part_matches(part, names, aliases, wanted, seen)
        for part in ast.walk(annotation)
    )


def _callable_arguments(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.arg]:
    return [
        *node.args.posonlyargs,
        *node.args.args,
        *node.args.kwonlyargs,
        *([node.args.vararg] if node.args.vararg else []),
        *([node.args.kwarg] if node.args.kwarg else []),
    ]


def _collaborator_diagnostics(
    annotation: ast.AST,
    binding: str,
    relpath: str,
    names: dict[str, str],
    aliases: dict[str, ast.AST],
) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    line = getattr(annotation, "lineno", 1)
    callables = {"typing.Callable", "collections.abc.Callable", "Callable"}
    if _annotation_contains(annotation, names, {}, callables):
        msg = (
            "collaborator annotation uses an inline Callable; define and use a named callable alias"
        )
        findings.append(Diagnostic("PYQ230", relpath, line, msg))
    data_annotation = CONTRACT_DATA_ANNOTATIONS.get(relpath, {}).get(binding)
    is_json_data = data_annotation == ast.unparse(_annotation_tree(annotation))
    if not is_json_data and _annotation_contains(annotation, names, aliases, {"typing.Any", "Any"}):
        msg = "collaborator annotation contains Any; use a concrete type or a capability protocol"
        findings.append(Diagnostic("PYQ231", relpath, line, msg))
    return findings


def _contract_diagnostics(tree: ast.Module, relpath: str) -> list[Diagnostic]:
    if relpath not in CONTRACT_FILES:
        return []
    names, aliases = _import_names(tree), _contract_aliases(tree)
    findings: list[Diagnostic] = []

    def visit(node: ast.AST, owner: str = "") -> None:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = f"{owner}.{node.name}" if owner else node.name
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for arg in _callable_arguments(node):
                if arg.annotation:
                    findings.extend(
                        _collaborator_diagnostics(
                            arg.annotation, f"{owner}.{arg.arg}", relpath, names, aliases
                        )
                    )
            return
        if isinstance(node, ast.AnnAssign) and owner:
            target = f"{owner}.{ast.unparse(node.target)}"
            found = _collaborator_diagnostics(node.annotation, target, relpath, names, aliases)
            findings.extend(found)
        for child in ast.iter_child_nodes(node):
            visit(child, owner)

    visit(tree)
    return findings


def scalability_diagnostics_for_source(source: str, relpath: str) -> list[Diagnostic]:
    """Bound syntactic loop depth; independent callable bodies start at zero."""
    if not any(path_matches_prefix(relpath, root) for root in LOOP_DEPTH_ROOTS):
        return []
    findings: list[Diagnostic] = []

    def visit(node: ast.AST, depth: int) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            depth = 0
        increment = 0
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            increment = 1
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            increment = len(node.generators)
        nested = depth + increment
        if depth <= 2 < nested:
            msg = (
                f"loop/comprehension depth {nested} exceeds 2; "
                "extract an independently named computation"
            )
            findings.append(Diagnostic("PYS250", relpath, getattr(node, "lineno", 1), msg))
        for child in ast.iter_child_nodes(node):
            visit(child, nested)

    visit(ast.parse(source, filename=relpath), 0)
    return findings


def _sequence_command_literal(node: ast.List | ast.Tuple) -> str | None:
    values = [item.value for item in node.elts if isinstance(item, ast.Constant)]
    words = [value for value in values if isinstance(value, str)]
    return " ".join(words) if len(words) == len(values) else None


def _node_command_literal(node: ast.AST, docstrings: set[int]) -> tuple[int, str] | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return (node.lineno, node.value) if id(node) not in docstrings else None
    if isinstance(node, ast.List | ast.Tuple):
        joined = _sequence_command_literal(node)
        return (node.lineno, joined) if joined is not None else None
    return None


def _command_literals(tree: ast.AST) -> list[tuple[int, str]]:
    """Inspect executable string/list literals, not prose docstrings."""
    docstrings = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        literal = _node_command_literal(node, docstrings)
        if literal is not None:
            found.append(literal)
    return found


def execution_boundary_diagnostics_for_source(source: str, relpath: str) -> list[Diagnostic]:
    """Enforce V2 install ownership and V5's single container transport boundary."""
    if not relpath.startswith(PRODUCT_PREFIX):
        return []
    module = relpath.removeprefix(PRODUCT_PREFIX)
    tree = ast.parse(source, filename=relpath)
    found = []
    if module not in INSTALL_MODULES:
        for line, literal in _command_literals(tree):
            if INSTALL_COMMAND.search(literal):
                found.append(
                    Diagnostic("PYQ300", relpath, line, "install outside allowlisted module")
                )
    if module.startswith(("subject/primitive/", "subject/workflow/")) and module != CALLS_MODULE:
        found.extend(_transport_diagnostics(tree, relpath))
    return found


def _transport_diagnostics(tree: ast.AST, relpath: str) -> list[Diagnostic]:
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in {"exec", "upload_file"}:
            continue
        receiver = node.func.value
        if isinstance(receiver, ast.Name) and receiver.id == "calls":
            continue
        msg = "container calls must use primitive/calls.py"
        found.append(Diagnostic("PYQ301", relpath, node.lineno, msg))
    return found


def source_problem(source: bytes, relpath: str) -> Diagnostic | None:
    """PYQ299 when maintained source is not readable UTF-8 Python, else None."""
    try:
        ast.parse(source.decode("utf-8"), filename=relpath)
    except UnicodeDecodeError as exc:
        line = source[: exc.start].count(b"\n") + 1
        problem = f"could not decode source: {exc.reason}"
    except SyntaxError as exc:
        line = exc.lineno or 1
        problem = f"could not parse source: {exc.msg}"
    except ValueError as exc:
        line = 1
        problem = f"could not parse source: {exc}"
    else:
        return None
    detail = " ".join(problem.split()).replace(";", ",")
    return Diagnostic("PYQ299", relpath, line, f"{detail}; restore readable UTF-8 Python")


def class_interface_diagnostics(repo_root: Path, paths: Sequence[Path]) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for path in paths:
        relpath = repo_relative_path(repo_root, path)
        raw = path.read_bytes()
        problem = source_problem(raw, relpath)
        if problem is not None:
            diagnostics.append(problem)
            continue
        source = raw.decode("utf-8")
        diagnostics.extend(class_interface_diagnostics_for_source(source, relpath))
        diagnostics.extend(execution_boundary_diagnostics_for_source(source, relpath))
        diagnostics.extend(scalability_diagnostics_for_source(source, relpath))
    return diagnostics


def _selected_paths(repo_root: Path, raw_paths: Sequence[str]) -> list[Path]:
    if not raw_paths:
        return discover_maintained_python_files(repo_root)
    prefixes = [repo_relative_path(repo_root, repo_root / raw) for raw in raw_paths]
    return [
        path
        for path in discover_maintained_python_files(repo_root)
        if any(
            prefix == "." or path_matches_prefix(repo_relative_path(repo_root, path), prefix)
            for prefix in prefixes
        )
    ]


def _filter_checks(checks: Sequence[str]) -> set[str]:
    requested = set(checks)
    return {"structure", "class-interface"} if "all" in requested else requested


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--check", action="append", choices=("all", "structure", "class-interface"), default=None
    )
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args(argv)

    repo_root = args.repo_root.absolute()
    paths = _selected_paths(repo_root, args.paths)
    checks = _filter_checks(args.check or ["all"])
    diagnostics: list[Diagnostic] = []
    if "structure" in checks:
        diagnostics.extend(structure_diagnostics(repo_root, paths))
        diagnostics.extend(_skill_directory_diagnostics(repo_root, args.paths))
    if "class-interface" in checks:
        diagnostics.extend(class_interface_diagnostics(repo_root, paths))
    if diagnostics:
        # Each finding is independently actionable, including a single unknown root.
        for diagnostic in sorted(diagnostics, key=lambda item: item.render()):
            print(diagnostic.render(), file=sys.stderr)
        return 1
    print(f"[python-quality] OK: {len(paths)} maintained Python files checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
