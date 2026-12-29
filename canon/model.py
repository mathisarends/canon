import inspect
import re
import sys
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, get_type_hints

if sys.version_info >= (3, 14):
    import annotationlib


class CanonError(Exception):
    pass


class DefinitionError(CanonError):
    pass


def snake_case(name: str) -> str:
    words = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", words).lower()


def signature(fn: Callable[..., Any]) -> inspect.Signature:
    try:
        try:
            hints = get_type_hints(fn, include_extras=True)
            source = inspect.signature(fn)
        except TypeError:
            if sys.version_info < (3, 14) or not inspect.isfunction(fn):
                raise
            source = inspect.signature(
                fn, annotation_format=annotationlib.Format.STRING
            )
            raw = annotationlib.get_annotations(fn, format=annotationlib.Format.STRING)
            holder = SimpleNamespace(__annotations__=raw)
            hints = get_type_hints(holder, globalns=fn.__globals__, include_extras=True)
    except (NameError, TypeError) as error:
        raise DefinitionError(f"Cannot resolve {fn}: {error}") from error
    params = [
        param.replace(annotation=hints.get(name, param.annotation))
        for name, param in source.parameters.items()
    ]
    return source.replace(
        parameters=params,
        return_annotation=hints.get("return", source.return_annotation),
    )
