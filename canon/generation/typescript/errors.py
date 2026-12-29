import json

from canon.generation.names import pascal
from canon.generation.plan import SDK
from canon.model import DefinitionError

from .models import annotation, conversion


def errors(sdk: SDK) -> str:
    lines = [
        'import { ApiError, type Problem } from "./transport/values.js";',
    ]
    declarations: list[str] = []
    cases: list[str] = []
    names: set[str] = {"ApiError"}
    for code, error in sdk.errors.items():
        name = pascal(code)
        if name in names:
            raise DefinitionError(f"Duplicate exception {name}")
        names.add(name)
        hint = annotation(error.data) if error.data is not None else "undefined"
        declarations.append(f"export class {name} extends ApiError<{hint}> {{}}")
        value = (
            f"codec.decode<{hint}>(error.data, {conversion(error.data)})"
            if error.data is not None
            else "undefined"
        )
        cases.append(f"    case {json.dumps(code)}: return new {name}(error, {value});")
    if any("codec.decode" in item for item in cases):
        lines.append('import { codec } from "./codec.js";')
    if any("M." in item for item in declarations):
        lines.append('import type * as M from "./models.js";')
    lines.extend(
        [
            "",
            *declarations,
            "",
            "export function decodeError(error: Problem): ApiError {",
            "  switch (error.code) {",
            *cases,
            "    default: return new ApiError(error, error.data);",
            "  }",
            "}",
        ]
    )
    return "\n".join(lines) + "\n"
