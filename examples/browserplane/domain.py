from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class AgentRunNotFoundError(Exception):
    pass


class UnknownAgentError(Exception):
    pass


class AgentRunConflictError(Exception):
    pass


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        return self in {RunStatus.SUCCEEDED, RunStatus.CANCELLED, RunStatus.FAILED}


@dataclass(frozen=True, slots=True, kw_only=True)
class SubmitRunCommand:
    owner_id: UUID
    run_id: UUID
    agent: str
    instruction: str
    start_url: str | None
