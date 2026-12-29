# Features

Declare a public entry point with a binding. Stack bindings if two adapters
should expose the same method. A plain method stays private. `@contract()` alone
registers a method for validation without publishing it.

## Access and injection

```python
from dataclasses import dataclass
from enum import StrEnum

from canon import (
    Application,
    BearerToken,
    Feature,
    authenticated,
    contract,
    gate,
    inject,
    permission,
)
from canon.errors import NotFound, Unauthenticated
from canon.integrations import http, ws


class InvalidToken(Exception):
    pass


class ProjectMissing(Exception):
    pass


class Action(StrEnum):
    READ = "read"


@dataclass(frozen=True)
class User:
    id: int


@dataclass(frozen=True)
class Membership:
    project_id: int
    permissions: frozenset[Action]


class Authentication(Feature):
    @authenticated(raises=[Unauthenticated(InvalidToken)])
    def signed_in(self, token: BearerToken = inject()) -> User:
        if token.value != "demo":
            raise InvalidToken
        return User(1)


class ProjectAccess(Feature, requires=Authentication.signed_in):
    user = inject(User)

    @gate(raises=[NotFound(ProjectMissing)])
    def member(self, project_id: int) -> Membership:
        if project_id != 42 or self.user.id != 1:
            raise ProjectMissing
        return Membership(project_id, frozenset({Action.READ}))

    @permission(requires=member)
    def can(self, action: Action, membership: Membership = inject()) -> bool:
        return action in membership.permissions


class Projects(Feature):
    @http.get("/projects/{project_id}")
    @ws.method()
    @contract(requires=ProjectAccess.can(Action.READ))
    async def get(self, membership: Membership = inject()) -> int:
        return membership.project_id


app = Application(Projects, name="workspace")
```

Save the module as `projects.py`. Run `canon serve projects:app`. Request
`GET /projects/42` with `Authorization: Bearer demo`. Replace the demonstration
token check with an identity service in a real project.

- `member` contributes `project_id` to the public signature.
- `@permission` binds the first argument when the feature class is defined.
- Resource gates make their typed results available to later checks and handlers.
  Returning `False` from a Boolean gate denies access.
- `&` checks both rules in order. `|` tries an alternative on ordinary denial.
  Canon closes the rejected request with an error and opens a fresh scope for
  the alternative. Gate results from the common prefix remain available. Treat
  gates as reads and perform writes in the handler. Only require resources
  guaranteed on every successful branch.
- An external method requires a gate or explicit `requires=public`. Requirements
  on a parent class still apply to subclasses.

## Bind an interface

Canon follows type annotations through concrete constructors. The default lifetime
is `Scope.REQUEST`. Bind interfaces and shared resources using Dishka providers.

```python
from dishka import Provider, Scope, provide


class Persistence(Provider):
    scope = Scope.REQUEST
    projects = provide(SqlProjectRepository, provides=ProjectRepository)


app = Application(Projects, Persistence())
```

Use `service = inject(ProjectService)` for a dependency shared by methods on a
feature and `service: ProjectService = inject()` for one method. Constructor
parameters in application services need only type annotations.

## Error contracts

Keep exceptions in the domain and place mappings beside the feature in `errors.py`.

```python
from dataclasses import dataclass

from canon.errors import Conflict, NotFound


@dataclass(frozen=True)
class LimitExceeded:
    limit: int
    current: int


not_found = NotFound(ProjectMissing, UserMissing)
limit = Conflict(ProjectLimitReached, data=LimitExceeded)
```

Declare `@contract(raises=[errors.not_found, errors.limit])` at the boundary.
Canon uses the exception type to derive the public code and reads only the fields
of the detail type. For different field names, pass a converter with a typed return
value. Gate error contracts propagate automatically.

| Mapping | HTTP |
| --- | --- |
| `InvalidArgument` | 422 |
| `Unauthenticated` | 401 |
| `Forbidden` | 403 |
| `NotFound` | 404 |
| `Conflict` | 409 |
| `RateLimited` | 429 |
| `Unavailable` | 503 |

## Tests

```python
from fastapi.testclient import TestClient

from canon.integrations.fastapi import create_app

test_app = app.override(Authentication.signed_in.returning(User(1)))
with TestClient(create_app(test_app, workers=False)) as client:
    assert client.get("/projects/42").json() == 42
    assert client.get("/projects/7").status_code == 404
```

An override creates a new application. Later gates remain active. Replace service
bindings with a provider or `canon.testing.instance(Service, fake)`.
