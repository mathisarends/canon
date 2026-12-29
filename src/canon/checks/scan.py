import ast
import inspect
from collections.abc import Callable
from typing import Any

from canon.checks.source import Finding, Source, read
from canon.methods import Method


class Scan:
    def __init__(self, method: Method) -> None:
        self.method = method
        self.findings: list[Finding] = []
        self.sources: list[Source] = []
        self._active: set[Callable[..., Any]] = set()

    def follow(
        self, owner: type, fn: Callable[..., Any], caught: tuple[type, ...] = ()
    ) -> None:
        if fn in self._active:
            return
        source = read(owner, fn)
        if source is None:
            self.findings.append(
                Finding("CAN003", self.method.name, "Source is unavailable")
            )
            return
        self.sources.append(source)
        self._active.add(fn)
        visitor = _Visitor(self, source, caught)
        for node in source.tree.body:
            visitor.visit(node)
        self._active.remove(fn)


class _Visitor(ast.NodeVisitor):
    def __init__(self, scan: Scan, source: Source, caught: tuple[type, ...]) -> None:
        self._scan = scan
        self._source = source
        self._caught = caught

    def visit_Raise(self, node: ast.Raise) -> None:
        expr = node.exc
        if expr is None:
            self._report(node, "CAN003", "Dynamic re-raise")
            return
        target = self._source.resolve(expr.func if isinstance(expr, ast.Call) else expr)
        if not isinstance(target, type) or not issubclass(target, Exception):
            self._report(node, "CAN003", "Cannot determine the exception type")
            return
        if issubclass(target, self._caught):
            return
        if not any(
            issubclass(target, item.exceptions) for item in self._scan.method.errors
        ):
            self._report(node, "CAN001", f"Undeclared exception {target.__name__}")

    def visit_Try(self, node: ast.Try) -> None:
        before = self._caught
        for handler in node.handlers:
            self._caught = (*self._caught, *self._source.caught(handler.type))
        for statement in node.body:
            self.visit(statement)
        self._caught = before
        for after in (*node.handlers, *node.orelse, *node.finalbody):
            self.visit(after)

    def visit_Call(self, node: ast.Call) -> None:
        self.generic_visit(node)
        if not isinstance(node.func, ast.Attribute):
            return
        receiver = self._source.resolve(node.func.value)
        if not isinstance(receiver, type):
            return
        target = self._source.resolve(node.func)
        if not inspect.isfunction(target):
            return
        if getattr(receiver, "_is_protocol", False) or inspect.isabstract(receiver):
            self._report(
                node,
                "CAN003",
                f"Dynamic dispatch to {receiver.__name__}.{node.func.attr}",
            )
        elif self._source.owns(receiver):
            self._scan.follow(receiver, target, self._caught)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        pass

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        pass

    def _report(self, node: ast.stmt | ast.expr, code: str, message: str) -> None:
        line = self._source.start + node.lineno - 1
        findings = self._scan.findings
        findings.append(
            Finding(code, self._scan.method.name, message, self._source.file, line)
        )
