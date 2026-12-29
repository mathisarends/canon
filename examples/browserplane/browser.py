from canon import Application, Feature, public
from canon.integrations import http
from canon.integrations.logging import Logging
from canon.integrations.telemetry import Telemetry

from .commands import BrowserResult, BrowserTask


class Health(Feature, requires=public):
    @http.get("/ready")
    def ready(self) -> bool:
        return True


class Browser(Feature, requires=public):
    @http.post("/inspect")
    async def inspect(self, body: BrowserTask) -> BrowserResult:
        origin = body.start_url.host if body.start_url is not None else "demo"
        return BrowserResult(output=f"{origin}: {body.instruction}")


app = Application(
    Logging(exclude_success=[Health.ready]),
    Telemetry(),
    Health,
    Browser,
    name="browser-worker",
)
