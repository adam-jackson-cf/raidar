"""AST expression and assertion predicates for ``hollow-tests``."""

from __future__ import annotations

import ast
from dataclasses import dataclass

from .scope import finding_line

REFLEXIVE_OPS = (ast.Eq, ast.Is, ast.LtE, ast.GtE)
FUNC_NODE = (ast.FunctionDef, ast.AsyncFunctionDef)
_EXISTENCE_CALLS = frozenset({"callable", "hasattr"})
_LISTING_CALLS = frozenset({"dir", "vars"})
_SWALLOWED_EXCS = frozenset({"AssertionError", "Exception", "BaseException"})
_ASSERT_CONTEXTS = frozenset({"raises", "warns", "deprecated_call"})
_SKIP_DECORATORS = frozenset({"skip", "expectedFailure"})
_PURE_BUILTINS = frozenset({"bool", "len", "str", "int", "float", "tuple", "frozenset"})


def root_name(node: ast.AST) -> str | None:
    """Return the base identifier of an attribute chain, if any."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def attr_leaf(node: ast.AST) -> str | None:
    """Return the final identifier of a Name or Attribute node."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_pure_call(node: ast.AST, const_names: frozenset[str], shadowed: frozenset[str]) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
        return False
    if node.func.id not in _PURE_BUILTINS or node.func.id in shadowed or node.keywords:
        return False
    return all(is_constant_expr(arg, const_names, shadowed) for arg in node.args)


