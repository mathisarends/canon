from dataclasses import asdict
from typing import Any

from fastapi.responses import JSONResponse

from canon.errors import Problem
from canon.methods import Method


def response(problem: Problem) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if problem.status == 401 else {}
    return JSONResponse(asdict(problem), status_code=problem.status, headers=headers)


# smelt: open-mapping -- FastAPI accepts arbitrary OpenAPI Response Object fields and model classes.
type ResponseSpec = dict[str, Any]


def responses(method: Method) -> dict[int | str, ResponseSpec]:
    result: dict[int | str, ResponseSpec] = {
        422: {"model": Problem, "description": "Invalid input"}
    }
    for mapping in method.errors:
        for cls in mapping.exceptions:
            info = mapping.describe(cls)
            entry = result.setdefault(
                info.status, {"model": Problem, "description": info.title}
            )
            entry.setdefault("x-canon-errors", []).append(info.code)
    if method.access is not None:
        result.setdefault(401, {"model": Problem, "description": "Unauthenticated"})
        result.setdefault(403, {"model": Problem, "description": "Forbidden"})
    return result
