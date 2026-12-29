import ast
import builtins
import inspect
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent
from typing import Any

from canon.injection import Reference, source_of
from canon.model import signature


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    operation: str
    message: str
    path: str = ""
    line: int = 0


@dataclass(frozen=True, slots=True)
class Source:
    fn: Callable[..., Any]
    owner: type
    file: str
    start: int
    lines: tuple[str, ...]
    tree: ast.FunctionDef | ast.AsyncFunctionDef

    def owns(self, receiver: type) -> bool:
        module = self.fn.__module__
        return receiver.__module__.partition(".")[0] == module.partition(".")[0]

    def resolve(self, expr: ast.expr) -> object:
        match expr:
            case ast.Name(id="self"):
                return self.owner
            case ast.Name(id=name):
                param = signature(self.fn).parameters.get(name)
                if param is not None:
                    return param.annotation
                module = inspect.getmodule(self.fn)
                return getattr(module, name, getattr(builtins, name, None))
            case ast.Attribute(value=receiver, attr=name):
                parent = self.resolve(receiver)
                field = inspect.getattr_static(parent, name, None)
                return source_of(field) if isinstance(field, Reference) else field
            case _:
                return None

    def caught(self, expr: ast.expr | None) -> Iterator[type]:
        if expr is None:
            yield BaseException
        elif isinstance(expr, ast.Tuple):
            for item in expr.elts:
                yield from self.caught(item)
        else:
            target = self.resolve(expr)
            if isinstance(target, type):
                yield target


def read(owner: type, fn: Callable[..., Any]) -> Source | None:
    try:
        path = inspect.getsourcefile(fn)
        lines, start = inspect.getsourcelines(fn)
        body = ast.parse(dedent("".join(lines))).body[0]
    except (OSError, TypeError, SyntaxError, IndexError):
        return None
    if not path or not isinstance(body, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    return Source(fn, owner, str(Path(path).resolve()), start, tuple(lines), body)
