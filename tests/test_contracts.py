import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Header
from pydantic import BaseModel, Field

from canon import Application, Channel, Feature, contract, inject, public, startup
from canon.contracts import Manifest, export, project
from canon.errors import Conflict
from canon.integrations import http, mcp, webrtc, ws
from canon.integrations.webrtc import Peer


class Status(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class NewProject(BaseModel):
    display_name: str
    description: str | None = None


class Project(BaseModel):
    id: UUID
    created_at: datetime
    price: Decimal
    status: Status


class LimitReached(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Limit:
    limit: int


class PrivateService:
    pass


class Projects(Feature, name="workspace.projects", requires=public):
    service = inject(PrivateService)

    @ws.method()
    @http.post("/projects/{owner_id}")
    @mcp.tool(description="Create a project.")
    @contract(raises=[Conflict(LimitReached, data=Limit)])
    def create(
        self,
        owner_id: UUID,
        body: NewProject,
        trace_key: Annotated[str, Header()],
        status: Status = Status.OPEN,
    ) -> Project:
        raise AssertionError

    @contract()
    def hidden(self) -> None:
        pass


class Streams(Feature, requires=public):
    @http.sse("/events")
    async def events(self) -> AsyncIterator[Project]:
        raise AssertionError
        yield

    @ws.connect("/terminal")
    async def terminal(self, channel: Channel[NewProject, Project]) -> None:
        pass

    @webrtc.connect("/view", video=webrtc.Send())
    async def view(self) -> AsyncIterator[Peer]:
        raise AssertionError
        yield


@startup
def must_not_start() -> None:
    raise AssertionError


def test_manifest_round_trip_is_static_and_private() -> None:
    app = Application(Projects, Streams, must_not_start, name="browserplane")
    manifest = export(app)
    encoded = manifest.render()
    assert Manifest.model_validate_json(encoded) == manifest
    assert export(app).render() == encoded
    assert "PrivateService" not in encoded
    assert "hidden" not in encoded
    assert len(manifest.methods) == 4
    create = manifest.methods[0]
    assert create.name == "workspace.projects.create"
    assert [item.location for item in create.inputs] == [
        "path",
        "body",
        "header",
        "query",
    ]
    assert create.inputs[2].wire_name == "trace-key"
    assert not create.inputs[-1].required
    assert [item.transport for item in create.bindings] == ["ws", "http", "mcp"]
    assert create.bindings[-1].name == create.name
    assert create.errors[0].data == {"$ref": "#/schemas/Limit"}
    assert create.output == {"$ref": "#/schemas/Project"}
    assert manifest.schemas["Project"]["properties"]["price"]["format"] == "decimal"


def test_channel_and_peer_export_preserve_direction() -> None:
    document = export(Application(Streams))
    stream, channel, peer = document.methods
    assert channel.incoming == {"$ref": "#/schemas/NewProject"}
    assert channel.output == stream.output
    assert peer.bindings[0].video == "sendonly"
    assert peer.bindings[0].offerer == "browser"


def test_public_projections_use_only_selected_bindings() -> None:
    document = export(Application(Projects, Streams))
    openrpc = json.loads(project(document, "openrpc"))
    tools = json.loads(project(document, "mcp"))
    video = json.loads(project(document, "webrtc"))
    assert [item["name"] for item in openrpc["methods"]] == [
        "workspace.projects.create"
    ]
    assert (
        openrpc["methods"][0]["result"]["schema"]["$ref"]
        == "#/components/schemas/Project"
    )
    assert tools["bindings"][0]["description"] == "Create a project."
    assert video["bindings"][0]["path"] == "/view"


class Notifications(Feature, requires=public):
    @ws.stream("/updates")
    async def updates(self) -> AsyncIterator[Project]:
        raise AssertionError
        yield


def test_openrpc_follows_event_references_without_leaking_other_transports() -> None:
    manifest = export(Application(Notifications, Streams))
    document = json.loads(project(manifest, "openrpc"))
    assert set(document["components"]["schemas"]) == {"Project", "Status"}
    assert document["methods"][0]["x-canon-event"] == {
        "$ref": "#/components/schemas/Project"
    }
    assert document["components"]["schemas"]["Project"]["properties"]["status"] == {
        "$ref": "#/components/schemas/Status"
    }
    assert "open" not in document["x-canon-streams"]
    assert manifest.methods[0].output == {"$ref": "#/schemas/Project"}


class Folder(BaseModel):
    kind: Literal["folder"]
    children: list["Folder"]
    label: str = "#/schemas/Folder"


class File(BaseModel):
    kind: Literal["file"]


class Directory(Feature, requires=public):
    @ws.stream()
    async def files(
        self,
    ) -> AsyncIterator[Annotated[Folder | File, Field(discriminator="kind")]]:
        yield File(kind="file")


def test_openrpc_relocates_recursive_schema_and_discriminator_references_only() -> None:
    manifest = export(Application(Directory))
    document = json.loads(project(manifest, "openrpc"))
    event = document["methods"][0]["x-canon-event"]
    assert event["discriminator"]["mapping"] == {
        "folder": "#/components/schemas/Folder",
        "file": "#/components/schemas/File",
    }
    folder = document["components"]["schemas"]["Folder"]["properties"]
    assert folder["children"]["items"]["$ref"] == "#/components/schemas/Folder"
    assert folder["label"]["default"] == "#/schemas/Folder"
    assert (
        manifest.methods[0].output["discriminator"]["mapping"]["file"]
        == "#/schemas/File"
    )
