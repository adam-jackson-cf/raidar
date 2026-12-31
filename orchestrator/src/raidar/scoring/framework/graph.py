"""Deterministic iterative graph algorithms shared by built-in scorers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def utf8_bytes(value: str) -> bytes:
    """Encode ``value`` as UTF-8 bytes for canonical byte-order sorting."""
    return value.encode("utf-8")


class _Tarjan:
    """Iterative Tarjan over a successor map (no recursion limit on deep call chains)."""

    def __init__(self, edges: Mapping[str, Sequence[str]]) -> None:
        self.edges = edges
        self.index: dict[str, int] = {}
        self.low: dict[str, int] = {}
        self.stack: list[str] = []
        self.on_stack: set[str] = set()
        self.components: list[tuple[str, ...]] = []

    def visit(self, root: str) -> None:
        work = [(root, 0)]
        while work:
            node, position = work.pop()
            if position == 0:
                self.index[node] = self.low[node] = len(self.index)
                self.stack.append(node)
                self.on_stack.add(node)
            successors = self.edges.get(node, ())
            if position < len(successors):
                work.append((node, position + 1))
                self._follow(node, successors[position], work)
                continue
            if work:
                parent = work[-1][0]
                self.low[parent] = min(self.low[parent], self.low[node])
            if self.low[node] == self.index[node]:
                self._close(node)

    def _follow(self, node: str, target: str, work: list[tuple[str, int]]) -> None:
        if target not in self.index:
            work.append((target, 0))
        elif target in self.on_stack:
            self.low[node] = min(self.low[node], self.index[target])

    def _close(self, node: str) -> None:
        members = []
        while True:
            member = self.stack.pop()
            self.on_stack.discard(member)
            members.append(member)
            if member == node:
                break
        self.components.append(tuple(sorted(members, key=utf8_bytes)))


def strongly_connected_components(
    nodes: Sequence[str], edges: Mapping[str, Sequence[str]]
) -> list[tuple[str, ...]]:
    """Tarjan's SCCs; each component sorted in UTF-8 byte order."""
    tarjan = _Tarjan(edges)
    for root in nodes:
        if root not in tarjan.index:
            tarjan.visit(root)
    return tarjan.components
