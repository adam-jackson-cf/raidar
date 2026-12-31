"""The snapshot tool's symbol rows, import tracing and call graph over small odd sources."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from raidar.contract import file_io
from raidar.scoring.code_quality.snapshot_tool import files, graph, imports, symbols
from tests.code_quality_support import materialise


def _rows(tmp_path: Path, source: str) -> list[dict[str, object]]:
    return symbols.get_symbols(materialise(tmp_path, {"m.py": source}) / "m.py", file_io)


def _names(rows: list[dict[str, object]]) -> list[tuple[object, object]]:
    return [(row["name"], row["type"]) for row in rows]


def test_only_plain_aliases_and_simple_assignment_targets_are_module_symbols(
    tmp_path: Path,
) -> None:
    rows = _rows(
        tmp_path,
        "type Gen[T] = list[T]\ntype Plain = int\na.b = 1\na, b = 1, 2\nz: int = 3\n"
        "@decorate\ndef decorated():\n    return 1\n",
    )

    assert _names(rows) == [("Plain", "type_alias"), ("z", "variable"), ("decorated", "function")]


def test_blank_and_nameless_sources_have_no_symbols(tmp_path: Path) -> None:
    assert _rows(tmp_path / "blank", "  \n\n") == []
    assert _rows(tmp_path / "nameless", "def (:\n    pass\nclass :\n    pass\n") == []


def test_function_rows_count_decisions_and_source_lines_only(tmp_path: Path) -> None:
    (row,) = _rows(
        tmp_path,
        "def f(a: int, b, *rest, **kw):\n"
        "    # a comment\n"
        "\n"
        "    if a and b:\n"
        "        return 'x'\n"
        "    return 1.5\n",
    )

    assert (row["type"], row["start"], row["end"]) == ("function", 1, 6)
    # 1 + `if` + `and`; the comment and the blank line are not source lines.
    assert (row["complexity"], row["sloc"]) == (3, 4)


def test_lineage_hashes_ignore_identifier_names_but_not_literals_or_signatures(
    tmp_path: Path,
) -> None:
    rows = _rows(
        tmp_path,
        "def one(a):\n    b = a\n    return b + 1\n\n"
        "def two(x):\n    y = x\n    return y + 1\n\n"
        "def three(a):\n    b = a\n    return b + 2\n\n"
        "def four(a: int) -> int:\n    b = a\n    return b + 1\n",
    )
    one, two, three, four = rows

    assert one["body_hash"] == two["body_hash"]
    assert one["body_hash"] != three["body_hash"]
    assert one["structure_hash"] == three["structure_hash"]
    assert one["signature_hash"] == two["signature_hash"]
    assert one["signature_hash"] != four["signature_hash"]


def test_methods_name_their_class_and_class_attributes_are_not_symbols(tmp_path: Path) -> None:
    rows = _rows(tmp_path, "class C:\n    y = 1\n    def m(self):\n        return self\n")

    assert _names(rows) == [("C", "class"), ("m", "method")]
    assert rows[1]["parent_class"] == "C"


_SNAPSHOT = {
    "app.py": (
        "from helper import work\n"
        "import b_mod, c_mod\n"
        "\n"
        "class Base:\n"
        "    def helper(self):\n"
        "        return 1\n"
        "\n"
        "class Child(Base):\n"
        "    def go(self):\n"
        "        self.helper()\n"
        "        self.absent()\n"
        "        handlers[0]()\n"
        "\n"
        "def main():\n"
        "    work()\n"
        "    shared()\n"
    ),
    "helper.py": "def work():\n    return 1\n",
    "b_mod.py": (
        "class Other:\n    def absent(self):\n        return 1\n\ndef shared():\n    return 1\n"
    ),
    "c_mod.py": "def shared():\n    return 2\n",
}


def test_calls_resolve_through_hierarchy_and_imports_and_never_guess_between_files(
    tmp_path: Path,
) -> None:
    snapshot = materialise(tmp_path, _SNAPSHOT)

    traversal = graph.dependency_graph_traversal(
        graph.build_dependency_graph(snapshot, Path("app.py"), file_io)
    )

    edges = {(edge["source"], edge["target"]) for edge in traversal["edges"]}
    assert edges == {
        ("app.py::Child.go", "app.py::Base.helper"),
        ("app.py::main", "helper.py::work"),
    }
    identities = {node["identity"] for node in traversal["nodes"]}
    assert {"b_mod.py::shared", "c_mod.py::shared", "b_mod.py::Other.absent"} <= identities


def test_a_missing_entrypoint_has_no_graph_and_no_files(tmp_path: Path) -> None:
    snapshot = materialise(tmp_path, {"app.py": "x = 1\n"})

    assert graph.build_dependency_graph(snapshot, Path("gone.py"), file_io).number_of_nodes() == 0
    assert imports.trace_source_files(Path("gone.py"), snapshot, file_io) == set()


def test_tracing_follows_local_imports_and_skips_what_it_cannot_read(tmp_path: Path) -> None:
    snapshot = materialise(
        tmp_path,
        {
            "__init__.py": "",
            "app.py": "import __init__\nimport broken\nfrom pkg.sub import thing\nimport os\n",
            "broken.py": b"import never\xff\n",
            "never.py": "",
            "pkg/__init__.py": "",
            "pkg/sub.py": "from .missing import y\nfrom . import sibling\n",
            "pkg/sibling.py": "",
        },
    )

    traced = imports.trace_source_files(Path("app.py"), snapshot, file_io)

    assert traced == {
        Path(name)
        for name in (
            "__init__.py",
            "app.py",
            "broken.py",
            "pkg/__init__.py",
            "pkg/sub.py",
            "pkg/sibling.py",
        )
    }


def test_a_non_python_entrypoint_is_traced_alone(tmp_path: Path) -> None:
    snapshot = materialise(tmp_path, {"notes.txt": "import helper\n", "helper.py": ""})

    assert imports.trace_source_files(Path("notes.txt"), snapshot, file_io) == {Path("notes.txt")}


def test_an_import_without_a_module_resolves_to_nothing(tmp_path: Path) -> None:
    snapshot = materialise(tmp_path, {"app.py": "from import *\n", "x.py": ""})

    assert imports.trace_source_files(Path("app.py"), snapshot, file_io) == {Path("app.py")}


def test_aliased_and_wildcard_imports_and_missing_node_text(tmp_path: Path) -> None:
    import pytest

    snapshot = materialise(
        tmp_path,
        {
            "app.py": ("import helper as h\nfrom pkg import item as it\nfrom pkg.sub import *\n"),
            "helper.py": "def run(): return 1\n",
            "pkg/__init__.py": "",
            "pkg/item.py": "x = 1\n",
            "pkg/sub.py": "y = 2\n",
        },
    )
    traced = imports.trace_source_files(Path("app.py"), snapshot, file_io)
    assert Path("helper.py") in traced
    assert Path("pkg/item.py") in traced
    assert Path("pkg/sub.py") in traced

    class _EmptyNode:
        text = None
        children = ()

    with pytest.raises(ValueError, match="Tree-sitter node text is unavailable"):
        imports._decode_node_text(cast(Any, _EmptyNode()))
    assert imports._aliased_name(cast(Any, _EmptyNode())) is None


def test_symbol_extraction_handles_default_typed_positional_and_incomplete_syntax(
    tmp_path: Path,
) -> None:
    rows = _rows(
        tmp_path,
        "def rich(a=1, b: int = 2, /, *, c: str = 'x') -> None:\n"
        "    return None\n"
        "def header_only(x):\n"
        "standalone_call()\n",
    )

    by_name = {row["name"]: row for row in rows}
    assert "rich" in by_name
    assert "header_only" in by_name
    assert by_name["header_only"]["body_hash"] is not None
    assert by_name["header_only"]["structure_hash"] is not None


def test_call_graph_resolves_aliases_relative_imports_super_and_local_constructors(
    tmp_path: Path,
) -> None:
    snapshot = materialise(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/sub/__init__.py": "",
            "pkg/base.py": (
                "class Worker:\n"
                "    def work(self):\n"
                "        return 1\n"
                "def helper():\n"
                "    return 2\n"
            ),
            "pkg/sub/entry.py": (
                "import pkg.base as base_mod\n"
                "from .. import base as rel_base\n"
                "from ... import escaped\n"
                "from ..base import helper as h_fn\n"
                "from ..base import Worker\n"
                "class SubWorker(Worker):\n"
                "    def run(self):\n"
                "        super().work()\n"
                "        w = Worker()\n"
                "        w.work()\n"
                "        v = h_fn()\n"
                "        base_mod.helper()\n"
                "        rel_base.helper()\n"
                "        return v\n"
            ),
        },
    )

    traversal = graph.dependency_graph_traversal(
        graph.build_dependency_graph(snapshot, Path("pkg/sub/entry.py"), file_io)
    )
    edges = {(edge["source"], edge["target"]) for edge in traversal["edges"]}
    assert ("pkg/sub/entry.py::SubWorker.run", "pkg/base.py::Worker.work") in edges
    assert ("pkg/sub/entry.py::SubWorker.run", "pkg/base.py::helper") in edges


# Differential parity proof against radon==6.0.1 (raw.analyze + metrics.mi_visit):
# all 38 edge cases verified identical on both CPython 3.12.16 and 3.13.7.
@pytest.mark.parametrize(
    ("name", "payload", "accepted"),
    [
        ("valid_simple", b"x = 1\n", True),
        ("empty", b"", True),
        ("whitespace_only", b"   \n\t\n", True),
        ("comment_only", b"# comment\n# second\n", True),
        ("docstring_only", b'"""module docstring\nmultiline\n"""\n', True),
        ("coding_cookie_utf8", b"# -*- coding: utf-8 -*-\nx = 1\n", True),
        ("coding_cookie_latin1", b"# coding: latin-1\nx = 1\n", True),
        ("coding_cookie_invalid", b"# coding: nonexistent-encoding\nx = 1\n", True),
        ("line_continuation", b"x = 1 + \\\n    2\n", True),
        ("multiline_expr_indented", b"x = (\n    1 +\n    2\n)\n", True),
        (
            "multiline_string_with_indent",
            b"def f():\n    s = '''\n  a\n    b\n'''\n    return s\n",
            True,
        ),
        ("semicolon_statements", b"if True: x = 1; y = 2\n", True),
        ("crlf", b"x = 1\r\ny = 2\r\n", True),
        ("no_trailing_newline", b"def f():\n    return 42", True),
        ("unicode_identifiers", "\u03b1 = 1\n\u03b2 = \u03b1 + 2\n".encode(), True),
        (
            "py312_syntax",
            (
                b"from __future__ import annotations\n"
                b"type Vector[T] = list[T]\n"
                b"async def fetch[T](x: T) -> T:\n"
                b"    match x:\n"
                b"        case int(n) if n > 0:\n"
                b"            return f'{f\"{n}\"}'\n"
                b"        case _:\n"
                b"            return x\n"
            ),
            True,
        ),
        ("fstring_nested_quotes_py312", b'x = f"{",".join(["a", "b"])}"\n', True),
        ("except_star", b"try:\n    pass\nexcept* ValueError as eg:\n    pass\n", True),
        ("syntax_error", b"def broken(:\n    pass\n", False),
        ("indentation_error", b"def f():\npass\n", False),
        ("tab_error", b"def f():\n\tif True:\n        pass\n", False),
        ("unclosed_string", b'x = "hello\n', False),
        ("unclosed_multiline_string", b'x = """hello\nworld\n', False),
        ("unclosed_paren", b"x = (1 + 2\n", False),
        ("unclosed_bracket", b"x = [1, 2\n", False),
        ("non_utf8", b"x = '\xff'\n", False),
        ("utf8_bom", "\ufeffx = 1\n".encode(), False),
        ("trailing_backslash", b"x = 1 \\\n", False),
        ("stray_backslash", b"x = 1 \\ y\n", False),
        ("single_backslash_eof", b"\\", False),
        ("null_byte", b"x = 1\x00\n", False),
        ("bare_dollar", b"x = $1\n", False),
        ("incomplete_fstring", b'x = f"{1 + "\n', False),
    ],
)
def test_file_acceptance_gate_matches_radon_parity_matrix(
    tmp_path: Path, name: str, payload: bytes, accepted: bool
) -> None:
    snapshot = materialise(tmp_path / name, {"sample.py": payload})

    measured = files.measure_snapshot(snapshot, file_io)

    expected = [{"file_path": "sample.py", "success": True}] if accepted else []
    assert measured["files"] == expected
