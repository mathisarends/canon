from collections.abc import AsyncIterator
from dataclasses import dataclass
from http import HTTPStatus
from typing import Annotated, Literal

import pytest
from fastapi import Header
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from canon import (
    Application,
    BearerToken,
    DefinitionError,
    Feature,
    Worker,
    authenticated,
    contract,
    event,
    gate,
    inject,
    public,
)
from canon.errors import Conflict
from canon.integrations import http
from canon.integrations.fastapi import create_app
from canon.testing import instance


class ProjectNameTaken(Exception):
    pass


class CreateProject(BaseModel):
    name: str = Field(min_length=1)


class Project(BaseModel):
    name: str
    project_id: int


@dataclass(frozen=True, slots=True)
class Member:
    name: str


class Auth(Feature):
    @authenticated()
    async def signed_in(self, token: BearerToken = inject()) -> Member:
        return Member(token.value)


class Access(Feature, requires=Auth.signed_in):
    @gate()
    async def member(self, project_id: int, user: Member = inject()) -> bool:
        return project_id > 0 and user.name == "alice"


class Projects(Feature):
    @http.post("/projects/{project_id}", status_code=HTTPStatus.ACCEPTED)
    @contract(requires=Access.member, raises=[Conflict(ProjectNameTaken)])
    async def create(
        self, body: CreateProject, project_id: int, response: http.Response = inject()
    ) -> Project:
        if body.name == "taken":
            raise ProjectNameTaken("private details")
        if body.name == "broken":
            raise RuntimeError("private details")
        response.headers["X-Project"] = str(project_id)
        return Project(name=body.name, project_id=project_id)

    @http.get("/projects")
    @contract(requires=public)
    def list(self, trace: Annotated[str, Header()], limit: int = 2) -> list[Project]:
        return [Project(name=trace, project_id=i) for i in range(limit)]

    @http.delete("/projects/{project_id}", status_code=HTTPStatus.NO_CONTENT)
    @contract(requires=Access.member)
    async def delete(self) -> None:
        pass


@event("progress")
class Progress(BaseModel):
    type: Literal["progress"] = "progress"
    value: int


class Watch(Feature):
    @http.sse("/watch/{project_id}")
    @contract(requires=Access.member, raises=[Conflict(ProjectNameTaken)])
    async def watch(self, *, fail: bool = False) -> AsyncIterator[Progress]:
        yield Progress(value=42)
        if fail:
            raise ProjectNameTaken("private details")


class Hidden(Feature):
    @http.get("/hidden")
    def leak(self) -> str:
        return "hidden"


class Invalid(Feature, requires=public):
    @http.get("/items/{item_id}")
    def get(self) -> int:
        return 2


class SamePath(Feature, requires=public):
    @http.get("/item/{first}")
    def first(self, first: int) -> int:
        return first

    @http.get("/item/{second}")
    def second(self, second: int) -> int:
        return second


class Background(Worker):
    state = inject(list[str])

    async def run(self) -> None:
        self.state.append("ran")


def test_nested_prefixes_share_paths_without_changing_the_parent() -> None:
    api = http.prefix("/api/v1")
    projects = api.prefix("/projects")
    project = projects.prefix("/{project_id}")

    assert projects.get() == http.get("/api/v1/projects")
    assert projects.post(status_code=201) == http.post(
        "/api/v1/projects", status_code=201
    )
    assert project.put("/name") == http.put("/api/v1/projects/{project_id}/name")
    assert project.patch() == http.patch("/api/v1/projects/{project_id}")
    assert project.delete(status_code=204) == http.delete(
        "/api/v1/projects/{project_id}", status_code=204
    )
    assert project.sse("/events") == http.sse("/api/v1/projects/{project_id}/events")
    assert api.get("/health") == http.get("/api/v1/health")


def test_prefix_preserves_explicit_trailing_slashes() -> None:
    api = http.prefix("/").prefix("/api/")
    assert api.get() == http.get("/api/")
    assert api.get("/projects") == http.get("/api/projects")
    assert api.prefix("/projects").get("/") == http.get("/api/projects/")


