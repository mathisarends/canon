from collections.abc import AsyncIterator
from http import HTTPStatus
from uuid import UUID, uuid4

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field

from canon import Feature, contract, event, inject, public
from canon.integrations import http, ws

from . import errors
from .domain import RunStatus, SubmitRunCommand
from .service import AgentRunService


class SubmitAgentRunRequest(BaseModel):
    owner_id: UUID
    agent: str = Field(min_length=1, max_length=64)
    instruction: str = Field(default="", max_length=8000)
    start_url: AnyHttpUrl | None = None
    run_id: UUID | None = None

    def to_command(self) -> SubmitRunCommand:
        return SubmitRunCommand(
            owner_id=self.owner_id,
            agent=self.agent,
            instruction=self.instruction,
            start_url=str(self.start_url) if self.start_url is not None else None,
            run_id=self.run_id if self.run_id is not None else uuid4(),
        )


class AgentRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    run_id: UUID
    owner_id: UUID
    agent: str
    status: RunStatus
    output: str | None


@event("status")
class RunEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: int
    run_id: UUID
    status: RunStatus


agent_runs = http.prefix("/agent-runs")
agent_run = agent_runs.prefix("/{run_id}")


class AgentRuns(Feature, requires=public):
    runs = inject(AgentRunService)

    @agent_runs.post(status_code=HTTPStatus.ACCEPTED)
    @contract(raises=[errors.unknown_agent, errors.conflict])
    async def submit(self, body: SubmitAgentRunRequest) -> AgentRunResponse:
        run = await self.runs.submit(body.to_command())
        return AgentRunResponse.model_validate(run)

    @agent_run.get()
    @contract(raises=[errors.not_found])
    async def get(self, run_id: UUID, owner_id: UUID) -> AgentRunResponse:
        run = await self.runs.get(run_id, owner_id)
        return AgentRunResponse.model_validate(run)

    @agent_run.delete()
    @contract(raises=[errors.not_found])
    async def cancel(self, run_id: UUID, owner_id: UUID) -> AgentRunResponse:
        run = await self.runs.cancel(run_id, owner_id)
        return AgentRunResponse.model_validate(run)

    @agent_run.sse("/events")
    @ws.stream()
    @contract(raises=[errors.not_found])
    async def events(
        self, run_id: UUID, owner_id: UUID, after: int = 0
    ) -> AsyncIterator[RunEvent]:
        async for change in self.runs.events(run_id, owner_id, after):
            yield RunEvent.model_validate(change)
