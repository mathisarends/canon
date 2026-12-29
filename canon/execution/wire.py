from canon.access import BearerToken
from canon.errors import Problem


def credentials(authorization: str | None) -> dict[type, BearerToken]:
    if not authorization:
        return {}
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return {BearerToken: BearerToken(value.strip())}
    return {}


def internal_error() -> Problem:
    return Problem("internal_error", "Internal server error", 500)


def invalid_input() -> Problem:
    return Problem("invalid_argument", "Invalid input", 422)