@pytest.mark.parametrize("path", ["projects", "//projects", "/projects//items"])
def test_prefix_rejects_missing_or_repeated_separators(path: str) -> None:
    with pytest.raises(DefinitionError, match="Invalid HTTP path"):
        http.prefix(path)
    with pytest.raises(DefinitionError, match="Invalid HTTP path"):
        http.prefix("/api").get(path)


def test_empty_prefix_is_invalid_at_every_level() -> None:
    with pytest.raises(DefinitionError, match="Invalid HTTP path"):
        http.prefix("")
    with pytest.raises(DefinitionError, match="Invalid HTTP path"):
        http.prefix("/api").prefix("")


def test_prefix_parameters_are_validated_across_the_whole_path() -> None:
    projects = http.prefix("/projects/{project_id}")

    class Repeated(Feature, requires=public):
        @projects.get("/{project_id}")
        def get(self, project_id: int) -> int:
            return project_id

    with pytest.raises(DefinitionError, match="Repeated path parameter"):
        create_app(Application(Repeated))


def test_fastapi_composes_gate_inputs_and_body() -> None:
    app = Application(Projects, name="workspace")
    with TestClient(create_app(app)) as client:
        client.headers.update({"Authorization": "Bearer alice"})
        response = client.post("/projects/42", json={"name": "Orion"})
        assert response.status_code == 202
        assert response.json() == {"name": "Orion", "project_id": 42}
        assert response.headers["X-Project"] == "42"
        listing = client.get("/projects?limit=1", headers={"trace": "header"})
        assert listing.json() == [{"name": "header", "project_id": 0}]
        assert client.delete("/projects/42").status_code == 204
        schema = client.get("/openapi.json").json()
    method = schema["paths"]["/projects/{project_id}"]["post"]
    assert schema["info"]["title"] == "workspace"
    assert method["operationId"] == "projects.create"
    assert [param["name"] for param in method["parameters"]] == ["project_id"]
    assert method["responses"]["409"]["x-canon-errors"] == ["project_name_taken"]


def test_rejects_missing_or_denied_identity() -> None:
    with TestClient(create_app(Application(Projects))) as client:
        assert client.delete("/projects/42").status_code == 401
        result = client.delete("/projects/42", headers={"authorization": "Bearer bob"})
        assert result.status_code == 403
        assert result.json()["code"] == "forbidden"


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [
        ("", 422, "invalid_argument"),
        ("taken", 409, "project_name_taken"),
        ("broken", 500, "internal_error"),
    ],
)
def test_http_errors_do_not_expose_exception_text(
    name: str, status: int, code: str
) -> None:
    app = Application(Projects).override(Auth.signed_in.returning(Member("alice")))
    with TestClient(create_app(app)) as client:
        response = client.post("/projects/1", json={"name": name})
        assert response.status_code == status
        assert response.json()["code"] == code
        assert "private details" not in response.text


def test_sse_admission_and_terminal_events() -> None:
    with TestClient(create_app(Application(Watch))) as client:
        assert client.get("/watch/2").status_code == 401
        client.headers.update({"Authorization": "Bearer alice"})
        stream = client.get("/watch/2")
        assert "text/event-stream" in stream.headers["content-type"]
        assert (
            'event: progress\ndata: {"type":"progress","value":42}\n\n' in stream.text
        )
        assert stream.text.endswith("event: end\ndata: null\n\n")
        broken = client.get("/watch/2?fail=true")
        assert "event: error" in broken.text
        assert "project_name_taken" in broken.text
        assert "private details" not in broken.text
        assert "event: end" not in broken.text


def test_external_method_is_private_by_default() -> None:
    with pytest.raises(DefinitionError, match="requires=public"):
        create_app(Application(Hidden))


def test_path_requires_declared_inputs() -> None:
    with pytest.raises(DefinitionError, match="item_id"):
        create_app(Application(Invalid))


def test_duplicate_shape_fails_before_start() -> None:
    with pytest.raises(DefinitionError, match="Duplicate binding"):
        create_app(Application(SamePath))


def test_server_can_skip_workers() -> None:
    state: list[str] = []
    app = Application(Background, instance(list[str], state))
    with TestClient(create_app(app, workers=False)) as client:
        assert client.get("/openapi.json").status_code == 200
    assert not state
    with TestClient(create_app(app)) as client:
        assert client.get("/openapi.json").status_code == 200
    assert state == ["ran"]
