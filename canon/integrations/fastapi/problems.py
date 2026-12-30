from dataclasses import asdict
from typing import Any

from fastapi.responses import JSONResponse

from canon.errors import Problem
from canon.methods import Method

from .security import bearer_challenge

PROBLEM_TYPE = "application/problem+json"


def response(problem: Problem, method: Method | None = None) -> JSONResponse:
    headers: dict[str, str] = {}
    if problem.status == 401 and (method is None or bearer_challenge(method)):
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        asdict(problem),
        status_code=problem.status,
        headers=headers,
        media_type=PROBLEM_TYPE,
    )


# smelt: open-mapping -- FastAPI accepts arbitrary OpenAPI Response Object fields and model classes.
type ResponseSpec = dict[str, Any]


def responses(method: Method) -> dict[int | str, ResponseSpec]:
    result: dict[int | str, ResponseSpec] = {
        422: {"model": Problem, "description": "Invalid input"},
    }
    for mapping in method.errors:
        for cls in mapping.exceptions:
            info = mapping.describe(cls)
            entry = result.setdefault(
                info.status, {"model": Problem, "description": info.title}
            )
            entry.setdefault("x-canon-errors", []).append(info.code)
    result.setdefault(500, {"model": Problem, "description": "Internal server error"})
    if method.access is not None:
        result.setdefault(401, {"model": Problem, "description": "Unauthenticated"})
        result.setdefault(403, {"model": Problem, "description": "Forbidden"})
    return result