def is_constant_expr(node: ast.AST, const_names: frozenset[str], shadowed: frozenset[str]) -> bool:
    """Whether ``node`` evaluates purely from literals and immutable local constants."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return node.id in const_names
    if isinstance(node, ast.Tuple | ast.JoinedStr):
        children = node.elts if isinstance(node, ast.Tuple) else node.values
        return all(is_constant_expr(el, const_names, shadowed) for el in children)
    if isinstance(node, ast.UnaryOp | ast.FormattedValue):
        inner = node.operand if isinstance(node, ast.UnaryOp) else node.value
        return is_constant_expr(inner, const_names, shadowed)
    if isinstance(node, ast.BinOp):
        return is_constant_expr(node.left, const_names, shadowed) and is_constant_expr(
            node.right, const_names, shadowed
        )
    return _is_pure_call(node, const_names, shadowed)


def eval_truth(node: ast.expr, values: dict[str, ast.expr]) -> bool | None:
    """Evaluate the boolean truth of a constant expression, or ``None`` if non-constant."""
    if isinstance(node, ast.Name) and node.id in values:
        return eval_truth(values[node.id], {k: v for k, v in values.items() if k != node.id})
    try:
        return bool(ast.literal_eval(node))
    except (ValueError, TypeError, SyntaxError):
        return None


def _assigned_expressions(fn: ast.AST) -> dict[str, list[ast.expr]]:
    assigned: dict[str, list[ast.expr]] = {}
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned.setdefault(target.id, []).append(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            assigned.setdefault(node.target.id, []).append(node.value)
    return assigned


def local_constants(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, shadowed: frozenset[str]
) -> tuple[frozenset[str], dict[str, ast.expr]]:
    """Return names in ``fn`` bound only to immutable constant expressions."""
    const_names: set[str] = set()
    const_values: dict[str, ast.expr] = {}
    for name, exprs in _assigned_expressions(fn).items():
        if all(is_constant_expr(expr, frozenset(), shadowed) for expr in exprs):
            const_names.add(name)
            if len(exprs) == 1:
                const_values[name] = exprs[0]
    return frozenset(const_names), const_values


def is_assertion_call(call: ast.Call) -> bool:
    """Whether ``call`` is an assertion helper or pytest expectation context."""
    leaf = attr_leaf(call.func)
    if leaf is None:
        return False
    if leaf.startswith(("assert", "expect")) or leaf == "fail":
        return True
    return leaf in _ASSERT_CONTEXTS and root_name(call.func) == "pytest"


def has_direct_assertion(node: ast.AST) -> bool:
    """Whether ``node`` directly contains an assert, raise, or assertion call."""
    for child in ast.walk(node):
        if isinstance(child, ast.Assert | ast.Raise):
            return True
        if isinstance(child, ast.Call) and is_assertion_call(child):
            return True
    return False


def _skip_cond_arg(dec: ast.expr) -> ast.expr | None:
    return dec.args[0] if isinstance(dec, ast.Call) and dec.args else None


def is_skip_decorator(dec: ast.expr) -> bool:
    """Whether ``dec`` unconditionally skips or marks xfail."""
    leaf = attr_leaf(dec.func if isinstance(dec, ast.Call) else dec)
    if leaf in _SKIP_DECORATORS:
        return True
    arg = _skip_cond_arg(dec)
    truth = eval_truth(arg, {}) if arg is not None else None
    if leaf == "xfail":
        return arg is None or truth is not False
    if leaf in ("skipif", "skipIf"):
        return arg is None or truth is True
    return leaf == "skipUnless" and truth is False


def _catches_assertion(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Tuple):
        return any(attr_leaf(el) in _SWALLOWED_EXCS for el in handler.type.elts)
    return attr_leaf(handler.type) in _SWALLOWED_EXCS


def _handler_reraises(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Call) and attr_leaf(node.func) == "fail":
            return True
    return False


def _is_suppress_assertion(item: ast.withitem) -> bool:
    call = item.context_expr
    if not isinstance(call, ast.Call) or attr_leaf(call.func) != "suppress":
        return False
    return any(attr_leaf(arg) in _SWALLOWED_EXCS for arg in call.args)


def _swallowed_try(relpath: str, node: ast.Try) -> list[str]:
    bad_handler = any(_catches_assertion(h) and not _handler_reraises(h) for h in node.handlers)
    if bad_handler and any(has_direct_assertion(stmt) for stmt in node.body):
        return [
            finding_line(
                "TESTQ.swallowed-assert",
                relpath,
                node.lineno,
                "assertion inside try/except that swallows AssertionError",
            )
        ]
    return []


def _swallowed_with(relpath: str, node: ast.With) -> list[str]:
    if any(_is_suppress_assertion(item) for item in node.items) and any(
        has_direct_assertion(stmt) for stmt in node.body
    ):
        return [
            finding_line(
                "TESTQ.swallowed-assert",
                relpath,
                node.lineno,
                "assertion inside contextlib.suppress swallowing AssertionError",
            )
        ]
    return []


def swallowed_findings(relpath: str, fn: ast.AST) -> list[str]:
    """Return findings for assertions swallowed by try/except or contextlib.suppress."""
    findings: list[str] = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Try):
            findings.extend(_swallowed_try(relpath, node))
        elif isinstance(node, ast.With):
            findings.extend(_swallowed_with(relpath, node))
    return findings


def contains_call(node: ast.AST) -> bool:
    return any(isinstance(child, ast.Call) for child in ast.walk(node))


def is_reflexive(node: ast.Compare) -> bool:
    if len(node.ops) != 1 or not isinstance(node.ops[0], REFLEXIVE_OPS):
        return False
    left, right = node.left, node.comparators[0]
    return ast.dump(left, include_attributes=False) == ast.dump(
        right, include_attributes=False
    ) and not contains_call(left)


def _exists_only(node: ast.AST, imported: frozenset[str], local: frozenset[str]) -> bool:
    root = root_name(node)
    return root is not None and root in imported and root not in local


def _is_existence_call(test: ast.Call, imported: frozenset[str], local: frozenset[str]) -> bool:
    if not test.args:
        return False
    leaf = attr_leaf(test.func)
    inspected = root_name(test.func) == "inspect" and (leaf or "").startswith("is")
    return (leaf in _EXISTENCE_CALLS or inspected) and _exists_only(test.args[0], imported, local)


def _is_existence_compare(
    test: ast.Compare, imported: frozenset[str], local: frozenset[str], called: bool
) -> bool:
    if len(test.ops) != 1:
        return False
    op, right = test.ops[0], test.comparators[0]
    if isinstance(op, ast.IsNot | ast.NotEq) and isinstance(right, ast.Constant):
        return right.value is None and not called and _exists_only(test.left, imported, local)
    if isinstance(op, ast.In) and isinstance(right, ast.Call) and right.args:
        return attr_leaf(right.func) in _LISTING_CALLS and _exists_only(
            right.args[0], imported, local
        )
    return False


def is_existence_expr(
    test: ast.expr, imported: frozenset[str], local: frozenset[str], called: bool
) -> bool:
    """Whether ``test`` only asserts that an imported symbol exists."""
    if _exists_only(test, imported, local):
        return not called
    if isinstance(test, ast.Call):
        return _is_existence_call(test, imported, local)
    if isinstance(test, ast.Compare):
        return _is_existence_compare(test, imported, local, called)
    return False


@dataclass(frozen=True)
class FnContext:
    """Per-test-function context for assertion checks."""

    relpath: str
    imported: frozenset[str]
    local: frozenset[str]
    const_names: frozenset[str]
    const_values: dict[str, ast.expr]
    shadowed: frozenset[str]
    calls: tuple[tuple[int, int], ...]

    def called_before(self, node: ast.AST) -> bool:
        pos = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
        return any(call < pos for call in self.calls)


def _check_compare_assert(ctx: FnContext, lineno: int, test: ast.Compare) -> list[str]:
    if is_reflexive(test):
        return [finding_line("TESTQ.constant-assert", ctx.relpath, lineno, "self-comparison")]
    operands = [test.left, *test.comparators]
    if all(is_constant_expr(op, ctx.const_names, ctx.shadowed) for op in operands):
        return [finding_line("TESTQ.constant-assert", ctx.relpath, lineno, "constant comparison")]
    return []


def check_assert_stmt(ctx: FnContext, stmt: ast.Assert) -> list[str]:
    """Check one ``assert`` statement for literal, constant, or existence tautologies."""
    test = stmt.test
    if (
        isinstance(test, ast.BoolOp)
        and isinstance(test.op, ast.Or)
        and any(eval_truth(v, ctx.const_values) is True for v in test.values)
    ):
        return [
            finding_line("TESTQ.literal-assert", ctx.relpath, stmt.lineno, "always-true assert")
        ]
    if (
        is_constant_expr(test, ctx.const_names, ctx.shadowed)
        and eval_truth(test, ctx.const_values) is True
    ):
        return [
            finding_line("TESTQ.literal-assert", ctx.relpath, stmt.lineno, "literal true assert")
        ]
    if isinstance(test, ast.Compare):
        found = _check_compare_assert(ctx, stmt.lineno, test)
        if found:
            return found
    if is_existence_expr(test, ctx.imported, ctx.local, ctx.called_before(stmt)):
        return [
            finding_line("TESTQ.existence-assert", ctx.relpath, stmt.lineno, "existence assert")
        ]
    return []


def _is_constant_equality(ctx: FnContext, left: ast.expr, right: ast.expr) -> bool:
    same = ast.dump(left, include_attributes=False) == ast.dump(
        right, include_attributes=False
    ) and not contains_call(left)
    both_const = is_constant_expr(left, ctx.const_names, ctx.shadowed) and is_constant_expr(
        right, ctx.const_names, ctx.shadowed
    )
    return same or both_const


def check_unittest_call(ctx: FnContext, call: ast.Call) -> list[str]:
    """Check ``self.assertTrue``/``assertFalse``/``assertEqual`` calls for constant tautologies."""
    if root_name(call.func) != "self" or not call.args:
        return []
    leaf = attr_leaf(call.func)
    if leaf == "assertTrue" and eval_truth(call.args[0], ctx.const_values) is True:
        return [
            finding_line("TESTQ.literal-assert", ctx.relpath, call.lineno, "literal assertTrue")
        ]
    if leaf == "assertFalse" and eval_truth(call.args[0], ctx.const_values) is False:
        return [
            finding_line("TESTQ.literal-assert", ctx.relpath, call.lineno, "literal assertFalse")
        ]
    if (
        leaf == "assertEqual"
        and len(call.args) >= 2
        and _is_constant_equality(ctx, call.args[0], call.args[1])
    ):
        return [finding_line("TESTQ.constant-assert", ctx.relpath, call.lineno, "const equality")]
    return []
