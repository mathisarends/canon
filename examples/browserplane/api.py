from dishka import (
    Provider,
    Scope,
    provide,  # pyright: ignore[reportUnknownVariableType] -- Dishka leaves descriptor overloads unparameterized.
)

from canon import Application
from canon.integrations.logging import Logging
from canon.integrations.telemetry import Telemetry

from .runs import AgentRuns
from .service import AgentRunService
from .storage import database, prepare


class RunProvider(Provider):
    scope = Scope.APP

    runs = provide(AgentRunService)


app = Application(
    database,
    Logging(),
    Telemetry(),
    RunProvider(),
    prepare,
    AgentRuns,
    name="browser-backend",
)
