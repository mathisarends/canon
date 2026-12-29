from canon import Application, Worker, inject
from canon.integrations.background import every
from canon.integrations.logging import Logging
from canon.integrations.telemetry import Telemetry

from .providers import QueueProvider
from .queue import RunQueue
from .settings import RunSettings
from .storage import database, prepare


class Scheduler(Worker):
    settings = inject(RunSettings)

    @every(settings.reap_interval)
    async def reap(self, queue: RunQueue = inject()) -> None:
        await queue.reap()


app = Application(
    database,
    Logging(),
    Telemetry(),
    QueueProvider(),
    prepare,
    Scheduler,
    name="browser-scheduler",
)
