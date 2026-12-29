from dishka import (
    Provider,
    Scope,
    provide,  # pyright: ignore[reportUnknownVariableType] -- Dishka leaves descriptor overloads unparameterized.
)

from .queue import RunQueue
from .service import AgentRunService


class RunProvider(Provider):
    scope = Scope.APP

    runs = provide(AgentRunService)


class QueueProvider(Provider):
    scope = Scope.APP

    queue = provide(RunQueue)
