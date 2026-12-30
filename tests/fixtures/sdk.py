import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from dishka import Provider, Scope
from fastapi import Body, Header, Query
from pydantic import BaseModel, ConfigDict, Field

from canon import Application, Channel, Feature, contract, gate, inject, public
from canon.errors import Conflict, NotFound
from canon.integrations import http, mcp, webrtc, ws
from canon.integrations.webrtc import Peer


class Status(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class CreateProject(BaseModel):
    display_name: str
    description: str | None = "default"


class Panel(BaseModel):
    model_config = ConfigDict(extra="allow")

    panel_id: int


class Layout(BaseModel):
    model_config = ConfigDict(extra="allow")

    panels: list[Panel]
    schema_version: int = Field(alias="schemaVersion")


class Project(BaseModel):
    project_id: UUID
    created_at: datetime
    price: Decimal
    status: Status
    display_name: str
    description: str | None


class ProjectLimitReached(Exception):
    def __init__(self) -> None:
        super().__init__("private")
        self.limit = 3


@dataclass(frozen=True, slots=True)
class Limit:
    limit: int


class Started(BaseModel):
    kind: Literal["started"] = "started"
    worker_id: int


class Finished(BaseModel):
    kind: Literal["finished"] = "finished"
    item_count: int
    result_name: str = Field(serialization_alias="resultName")


projects = http.prefix("/projects")


class Projects(Feature, name="workspace.projects", requires=public):
    @projects.post("/{project_id}")
    @ws.method()
    @contract(raises=[Conflict(ProjectLimitReached, data=Limit)])
    async def create(self, project_id: UUID, body: CreateProject) -> Project:
        if body.display_name == "full":
            raise ProjectLimitReached
        return Project(
            project_id=project_id,
            display_name=body.display_name,
            description=body.description,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            price=Decimal("3.01"),
            status=Status.OPEN,
        )

    @http.put("/layout")
    def save_layout(self, layout: Layout) -> Layout:
        return layout

    @projects.patch()
    def rename(
        self,
        body: Annotated[CreateProject, Body(embed=True, alias="project")],
        trace_key: Annotated[str, Header(alias="X-Trace")],
        owner_id: Annotated[int, Query(alias="owner")],
    ) -> str:
        return f"{body.display_name}:{trace_key}:{owner_id}"

    @http.sse("/events")
    @ws.stream()
    async def events(self) -> AsyncIterator[int]:
        yield 1
        yield 2

    @http.sse("/changes")
    async def changes(self) -> AsyncIterator[Started | Finished]:
        yield Started(worker_id=42)
        yield Finished(item_count=5, result_name="final")

    @http.post("/upload")
    async def upload(self, file: http.Upload) -> int:
        return len(await file.read())

    @http.get("/file")
    def file(self) -> http.Response:
        return http.Response(b"\xff\x00", media_type="application/octet-stream")

    @projects.get()
    async def list(self) -> list[Project]:
        return []

    @mcp.tool()
    async def secret_tool(self) -> int:
        return 2

    @ws.method()
    async def count(self, limit: int = 2) -> int:
        return limit

    @ws.stream()
    async def messages(self) -> AsyncIterator[str]:
        yield "hello"

    @ws.connect("/terminal")
    async def terminal(self, channel: Channel[int, str]) -> None:
        async for message in channel:
            await channel.send(str(message))

    @webrtc.connect("/view", video=webrtc.Send())
    async def view(self) -> AsyncIterator[Peer]:
        raise AssertionError
        yield


@dataclass(frozen=True, slots=True)
class Target:
    browser_id: int


class UnknownTarget(Exception):
    pass


class BrowserAccess(Feature):
    @gate(raises=[NotFound(UnknownTarget)])
    def allowed(self, browser_id: int) -> Target:
        if browser_id <= 0:
            raise UnknownTarget
        return Target(browser_id)

    @gate()
    def positive(self, seq: int) -> bool:
        return seq >= 0


class Attachment:
    def __init__(self, target: Target) -> None:
        self.target = target
        self.fast = asyncio.Event()
        self.sent = asyncio.Event()
        self.stopped = asyncio.Event()


class Resources(Provider):
    def __init__(self) -> None:
        super().__init__(scope=Scope.SESSION)
        self.provide(Attachment)


browser = ws.Session("/browser/{browser_id}", requires=BrowserAccess.allowed)


class Browser(Feature):
    attachment = inject(Attachment)

    @browser.method()
    @contract(requires=BrowserAccess.positive)
    async def identify(self, seq: int, connection: ws.Connection = inject()) -> str:
        if seq == 1:
            await self.attachment.sent.wait()
        if seq == 2:
            self.attachment.fast.set()
        if seq == 3:
            await self.attachment.stopped.wait()
        return f"{connection.id}:{seq}"

    @browser.method()
    @contract(raises=[Conflict(ProjectLimitReached, data=Limit)])
    def fail(self) -> None:
        raise ProjectLimitReached

    @browser.method()
    async def disconnect(self, connection: ws.Connection = inject()) -> None:
        await connection.revoke()

    @browser.stream()
    async def events(self) -> AsyncIterator[int]:
        try:
            yield self.attachment.target.browser_id
            await self.attachment.fast.wait()
            yield 42
            self.attachment.sent.set()
            await asyncio.Event().wait()
        finally:
            self.attachment.stopped.set()


class Keyboard(Feature, name="browser.keyboard"):
    @browser.method()
    def target(self, selected: Target = inject()) -> int:
        return selected.browser_id


app = Application(Projects, Browser, Keyboard, Resources(), name="browserplane")
