"""Formula-parity tests for ``sustainability@1`` against Scout and CQT reference cases."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from raidar.scoring.framework.inventory import InventoryPolicy, build_inventory
from raidar.scoring.sustainability.crap import (
    DEFAULT_CRAP_THRESHOLD,
    compute_crap,
    function_coverage,
    summarize_crap,
)
from raidar.scoring.sustainability.duplication import (
    detect_clones,
    duplicated_lines,
    union_length,
)
from raidar.scoring.sustainability.imports import (
    analyze_imports,
    detect_python_roots,
    find_import_cycles,
)
from raidar.scoring.sustainability.models import ClonePair, CloneSpan, FunctionMetric
from raidar.scoring.sustainability.snapshot import (
    compute_complexity_burden,
    count_suppressions,
    cyclomatic_complexity,
    executable_lines,
    is_forwarding_wrapper,
    is_production_path,
    measure_snapshot,
)
from tests.scorer_support import write_files


def _scout_functions() -> list[FunctionMetric]:
    return [
        FunctionMetric("pkg/sub/a.py", "f1", 1, 1, 19, 16, 12, 0),
        FunctionMetric("pkg/sub/a.py", "f2", 20, 20, 25, 4, 2, 0),
        FunctionMetric("pkg/sub/c.py", "f3", 1, 1, 10, 9, 3, 0),
    ]


@pytest.mark.parametrize(
    ("cc", "cov", "expected"),
    [
        # Scout crap_test.go::TestCRAPFormula
        (12, 0.0, 156.0),
        (2, 0.5, 2.5),
        (3, 0.75, 3.140625),
        (6, 0.25, 21.1875),
        (10, 1.0, 10.0),
        (10, 0.0, 110.0),
        # CQT test_metrics_and_masking.py::test_crap_formula_matches_savoia_reference_table
        (10, 0.5, 22.5),
        (10, 0.8, 10.8),
        # Clamping out-of-range coverage values
        (5, -0.5, 30.0),
        (5, 1.5, 5.0),
    ],
)
def test_crap_formula_matches_scout_and_cqt_reference_tables(
    cc: int, cov: float, expected: float
) -> None:
    assert compute_crap(cc, cov) == expected


def test_scout_crap_signal_matches_hand_computed_fixture() -> None:
    a_fns = _scout_functions()[:2]
    c_fns = _scout_functions()[2:]
    coverage = {
        "pkg/sub/a.py": {1: 0, 2: 0, 3: 0, 4: 0, 20: 1, 21: 3, 22: 0, 23: 0},
        "pkg/sub/c.py": {1: 1, 2: 1, 3: 4, 4: 0},
    }

    dir_crap = summarize_crap(a_fns, coverage, threshold=DEFAULT_CRAP_THRESHOLD)
    assert dir_crap.crap_load == pytest.approx(156.0, abs=1e-12)
    assert dir_crap.max_crap == pytest.approx(156.0, abs=1e-12)
    assert dir_crap.prod_max_crap == pytest.approx(156.0, abs=1e-12)
    assert dir_crap.uncovered_cc == pytest.approx(13.0, abs=1e-12)
    assert dir_crap.total_cc == pytest.approx(14.0, abs=1e-12)
    assert dir_crap.uncovered_cc_mass == pytest.approx(13.0 / 14.0, abs=1e-12)
    assert dir_crap.n_crap_over_threshold == 1
    assert dir_crap.n_functions_with_coverage == 2
    assert dir_crap.n_functions_without_coverage_data == 0

    feature_crap = summarize_crap(c_fns, coverage, threshold=DEFAULT_CRAP_THRESHOLD)
    assert feature_crap.crap_load == pytest.approx(0.0, abs=1e-12)
    assert feature_crap.uncovered_cc == pytest.approx(0.75, abs=1e-12)
    assert feature_crap.total_cc == pytest.approx(3.0, abs=1e-12)
    assert feature_crap.n_crap_over_threshold == 0


def test_scout_crap_unmeasured_and_partial_coverage_never_impute_zero() -> None:
    a_fns = _scout_functions()[:2]

    no_scope = summarize_crap(a_fns, {"other/file.py": {1: 1}})
    assert no_scope.crap_load is None
    assert no_scope.max_crap is None
    assert no_scope.prod_max_crap is None
    assert no_scope.n_crap_over_threshold is None
    assert no_scope.uncovered_cc_mass is None
    assert no_scope.n_functions_with_coverage == 0
    assert no_scope.n_functions_without_coverage_data == 2

    partial = summarize_crap(a_fns, {"pkg/sub/a.py": {20: 1, 21: 1}})
    assert partial.crap_load == pytest.approx(0.0, abs=1e-12)
    assert partial.uncovered_cc == pytest.approx(0.0, abs=1e-12)
    assert partial.total_cc == pytest.approx(2.0, abs=1e-12)
    assert partial.n_functions_with_coverage == 1
    assert partial.n_functions_without_coverage_data == 1

    # Nested spans excluded from outer function coverage.
    assert function_coverage({1: 1, 2: 0, 3: 0, 4: 1}, 1, 4, excluded_spans=((2, 3),)) == 1.0
    assert function_coverage({2: 1, 3: 0}, 1, 4, excluded_spans=((2, 3),)) is None


def test_scout_complexity_burden_and_density_match_hand_computed_fixture() -> None:
    file_nlocs = {"pkg/sub/a.py": 20, "pkg/sub/small.py": 9}
    functions = [
        FunctionMetric("pkg/sub/a.py", "f1", 1, 1, 19, 16, 12, 0),
        FunctionMetric("pkg/sub/a.py", "f2", 20, 20, 25, 4, 2, 0),
        FunctionMetric("pkg/sub/small.py", "tiny", 1, 1, 9, 9, 20, 0),
        FunctionMetric("pkg/sub/a.py", "scratch_fn", 30, 30, 40, 10, 25, 0, is_scratch=True),
    ]
    burden = compute_complexity_burden(file_nlocs, functions)
    assert burden.eligible_file_count == 1
    assert burden.high_weight == pytest.approx(48.0, abs=1e-12)
    assert burden.total_weight == pytest.approx(52.0, abs=1e-12)
    assert burden.complex_burden == pytest.approx(48.0 / 52.0, abs=1e-12)
    assert burden.burden_density == pytest.approx(2.4, abs=1e-12)

    low_cc = compute_complexity_burden(
        {"pkg/sub/c.py": 30}, [FunctionMetric("pkg/sub/c.py", "f3", 1, 1, 10, 9, 3, 0)]
    )
    assert low_cc.complex_burden == 0.0
    assert low_cc.burden_density == 0.0

    below_floor = compute_complexity_burden({"small.py": 9}, [])
    assert below_floor.complex_burden is None
    assert below_floor.burden_density is None

    no_functions = compute_complexity_burden({"data_only.py": 15}, [])
    assert no_functions.complex_burden is None
    assert no_functions.burden_density == 0.0


def test_scout_duplication_unions_spans_and_clips_boundaries() -> None:
    clones = [
        ClonePair(CloneSpan("pkg/sub/a.py", 10, 29), CloneSpan("pkg/sub/c.py", 1, 20)),
        ClonePair(CloneSpan("pkg/sub/a.py", 25, 34), CloneSpan("pkg/sub/c.py", 40, 49)),
    ]
    a_dup = duplicated_lines({"pkg/sub/a.py": 100}, clones)
    assert a_dup.duplicated_lines == 25
    assert a_dup.total_lines == 100
    assert a_dup.dup_pct == pytest.approx(0.25, abs=1e-12)

    c_dup = duplicated_lines({"pkg/sub/c.py": 50}, clones)
    assert c_dup.duplicated_lines == 30
    assert c_dup.total_lines == 50
    assert c_dup.dup_pct == pytest.approx(0.60, abs=1e-12)

    merged = duplicated_lines({"pkg/sub/a.py": 100, "pkg/sub/c.py": 50}, clones)
    assert merged.duplicated_lines == 55
    assert merged.total_lines == 150
    assert merged.dup_pct == pytest.approx(55.0 / 150.0, abs=1e-12)

    # Disjoint + nested + empty intervals and boundary clipping.
    assert union_length([]) == 0
    assert union_length([(1, 5), (2, 3), (7, 9)]) == 8
    clipped = duplicated_lines(
        {"a.py": 10},
        [
            ClonePair(CloneSpan("a.py", 8, 25), CloneSpan("a.py", 12, 20)),
            ClonePair(CloneSpan("a.py", 1, 5), CloneSpan("a.py", 2, 3)),
            ClonePair(CloneSpan("a.py", 1, 2), CloneSpan("a.py", 7, 7)),
        ],
    )
    assert clipped.duplicated_lines == 9
    assert duplicated_lines({}, clones).dup_pct is None


def test_ast_clone_detection_finds_maximal_repeated_blocks() -> None:
    block = (
        "    a = x + 1\n"
        "    b = a * 2\n"
        "    c = b - 3\n"
        "    d = c + 4\n"
        "    e = d * 5\n"
        "    f = e - 6\n"
        "    return f\n"
    )
    overlapping_src = "def repeat(x):\n" + "    v = x + 1\n" * 7 + "    return v\n"
    sub_block = (
        "    m1 = x + 10\n"
        "    m2 = m1 + 11\n"
        "    m3 = m2 + 12\n"
        "    m4 = m3 + 13\n"
        "    m5 = m4 + 14\n"
        "    m6 = m5 + 15\n"
    )
    trees = {
        "a.py": ast.parse(f"def one(x):\n    y = 0\n{block}"),
        "b.py": ast.parse(f"def two(x):\n    z = 9\n{block}"),
        "c.py": ast.parse(f"def three(x):\n    y = 0\n{block}"),
        "d.py": ast.parse(overlapping_src),
        "e.py": ast.parse(f"def five(x):\n    p = 0\n{sub_block}    return m6\n"),
        "f.py": ast.parse(f"def six(x):\n    p = 0\n{sub_block}    return m6 + 1\n"),
        "g.py": ast.parse(f"def seven(x):\n    q = 1\n{sub_block}    return m6\n"),
    }
    pairs = detect_clones(trees)
    assert len(pairs) >= 1
    summary = duplicated_lines(
        {"a.py": 10, "b.py": 10, "c.py": 10, "d.py": 10, "e.py": 10, "f.py": 10, "g.py": 10},
        pairs,
    )
    assert summary.dup_pct is not None
    assert {span.path for span in summary.clone_spans} == {
        "a.py",
        "b.py",
        "c.py",
        "e.py",
        "f.py",
        "g.py",
    }
    assert summary.dup_pct > 0.6


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("fastapi/applications.py", True),
        ("pkg/x.go", True),
        ("tests/test_x.py", False),
        ("pkg/x_test.go", False),
        ("docs_src/a.py", False),
        ("vendor/x/y.go", False),
        ("web/types.d.ts", False),
        ("web/x.spec.ts", False),
        ("web/x.test.ts", False),
        ("gen/pb/x.pb.go", False),
        (".github/s.py", False),
        ("node_modules/a/b.js", False),
        ("pkg/generated/x.go", False),
        ("src/test/a.py", False),
        ("", False),
    ],
)
def test_scout_is_production_path_matches_eligibility_rules(path: str, expected: bool) -> None:
    assert is_production_path(path) is expected


def test_import_graph_cycles_cycle_mass_type_checking_and_roots() -> None:
    assert detect_python_roots(["src/pkg/__init__.py", "src/pkg/sub/__init__.py", "a.py"]) == (
        "",
        "src",
    )
    assert detect_python_roots(["__init__.py", "top/__init__.py"]) == ("",)

    trees = {
        "__init__.py": ast.parse("import top\n"),
        "top.py": ast.parse("import pkg.a\n"),
        "src/pkg/__init__.py": ast.parse("from . import a\n"),
        "src/pkg/a.py": ast.parse("from . import b\nfrom pkg import c\nimport pkg.a\n"),
        "src/pkg/b.py": ast.parse(
            "import typing\nfrom . import a\nif typing.TYPE_CHECKING:\n    import pkg.d\n"
        ),
        "src/pkg/c.py": ast.parse(
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    from . import a\n"
            "else:\n"
            "    from . import d\n"
        ),
        "src/pkg/d.py": ast.parse("from ...nonexistent import missing\n"),
    }
    report = analyze_imports(trees)
    assert report.cycles == (("pkg.a", "pkg.b"),)
    assert report.cycle_edges == 2
    assert report.internal_edges == 6
    assert report.cycle_mass == pytest.approx(2.0 / 6.0, abs=1e-12)
    assert report.cycle_paths == ("src/pkg/a.py", "src/pkg/b.py")

    # Star import resolves to package __init__.py; diamond DAG exercises cross-edges.
    diamond = analyze_imports(
        {
            "pkg/__init__.py": ast.parse("X = 1\n"),
            "pkg/a.py": ast.parse("from . import b, c\nfrom . import *\n"),
            "pkg/b.py": ast.parse("from . import d\n"),
            "pkg/c.py": ast.parse("from . import d\n"),
            "pkg/d.py": ast.parse("import os\n"),
        }
    )
    assert diamond.cycles == ()
    assert diamond.cycle_mass == 0.0

    no_edges = analyze_imports({"solo.py": ast.parse("x = 1\n")})
    assert no_edges.cycles == ()
    assert no_edges.cycle_mass is None

    # Relative import ascending exactly to the source root resolves top-level modules.
    root_level = analyze_imports(
        {
            "top.py": ast.parse("x = 1\n"),
            "pkg/__init__.py": ast.parse(""),
            "pkg/d.py": ast.parse("from .. import top\n"),
        }
    )
    assert root_level.edges == (("pkg.d", "top"),)

    # Elementary cycles inside a 3-node SCC.
    assert find_import_cycles([("a", "b"), ("b", "c"), ("c", "a")]) == (("a", "b", "c"),)


def test_cqt_snapshot_anti_gaming_cycles_and_branchy_cc(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "tiny.py": "def a():\n    return 1\n",
            "cyclic_a.py": (
                "import cyclic_b\n\n"
                "def branchy(x, y):\n"
                "    if x and y:\n"
                "        for i in [v for v in range(x) if v > 0]:\n"
                "            match i:\n"
                "                case 1:\n"
                "                    return eval('1')  # noqa: S307\n"
                "                case _:\n"
                "                    pass\n"
                "    return 0\n"
            ),
            "cyclic_b.py": (
                "from cyclic_a import branchy\n\n"
                "class Helper:\n"
                "    def run(self, n):\n"
                "        def inner(v):\n"
                "            return v + 1 if v > 0 else 0\n"
                "        return branchy(inner(n), True)\n"
            ),
            "broken.py": "def bad(:\n",
            "gen/auto.py": "def gen_fn():\n    return 1\n",
            "pkg/__init__.py": "X = 1\n",
        },
    )
    inventory = build_inventory(tmp_path, InventoryPolicy(generated_globs=("gen/*.py",)))
    snap = measure_snapshot(
        tmp_path,
        inventory,
        line_hits={"cyclic_a.py": {4: 1, 5: 1, 6: 0, 8: 0, 10: 0, 11: 0}},
    )
    assert "broken.py" in snap.skipped_files
    assert "tiny.py" in snap.anti_gaming.tiny_files
    assert "pkg/__init__.py" not in snap.anti_gaming.tiny_files
    assert len(snap.anti_gaming.hard_suppressions) == 1
    assert len(snap.anti_gaming.diagnostic_suppressions) == 0
    assert any(call.name == "eval" for call in snap.anti_gaming.dynamic_calls)
    assert snap.imports.cycles == (("cyclic_a", "cyclic_b"),)
    branchy = next(fn for fn in snap.functions if fn.qualname == "branchy")
    assert branchy.cyclomatic_complexity == 7
    assert snap.prod_max_cc == 7
    assert snap.crap is not None
    assert snap.crap.max_crap == pytest.approx(compute_crap(7, 2.0 / 6.0), abs=1e-9)


def test_cqt_separates_prod_metrics_from_scratch_files_and_counts_hotspots(
    tmp_path: Path,
) -> None:
    def branchy_fn(name: str, extra_ifs: int) -> str:
        lines = [f"def {name}(x: int) -> int:"]
        for index in range(extra_ifs):
            lines.append(f"    if x == {index}:")
            lines.append(f"        return {index}")
        lines.append("    return -1")
        return "\n".join(lines) + "\n"

    write_files(
        tmp_path,
        {
            "app.py": (
                branchy_fn("cc10", 9)
                + "\n"
                + branchy_fn("cc12", 11)
                + "\n"
                + branchy_fn("cc16", 15)
                + "\n"
                + branchy_fn("cc20", 19)
            ),
            "test_comprehensive.py": branchy_fn("huge_scratch", 25),
            "tests/test_suite.py": branchy_fn("suite_test", 30),
        },
    )
    inventory = build_inventory(tmp_path, InventoryPolicy())
    snap = measure_snapshot(tmp_path, inventory)
    assert snap.scratch_files == ("test_comprehensive.py",)
    assert snap.prod_max_cc == 20
    assert snap.excess_cc_sum_10 == 2 + 6 + 10
    assert snap.excess_cc_sum_15 == 1 + 5
    assert snap.hotspot_count_15 == 2


def test_suppressions_forwarding_wrappers_and_executable_lines_edge_cases() -> None:
    no_cover_tag = "pragma" + ": no cover"
    text = (
        'STRING_NOT_COMMENT = "# noqa: E501 # type: ignore"\n'
        "x = 1  # noqa: F401\n"
        "y = 2  # pylint: disable=invalid-name\n"
        f"z = 3  # {no_cover_tag}\n"
        "w = 4  # lizard nocover\n"
        "t = 5  # type: ignore[assignment]\n"
    )
    hard, diag = count_suppressions("a.py", text)
    assert [hit.line for hit in hard] == [2, 3, 4, 5]
    assert [hit.line for hit in diag] == [6]

    # TokenError fallback on unclosed multiline string still counts comments.
    broken_hard, broken_diag = count_suppressions(
        "b.py", '"""unclosed\n# noqa: F401\n# type: ignore\n'
    )
    assert len(broken_hard) == 1
    assert len(broken_diag) == 1

    wrapper_src = (
        "class C:\n"
        "    def wrap(self, a, *args, b=1, **kwargs):\n"
        '        """Doc."""\n'
        "        return target(a, *args, b=b, **kwargs)\n"
        "    def __call__(self, a):\n"
        "        return target(a)\n"
        "    @property\n"
        "    def prop(self):\n"
        "        return target()\n"
        "    @pkg.overload\n"
        "    def over(self, a):\n"
        "        return target(a)\n"
        "    @dec()\n"
        "    def custom_dec(self, a):\n"
        "        return target(a)\n"
        "def not_wrapper_const(a):\n"
        "    return target(a, 1)\n"
        "def not_wrapper_kw_const(a):\n"
        "    return target(k=1)\n"
        "def not_wrapper_no_params():\n"
        "    return target()\n"
        "def not_wrapper_no_call(a):\n"
        "    return a\n"
        "def not_wrapper_branch(a):\n"
        "    return target(a) if a else 0\n"
    )
    tree = ast.parse(wrapper_src)
    results: dict[str, bool] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            results[node.name] = is_forwarding_wrapper(node, cyclomatic_complexity(node))
    assert results["wrap"] is True
    assert results["custom_dec"] is True
    assert results["__call__"] is False
    assert results["prop"] is False
    assert results["over"] is False
    assert results["not_wrapper_const"] is False
    assert results["not_wrapper_kw_const"] is False
    assert results["not_wrapper_no_params"] is False
    assert results["not_wrapper_no_call"] is False
    assert results["not_wrapper_branch"] is False

    exec_tree = ast.parse(
        '"""Module doc."""\n'
        "from typing import TYPE_CHECKING\n"
        "import typing\n"
        "if TYPE_CHECKING:\n"
        "    import foo\n"
        "if typing.TYPE_CHECKING:\n"
        "    import bar\n"
        "def fn(x):\n"
        '    """Fn doc."""\n'
        "    try:\n"
        "        return x + 1\n"
        "    except ValueError:\n"
        "        return 0\n"
    )
    lines = executable_lines(exec_tree)
    assert 1 not in lines
    assert 5 not in lines
    assert 7 not in lines
    assert 9 not in lines
    assert {2, 3, 8, 10, 11, 12, 13} <= lines
