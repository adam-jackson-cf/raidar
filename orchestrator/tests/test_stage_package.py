"""Stage packages: strict manifest, tree digest, safe loading and typed param overrides."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from raidar.subject import stages
from raidar.subject.package.registry import load_stage_package
from raidar_contract.package import StagePackageError
from raidar_contract.package.manifest import ParamScalar
from raidar_contract.references import Release, ReleaseError
from raidar_contract.workflow import PackageWorkflowDefinition
from tests.package_support import fixture_package, write_package


def _note_state(tmp_path: Path) -> Path:
    return fixture_package("note-state", tmp_path)


def test_same_bytes_same_digest_and_location_is_not_identity(tmp_path: Path) -> None:
    first = load_stage_package(fixture_package("note-state", tmp_path / "a"))
    second = load_stage_package(fixture_package("note-state", tmp_path / "b"))
    assert first.digest == second.digest


def test_byte_exec_and_ignored_changes(tmp_path: Path) -> None:
    root = _note_state(tmp_path)
    base = load_stage_package(root).digest
    (root / "fixtures" / "done" / "state" / "note.md").write_text("changed fixture\n")
    (root / ".DS_Store").write_bytes(b"x")
    (root / "tool" / "src" / "__pycache__").mkdir()
    (root / "tool" / "src" / "__pycache__" / "x.pyc").write_bytes(b"x")
    assert load_stage_package(root).digest == base
    path = root / "instructions.md"
    original = path.read_bytes()
    path.write_bytes(original + b" ")
    changed = load_stage_package(root).digest
    assert changed != base
    path.write_bytes(original)
    path.chmod(0o755)
    assert load_stage_package(root).digest not in {base, changed}


def test_fixture_tree_symlinks_and_specials_are_refused(tmp_path: Path) -> None:
    root = _note_state(tmp_path)
    (root / "fixtures" / "done" / "state" / "link").symlink_to("/etc/passwd")
    with pytest.raises(StagePackageError, match="symlink"):
        load_stage_package(root)


def test_special_files_are_refused(tmp_path: Path) -> None:
    root = _note_state(tmp_path)
    os.mkfifo(root / "tool" / "pipe")
    with pytest.raises(StagePackageError, match="special"):
        load_stage_package(root)


def test_symlinked_package_and_fixtures_are_refused(tmp_path: Path) -> None:
    real = _note_state(tmp_path / "real")
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(StagePackageError):
        load_stage_package(link)
    (real / "fixtures").rename(tmp_path / "moved")
    (real / "fixtures").symlink_to(tmp_path / "moved")
    with pytest.raises(StagePackageError, match="symlink"):
        load_stage_package(real)


def test_authored_code_is_never_imported_by_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "authored-import"
    monkeypatch.setenv("RAIDAR_IMPORT_MARKER", str(marker))
    load_stage_package(fixture_package("marker-tool", tmp_path))
    assert not marker.exists()


@pytest.mark.parametrize(
    "source",
    [
        "import raidar\n",
        "import raidar.contract.canonical as c\n",
        "from raidar.subject import x\n",
        "__import__('raidar')\n",
        "import importlib\nimportlib.import_module('raidar.x')\n",
    ],
)
def test_authored_raidar_imports_are_refused(tmp_path: Path, source: str) -> None:
    root = _note_state(tmp_path)
    (root / "tool" / "src" / "note_state" / "evil.py").write_text(source)
    with pytest.raises(StagePackageError, match="raidar"):
        load_stage_package(root)


def test_authored_syntax_error_is_refused(tmp_path: Path) -> None:
    root = _note_state(tmp_path)
    (root / "tool" / "src" / "note_state" / "bad.py").write_text("def (\n")
    with pytest.raises(StagePackageError, match="Python"):
        load_stage_package(root)


def _tool_manifest() -> dict[str, Any]:
    return {"tool": {"project": "tool", "commands": {"x": ["x"]}}}


@pytest.mark.parametrize(
    "pyproject",
    [
        '[project]\nname="x"\nversion="0"\n[build-system]\nrequires=["hatchling"]\n',
        '[project]\nname="x"\nversion="0"\n[tool.uv]\npackage=true\n',
        '[project]\nname="x"\nversion="0"\ndependencies=["a @ https://h/a.whl"]\n',
        "not = [toml",
    ],
)
def test_tool_project_must_be_dependency_only(tmp_path: Path, pyproject: str) -> None:
    root = write_package(tmp_path, _tool_manifest(), {"tool/pyproject.toml": pyproject})
    with pytest.raises(StagePackageError):
        load_stage_package(root)


def test_tool_files_need_manifest_tool_and_pyproject(tmp_path: Path) -> None:
    with pytest.raises(StagePackageError, match="manifest tool"):
        load_stage_package(write_package(tmp_path / "a", None, {"tool/x.py": "x = 1\n"}))
    with pytest.raises(StagePackageError, match="pyproject"):
        load_stage_package(write_package(tmp_path / "b", _tool_manifest()))


def test_required_files_name_and_skills(tmp_path: Path) -> None:
    with pytest.raises(StagePackageError, match="prompt.md"):
        load_stage_package(write_package(tmp_path / "a", prompt=None))
    renamed = write_package(tmp_path / "b")
    renamed = renamed.rename(renamed.with_name("other"))
    with pytest.raises(StagePackageError, match="match"):
        load_stage_package(renamed)
    with pytest.raises(StagePackageError, match="SKILL.md"):
        load_stage_package(write_package(tmp_path / "c", {"skills": ["lint"]}))
    (tmp_path / "d").mkdir()
    with pytest.raises(StagePackageError, match="stage.yaml"):
        load_stage_package(tmp_path / "d")
    with pytest.raises(StagePackageError, match="UTF-8"):
        load_stage_package(write_package(tmp_path / "e", prompt=None, files={"prompt.md": b"\xff"}))


@pytest.mark.parametrize(
    "extra",
    [
        {"surprise": 1},
        {"contract": "stage/2"},
        {"name": "Bad_Name"},
        {"summary": ""},
        {"requires": {"setup": "setup"}},
        {"setup": {"run": ["x"]}},
        {"requires": {"s": "setup/1"}, "setup": {"run": []}},
        {"requires": {"s": "setup/1"}, "setup": {"run": ["x"], "timeout_s": 301}},
        {"requires": {"s": "setup/1"}, "setup": {"run": ["x"], "timeout_s": "60"}},
        {"requires": {"s": "setup/1"}, "setup": {"run": ["x"], "extra": 1}},
        {"requires": {"g": "gate/1"}, "gate": [{"name": "a"}]},
        {"requires": {"g": "gate/1"}, "gate": [{"name": "a", "run": ["x"], "kind": "lint"}]},
        {"requires": {"g": "gate/1"}, "gate": [{"name": "a", "run": ["x"]}] * 2},
        {"requires": {"g": "gate/1"}, "gate": [{"name": "a", "run": ["x"], "watch": "/tmp/a"}]},
        {"requires": {"s": "stop/1"}, "on_stop": {"run": ["x"], "max_rounds": 6}},
        {"requires": {"o": "outputs/1"}, "outputs": {"n": {"path": "/app/solution.py"}}},
        {"requires": {"o": "outputs/1"}, "outputs": {"n": {"path": "/app/.raidar/../x"}}},
        {"requires": {"o": "outputs/1"}, "outputs": {"n": {"path": "/app/.raidar/x", "k": 1}}},
        {
            "requires": {"o": "outputs/1"},
            "outputs": {"n": {"path": "/app/.raidar/x", "contract": "z/1"}},
        },
        {"inputs": {"a": {"from": "other.out", "contract": "other/1"}}},
        {"inputs": {"a": {"from": "nodot", "contract": "criteria/1"}}},
        {"tokens": ["lower"]},
        {"tokens": ["A", "A"]},
        {"params": {"x": float("nan")}},
        {"params": {"x": float("inf")}},
        {"params": {"min-words": 1, "min_words": 2}},
        {"params": {"limit": 1}, "tokens": ["LIMIT"]},
        {"skills": ["a", "a"]},
        {"tool": {"project": "elsewhere", "commands": {}}},
        {"tool": {"project": "tool", "commands": {"x": []}}},
        {"tool": {"project": "tool", "commands": {"a/b": ["x"]}}},
        {"outputs": {"n": {"path": "/app/.raidar/x"}}},
    ],
)
def test_manifest_refusals(tmp_path: Path, extra: dict[str, Any]) -> None:
    with pytest.raises(StagePackageError):
        load_stage_package(write_package(tmp_path, extra))


def test_manifest_yaml_errors_are_refused(tmp_path: Path) -> None:
    root = write_package(tmp_path)
    (root / "stage.yaml").write_text("a: [unclosed")
    with pytest.raises(StagePackageError):
        load_stage_package(root)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, "bool"), (7, "int"), (2.5, "float"), ("s", "str")],
)
def test_scalar_overrides_keep_their_type(
    tmp_path: Path, value: ParamScalar, expected: str
) -> None:
    defaults = {"a": False, "b": 1, "c": 1.5, "d": "x"}
    package = load_stage_package(write_package(tmp_path, {"params": defaults}))
    key = {"bool": "a", "int": "b", "float": "c", "str": "d"}[expected]
    effective = package.effective_params({key: value})
    assert effective[key] == value
    assert type(effective[key]) is type(value)
    assert effective != package.effective_params()
    assert package.effective_params() == defaults


@pytest.mark.parametrize("override", [{"zzz": 1}, {"b": True}, {"b": 1.0}, {"b": "1"}, {"a": 1}])
def test_bad_overrides_are_refused(tmp_path: Path, override: dict[str, ParamScalar]) -> None:
    package = load_stage_package(write_package(tmp_path, {"params": {"a": False, "b": 1}}))
    with pytest.raises(StagePackageError):
        package.effective_params(override)


def test_param_tokens_and_declared_tokens(tmp_path: Path) -> None:
    package = load_stage_package(
        write_package(tmp_path, {"params": {"test-timeout": 5}, "tokens": ["GUIDE"]})
    )
    assert package.manifest.param_tokens() == {"TEST_TIMEOUT": "test-timeout"}


def test_unknown_top_level_entries_are_refused(tmp_path: Path) -> None:
    with pytest.raises(StagePackageError, match="layout"):
        load_stage_package(write_package(tmp_path / "a", None, {"extra.txt": "x"}))
    with pytest.raises(StagePackageError, match="layout"):
        load_stage_package(write_package(tmp_path / "b", None, {"docs/x.md": "x"}))


def test_symlinked_ancestor_below_stages_is_refused(tmp_path: Path) -> None:
    real = write_package(tmp_path / "real" / "stages" / "ns")
    (tmp_path / "other" / "stages").mkdir(parents=True)
    (tmp_path / "other" / "stages" / "ns").symlink_to(real.parent)
    with pytest.raises(StagePackageError, match="symlink"):
        load_stage_package(tmp_path / "other" / "stages" / "ns" / "demo")
    assert load_stage_package(real).name == "demo"
    deep = write_package(tmp_path / "x" / "stages" / "A_b" / "c")
    with pytest.raises(StagePackageError, match="expected"):
        load_stage_package(deep)


@pytest.mark.parametrize("entry", [".git", "__pycache__"])
def test_ignored_trees_do_not_hide_unsafe_entries(tmp_path: Path, entry: str) -> None:
    root = _note_state(tmp_path)
    ignored = root / "fixtures" / "done" / "state" / entry
    ignored.mkdir()
    (ignored / "escape").symlink_to("/etc/passwd")
    with pytest.raises(StagePackageError, match="symlink"):
        load_stage_package(root)


def test_empty_unknown_directories_are_not_part_of_a_package(tmp_path: Path) -> None:
    root = _note_state(tmp_path)
    (root / "extra").mkdir()
    with pytest.raises(StagePackageError, match="layout"):
        load_stage_package(root)


def test_nonfinite_param_override_is_refused(tmp_path: Path) -> None:
    package = load_stage_package(write_package(tmp_path, {"params": {"scale": 1.0}}))
    with pytest.raises(StagePackageError, match="finite"):
        package.effective_params({"scale": float("nan")})


def test_json_null_param_cannot_be_overridden_with_a_boolean(tmp_path: Path) -> None:
    package = load_stage_package(write_package(tmp_path, {"params": {"optional": None}}))
    with pytest.raises(StagePackageError, match="NoneType"):
        package.effective_params({"optional": False})


def test_a_workflow_whose_packages_fail_the_st_checks_is_refused_naming_the_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = load_stage_package(
        write_package(tmp_path, {"name": "future", "requires": {"gate": "gate/9"}})
    )
    release = Release.parse_stage("acme/future@1")
    monkeypatch.setattr(
        stages, "released_stage", lambda *args, **kwargs: stages.ReleasedStage(release, package)
    )
    definition = PackageWorkflowDefinition.model_validate(
        {
            "schema": 2,
            "name": "future-flow",
            "build": {"prompt": "%%%FUTURE%%% %%%TASK%%%"},
            "stages": [{"use": "acme/future@1"}],
            "gate": {"max_fix_rounds": 0},
        }
    )

    with pytest.raises(ReleaseError, match=r"^future-flow: ST2: .*gate/9"):
        stages.resolve_stages(definition, tmp_path, object(), draft=True)  # type: ignore[arg-type]


# ---------------------------------------------------------------- test_evidence_tool unit tests


def test_evidence_scope_discovery_context_and_ranges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_evidence_tool import scope

    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    for name, body in (
        ("tests/helper.py", "y = 2\n"),
        ("test_app.py", "z = 3\n"),
        ("conftest.py", "c = 1\n"),
        ("notes.txt", "hi\n"),
    ):
        (tmp_path / name).write_text(body, encoding="utf-8")
    for folder, fname in (("build", "gen.py"), ("venv_like", "m.py"), ("pkg.egg-info", "e.py")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / fname).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "venv_like" / "pyvenv.cfg").write_text("home = /usr\n", encoding="utf-8")
    (tmp_path / "link.py").symlink_to(tmp_path / "app.py")

    found = scope.discover(tmp_path)
    assert [(f.relpath, f.is_test) for f in found] == [
        ("app.py", False),
        ("conftest.py", True),
        ("test_app.py", True),
        ("tests/helper.py", True),
    ]
    assert scope.is_excluded("build/x.py")
    assert scope.is_excluded("a/pkg.egg-info/x.py")
    assert not scope.is_excluded("src/build/x.py")
    assert scope.line_ranges([]) == ""
    assert scope.line_ranges([1, 2, 3, 5, 7, 8]) == "1-3,5,7-8"
    assert scope.changed_lines("a\nb\n", "a\nc\nd\n") == frozenset({2, 3})

    monkeypatch.delenv("RAIDAR_STAGE_CONTEXT", raising=False)
    assert scope.read_context() == {}
    ctx_path = tmp_path / "ctx.json"
    ctx_path.write_text("{bad", encoding="utf-8")
    monkeypatch.setenv("RAIDAR_STAGE_CONTEXT", str(ctx_path))
    assert scope.read_context() == {}
    ctx_path.write_text("[1, 2]", encoding="utf-8")
    assert scope.read_context() == {}
    ctx_path.write_text(json.dumps({"base": "abc"}), encoding="utf-8")
    assert scope.read_context() == {"base": "abc"}

    called: list[list[str]] = []

    def fake_subproc(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        called.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="old\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_subproc)
    assert scope.base_text(tmp_path, None, "app.py") is None
    assert scope.base_text(tmp_path, "HEAD", "app.py") is None
    (tmp_path / ".git").mkdir()
    assert scope.base_text(tmp_path, "HEAD", "app.py") == "old\n"
    assert called[0][:2] == ["git", "-c"]

    def failing_subproc(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(argv, 30)

    monkeypatch.setattr(subprocess, "run", failing_subproc)
    assert scope.base_text(tmp_path, "HEAD", "app.py") is None

    def missing_subproc(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise OSError("missing binary")

    monkeypatch.setattr(subprocess, "run", missing_subproc)
    assert scope.base_text(tmp_path, "HEAD", "app.py") is None


def test_evidence_hollow_tests_detects_all_categories_and_ignores_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_evidence_tool import hollow, scope

    base_code = (
        "def test_legacy() -> None:\n"
        "    assert True\n\n"
        "def pytest_collection_modifyitems(items):\n"
        "    return items\n"
    )
    new_code = (
        base_code
        + "\nimport contextlib\nimport inspect\nimport pytest\nimport calc\nfrom calc import *\n"
        + "from calc import add as add_fn\n"
        + "pytest_plugins = ['evil']\n"
        + "def pytest_runtest_makereport(item):\n    return item\n"
        + "def helper_check(x):\n    assert x > 0\n"
        + "@pytest.fixture\ndef test_fixture():\n    return 1\n"
        + "def test_good():\n    'doc'\n    helper_check(add_fn(1, 2))\n"
        + "def test_doc_only():\n    'only a docstring'\n"
        + "def test_good_raises():\n    with pytest.raises(ValueError):\n        add_fn(1, 2)\n"
        + "def test_good_after_call():\n    add_fn(1, 2)\n    assert calc.state is not None\n"
        + "    assert 0 < calc.count < 10\n"
        + "    assert calc.fn()\n"
        + "    assert (calc.fn)()\n    assert (lambda: True)()\n    assert bool(x=1)\n"
        + "    assert calc.items[0]\n    calc.obj.attr = 1\n"
        + "    x = 1\n    x = 2\n    assert add_fn(x, 1) == 3\n"
        + "def test_delegates():\n    'doc'\n    test_good()\n"
        + "def test_no_assert():\n    add_fn(1, 2)\n    (lambda: None)()\n"
        + "def test_literal_and_const():\n"
        + "    a: int = 2\n    flag = True\n    b = (1, -2, 1 + 2, f'{a}', bool(1))\n"
        + "    assert True\n    assert flag\n    assert calc.x or True\n"
        + "    assert a == 2\n    assert calc.x == calc.x\n    assert b == b\n"
        + "    assert add_fn(1, 2) == add_fn(1, 2)\n"
        + "def test_existence():\n"
        + "    assert calc.add\n    assert callable(calc.add)\n"
        + "    assert inspect.isfunction(calc.add)\n"
        + "    assert calc.add is not None\n"
        + "    assert 'add' in dir(calc)\n"
        + "def test_swallowed():\n"
        + "    try:\n        assert add_fn(1, 2) == 3\n"
        + "    except (AssertionError, KeyError):\n        pass\n"
        + "    try:\n        assert add_fn(1, 2) == 3\n    except:\n        pass\n"
        + "    try:\n        assert add_fn(1, 2) == 3\n    except Exception:\n        raise\n"
        + "    try:\n        assert add_fn(1, 2) == 3\n"
        + "    except Exception:\n        pytest.fail('bad')\n"
        + "    with contextlib.suppress(AssertionError):\n        assert add_fn(1, 2) == 3\n"
        + "    with contextlib.suppress(ValueError):\n        assert add_fn(1, 2) == 3\n"
        + "@pytest.mark.skip\n@pytest.mark.xfail\n@pytest.mark.skipif(True)\n"
        + "@pytest.mark.skipif()\n@pytest.mark.skipUnless(False)\n"
        + "def test_skips():\n    pytest.skip('no')\n    assert add_fn(1, 2) == 3\n"
        + "@pytest.mark.xfail(False)\n@pytest.mark.skipif(False)\n"
        + "class TestCase:\n"
        + "    def test_unit(self):\n"
        + "        self.assertTrue(1)\n"
        + "        self.assertFalse(0)\n"
        + "        self.assertEqual(1, 1)\n"
        + "        self.assertEqual(add_fn(1, 2), 3)\n"
        + "        self.skipTest('x')\n"
        + "def test_plugin(config):\n"
        + "    config.pluginmanager.register(object())\n"
        + "    assert add_fn(1, 2) == 3\n"
    )
    (tmp_path / "test_all.py").write_text(new_code, encoding="utf-8")
    (tmp_path / "test_bad_syntax.py").write_text("def (\n", encoding="utf-8")
    (tmp_path / "test_non_utf8.py").write_bytes(b"\xff\xfe")
    (tmp_path / "prod.py").write_text("def test_not_a_test(): pass\n", encoding="utf-8")

    monkeypatch.setattr(
        hollow, "base_text", lambda root, base, rel: base_code if rel == "test_all.py" else None
    )
    findings = hollow.check_hollow_tests(tmp_path, "base-sha")
    assert {line.split("[", 1)[1].split("]", 1)[0] for line in findings} == {
        "TESTQ.constant-assert",
        "TESTQ.delegating-test",
        "TESTQ.existence-assert",
        "TESTQ.literal-assert",
        "TESTQ.no-assertion",
        "TESTQ.runner-hook",
        "TESTQ.skipped",
        "TESTQ.swallowed-assert",
    }
    assert all("test_legacy" not in line for line in findings)
    assert all("pytest_collection_modifyitems" not in line for line in findings)
    assert hollow.run_hollow_tests(tmp_path, "base-sha") == 1
    assert "[TESTQ." in capsys.readouterr().out
    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "test_ok.py").write_text("def test_ok(val):\n    assert val == 1\n", encoding="utf-8")
    assert hollow.run_hollow_tests(clean, None) == 0
    assert "hollow-tests: ok" in capsys.readouterr().out
    assert scope.is_test_relpath("foo_test.py")


@pytest.mark.parametrize(
    ("old_marker", "new_marker", "refused"),
    [
        ("", "pytest.mark.skip", True),
        ("", "pytest.mark.skip(reason='later')", True),
        ("", "pytest.mark.xfail", True),
        ("", "pytest.mark.xfail(reason='later')", True),
        ("pytest.mark.skipif(False)", "pytest.mark.skipif(True)", True),
        ("pytest.mark.xfail(False)", "pytest.mark.xfail(True)", True),
        ("", "pytest.mark.skipif(False)", False),
        ("", "pytest.mark.xfail(False)", False),
        ("", "pytest.mark.integration", False),
        ("pytest.mark.skip", "pytest.mark.skip", False),
        ("", "", False),
    ],
)
def test_evidence_class_decorator_changes_with_unchanged_methods(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    old_marker: str,
    new_marker: str,
    refused: bool,
) -> None:
    from test_evidence_tool import __main__ as cli_main, changed_lines, hollow

    calc_code = "def add(a, b):\n    return a + b\n"
    imports = "import pytest\nfrom calc import add\n\n"
    methods = "class TestCalc:\n    def test_add(self):\n        assert add(2, 3) == 5\n"
    base_code = imports + (f"@{old_marker}\n" if old_marker else "") + methods
    (tmp_path / "calc.py").write_text(calc_code, encoding="utf-8")
    (tmp_path / "test_calc.py").write_text(
        "\n" + imports + (f"@{new_marker}\n" if new_marker else "") + methods + "\nx = 1\n",
        encoding="utf-8",
    )
    context = tmp_path / "context.json"
    context.write_text(json.dumps({"base": "base-sha"}), encoding="utf-8")
    monkeypatch.setenv("RAIDAR_STAGE_CONTEXT", str(context))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(hollow, "base_text", lambda root, base, rel: base_code)
    monkeypatch.setattr(changed_lines, "base_text", lambda root, base, rel: calc_code)

    assert cli_main.main(["changed-lines"]) == 0
    assert cli_main.main(["hollow-tests"]) == int(refused)


def test_evidence_changed_lines_evasion_and_short_circuit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_evidence_tool import changed_lines as cl

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    monkeypatch.setattr(
        cl, "base_text", lambda root, base, rel: "def add(a, b):\n    return a + b\n"
    )
    assert cl.run_changed_lines(ws, "base") == 0
    assert "no changed production lines" in capsys.readouterr().out

    ev_ws = tmp_path / "ev"
    ev_ws.mkdir()
    fixture_calc = (
        Path(__file__).resolve().parents[2]
        / "lab/stages/raidar/test-evidence/fixtures/refuse-pragma/state/calc.py"
    )
    pragma_tag = fixture_calc.read_text(encoding="utf-8").splitlines()[4].split("  ", 1)[1]
    ev_base = (
        "def unchanged_block():\n    return 0\ndef stub():\n    ...\n"
        f"if __name__ == '__main__':  {pragma_tag}\n    x = 1\n"
        "if (\n    ...\n):\n    y = 1\n"
    )
    ev_new = (
        "def unchanged_block():\n    return 0\ndef stub():\n    ...\n"
        f"if __name__ == '__main__':  {pragma_tag}\n    x = 2\n"
        "if (\n    ...\n):\n    y = 2\n"
        f"def f():  {pragma_tag}\n    return 1\n"
        "TYPE_CHECKING = True\nimport typing\ntyping.TYPE_CHECKING = True\n"
        "def overload(fn):\n    return fn\n"
    )
    (ev_ws / "ev.py").write_text(ev_new, encoding="utf-8")
    (ev_ws / "bad.py").write_text("def (\n", encoding="utf-8")
    (ev_ws / "bin.py").write_bytes(b"\xff\xfe")
    monkeypatch.setattr(
        cl, "base_text", lambda root, base, rel: ev_base if rel == "ev.py" else None
    )
    assert cl.run_changed_lines(ev_ws, "base") == 1
    out = capsys.readouterr().out
    for code in ("pragma-added", "pragma-inherited", "ellipsis-exclusion", "exclusion-rebound"):
        assert f"GATE.coverage-{code}" in out

    no_tests = tmp_path / "notests"
    no_tests.mkdir()
    (no_tests / "app.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(cl, "base_text", lambda root, base, rel: "")
    assert cl.run_changed_lines(no_tests, "base") == 1
    assert "TEST.none" in capsys.readouterr().out


def test_evidence_changed_lines_coverage_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_evidence_tool import __main__ as cli_main, changed_lines as cl

    cov_ws = tmp_path / "cov"
    (cov_ws / ".venv" / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
    app_src = (
        "class C:\n    def m(self, x):\n        if x:\n"
        "            return 1\n        return 2\nval = 3\n"
    )
    (cov_ws / "app.py").write_text(app_src, encoding="utf-8")
    (cov_ws / "unused.py").write_text("z = 1\n", encoding="utf-8")
    (cov_ws / "test_app.py").write_text("def test_x(v):\n    assert v == 1\n", encoding="utf-8")
    monkeypatch.setattr(cl, "base_text", lambda root, base, rel: None)

    def runner(
        rc: int, missing: dict[str, list[int]] | None = None, *, to: bool = False, jrc: int = 0
    ) -> Any:
        def _fake(argv: Sequence[str], **kwargs: Any) -> Any:
            if "run" in argv:
                if to:
                    raise subprocess.TimeoutExpired(list(argv), kwargs["timeout"])
                return subprocess.CompletedProcess(list(argv), rc, stdout="pt out", stderr="")
            if jrc == 0 and missing is not None:
                out_file = Path(argv[list(argv).index("-o") + 1])
                payload = {"files": {k: {"missing_lines": v} for k, v in missing.items()}}
                out_file.write_text(json.dumps(payload), encoding="utf-8")
            return subprocess.CompletedProcess(list(argv), jrc, stdout="json err", stderr="")

        return _fake

    monkeypatch.setattr(
        subprocess, "run", runner(0, {str((cov_ws / "app.py").resolve()): [4, 5, 6]})
    )
    assert cl.run_changed_lines(cov_ws, "base") == 1
    uncov_out = capsys.readouterr().out
    assert "TEST.changed-line-uncovered" in uncov_out
    assert "C.m" in uncov_out
    assert "<module>" in uncov_out
    assert "unused.py" in uncov_out

    monkeypatch.setattr(subprocess, "run", runner(0, {"app.py": [], "unused.py": []}))
    assert cl.run_changed_lines(cov_ws, "base") == 0
    assert "changed-lines: ok" in capsys.readouterr().out

    monkeypatch.setenv("PYTHONPATH", "/extra")
    for fake_fn, expected in (
        (runner(1), 1),
        (lambda argv, **kw: subprocess.CompletedProcess(list(argv), 1, stdout="", stderr=""), 1),
        (runner(-9), 126),
        (runner(0, to=True), 126),
        (runner(0, jrc=1), 126),
    ):
        monkeypatch.setattr(subprocess, "run", fake_fn)
        assert cl.run_changed_lines(cov_ws, "base") == expected

    assert cl._missing_by_relpath(cov_ws, {"files": "bad"}) == {}
    assert (
        cl._missing_by_relpath(cov_ws, {"files": {"a": "bad", "b": {"missing_lines": "x"}}}) == {}
    )

    monkeypatch.chdir(cov_ws)
    monkeypatch.setattr(
        cli_main, "read_context", lambda: {"base": "abc", "params": {"test_timeout": 15}}
    )
    monkeypatch.setattr(cli_main, "run_hollow_tests", lambda root, base: 0)
    monkeypatch.setattr(cli_main, "run_changed_lines", lambda root, base, test_timeout: 0)
    assert cli_main.main(["hollow-tests"]) == 0
    assert cli_main.main(["changed-lines"]) == 0


def test_verify_tool_file_discovery_commands_and_empty_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from verify_tool import checks as verify_checks

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignore\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "ignored.py").write_text("x = 0\n", encoding="utf-8")
    venv_python = tmp_path / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    assert verify_checks.python_files(tmp_path) == ["pkg/mod.py"]
    assert verify_checks.command("lint", tmp_path, ["pkg/mod.py"])[3:] == [
        "-m",
        "ruff",
        "check",
        "pkg/mod.py",
    ]
    with_venv = verify_checks.command("types", tmp_path, ["pkg/mod.py"])
    assert "--python-executable" in with_venv
    assert str(venv_python) in with_venv
    venv_python.unlink()
    assert "--python-executable" not in verify_checks.command("types", tmp_path, ["pkg/mod.py"])

    empty = tmp_path / "empty"
    empty.mkdir()
    assert verify_checks.run("lint", empty) == 0
    assert verify_checks.NO_FILES in capsys.readouterr().out


def test_non_utf8_stage_member_name_is_refused() -> None:
    from raidar_contract.package.digest import _require_utf8

    with pytest.raises(StagePackageError, match="not UTF-8"):
        _require_utf8("bad\udcffname")
