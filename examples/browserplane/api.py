from canon import Application
from canon.integrations.logging import Logging
from canon.integrations.telemetry import Telemetry

from .providers import RunProvider
from .runs import AgentRuns
from .storage import database, prepare

app = Application(
    database,
    Logging(),
    Telemetry(),
    RunProvider(),
    prepare,
    AgentRuns,
    name="browser-backend",
)
