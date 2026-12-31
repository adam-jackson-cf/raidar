"""Internal Python import graph, canonical import cycles (CQT) and cycle mass (Scout)."""

from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath

from raidar.contract.source_imports import _from_base
from raidar.scoring.framework.graph import strongly_connected_components
from raidar.scoring.sustainability.models import ImportGraphSummary


def detect_python_roots(paths: Sequence[str]) -> tuple[str, ...]:
    """Detect source roots: ``""`` plus parents of top-level packages (Scout rule)."""
    init_dirs = {
        PurePosixPath(path).parent.as_posix()
        for path in paths
        if PurePosixPath(path).name == "__init__.py"
    }
    roots: set[str] = {""}
    for directory in init_dirs:
        parent = PurePosixPath(directory).parent.as_posix()
        if parent == "." or directory == ".":
            continue
        if parent not in init_dirs:
            roots.add(parent)
    return tuple(sorted(roots))


def _strip_root(path: str, root: str) -> str | None:
    if not root:
        return path
    prefix = f"{root}/"
    return path.removeprefix(prefix) if path.startswith(prefix) else None


def _module_name_for_relpath(rel_path: str) -> str:
    parts = list(PurePosixPath(rel_path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    )


def _runtime_import_nodes(node: ast.AST) -> list[ast.Import | ast.ImportFrom]:
    """Collect runtime import statements, skipping ``if TYPE_CHECKING:`` bodies."""
    found: list[ast.Import | ast.ImportFrom] = []
    stack: list[ast.AST] = list(ast.iter_child_nodes(node))
    while stack:
        current = stack.pop()
        if isinstance(current, (ast.Import, ast.ImportFrom)):
            found.append(current)
            continue
        if isinstance(current, ast.If) and _is_type_checking_guard(current.test):
            stack.extend(current.orelse)
            continue
        stack.extend(ast.iter_child_nodes(current))
    return found


def _module_index(
    paths: Sequence[str], roots: Sequence[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Map canonical module name -> path, and path -> canonical module name."""
    module_to_path: dict[str, str] = {}
    path_to_module: dict[str, str] = {}
    ordered_roots = sorted(roots, key=len, reverse=True)
    for path in sorted(paths):
        canonical: str | None = None
        for root in ordered_roots:
            relative = _strip_root(path, root)
            if relative is None:
                continue
            name = _module_name_for_relpath(relative)
            if name:
                module_to_path.setdefault(name, path)
                if canonical is None:
                    canonical = name
        if canonical is not None:
            path_to_module[path] = canonical
    return module_to_path, path_to_module


def _match_from_aliases(
    base: str, aliases: Sequence[ast.alias], known_modules: Mapping[str, str]
) -> set[str]:
    resolved: set[str] = set()
    for alias in aliases:
        if alias.name == "*":
            continue
        candidate = f"{base}.{alias.name}" if base else alias.name
        if candidate in known_modules:
            resolved.add(candidate)
    if not resolved and base:
        found = _resolve_prefix(base, known_modules)
        if found is not None:
            resolved.add(found)
    return resolved


def _resolve_import_from(
    node: ast.ImportFrom,
    module_name: str,
    is_package: bool,
    known_modules: Mapping[str, str],
) -> set[str]:
    package = module_name if is_package else module_name.rpartition(".")[0]
    anchor_depth = len(package.split(".")) if package else 0
    ascend = node.level - 1
    if node.level > 0 and ascend > anchor_depth:
        base = ""
    elif node.level > 0 and ascend == anchor_depth:
        base = node.module or ""
    else:
        base = _from_base(node, package)
    return _match_from_aliases(base, node.names, known_modules)


def _resolve_prefix(dotted: str, known_modules: Mapping[str, str]) -> str | None:
    parts = dotted.split(".")
    for length in range(len(parts), 0, -1):
        candidate = ".".join(parts[:length])
        if candidate in known_modules:
            return candidate
    return None


def _edges_for_file(
    path: str,
    tree: ast.Module,
    path_to_module: Mapping[str, str],
    known_modules: Mapping[str, str],
) -> set[tuple[str, str]]:
    source = path_to_module.get(path)
    if not source:
        return set()
    is_package = PurePosixPath(path).name == "__init__.py"
    edges: set[tuple[str, str]] = set()
    for node in _runtime_import_nodes(tree):
        targets: set[str] = set()
        if isinstance(node, ast.Import):
            for alias in node.names:
                found = _resolve_prefix(alias.name, known_modules)
                if found is not None:
                    targets.add(found)
        else:
            targets = _resolve_import_from(node, source, is_package, known_modules)
        for target in targets:
            if target != source:
                edges.add((source, target))
    return edges


def _adjacency(edges: Sequence[tuple[str, str]]) -> dict[str, list[str]]:
    graph: dict[str, list[str]] = {}
    for src, dst in sorted(set(edges)):
        graph.setdefault(src, []).append(dst)
        graph.setdefault(dst, [])
    return graph


def _canonical_cycle(cycle: Sequence[str]) -> tuple[str, ...]:
    min_index = min(range(len(cycle)), key=lambda idx: cycle[idx])
    return tuple(cycle[min_index:]) + tuple(cycle[:min_index])


def _scc_cycles(
    scc_nodes: frozenset[str], graph: Mapping[str, Sequence[str]], seen: set[tuple[str, ...]]
) -> None:
    def dfs(node: str, path: list[str], on_stack: set[str]) -> None:
        for nxt in graph.get(node, ()):
            if nxt not in scc_nodes:
                continue
            if nxt in on_stack:
                seen.add(_canonical_cycle(path[path.index(nxt) :]))
            else:
                on_stack.add(nxt)
                dfs(nxt, [*path, nxt], on_stack)
                on_stack.remove(nxt)

    for start in sorted(scc_nodes):
        dfs(start, [start], {start})


def find_import_cycles(edges: Sequence[tuple[str, str]]) -> tuple[tuple[str, ...], ...]:
    """Find unique canonical elementary directed cycles (matching CQT ``_find_import_cycles``)."""
    graph = _adjacency(edges)
    sccs = strongly_connected_components(sorted(graph), graph)
    seen: set[tuple[str, ...]] = set()
    for component in sccs:
        if len(component) > 1:
            _scc_cycles(frozenset(component), graph, seen)
    return tuple(sorted(seen))


def analyze_imports(trees_by_path: Mapping[str, ast.Module]) -> ImportGraphSummary:
    """Build internal import graph and compute cycle count and Scout ``cycle_mass``."""
    paths = sorted(trees_by_path)
    roots = detect_python_roots(paths)
    known_modules, path_to_module = _module_index(paths, roots)
    edges_set: set[tuple[str, str]] = set()
    for path in paths:
        edges_set.update(_edges_for_file(path, trees_by_path[path], path_to_module, known_modules))
    edges = tuple(sorted(edges_set))
    nodes = sorted(set(path_to_module.values()))
    sccs = strongly_connected_components(nodes, _adjacency(edges))
    node_to_scc = {
        member: idx
        for idx, component in enumerate(sccs)
        if len(component) > 1
        for member in component
    }
    cycle_edges = sum(
        1 for src, dst in edges if src in node_to_scc and node_to_scc[src] == node_to_scc.get(dst)
    )
    internal_edges = len(edges)
    cycle_mass = (cycle_edges / internal_edges) if internal_edges > 0 else None
    cycles = find_import_cycles(edges)
    cycle_paths = tuple(sorted({known_modules[mod] for mod in node_to_scc}))
    return ImportGraphSummary(
        edges=edges,
        cycles=cycles,
        cycle_edges=cycle_edges,
        internal_edges=internal_edges,
        cycle_mass=cycle_mass,
        cycle_paths=cycle_paths,
    )
