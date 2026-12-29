import os
from typing import Any

import uvicorn

from canon.application import Runtime
from canon.integrations.fastapi import create_app
from canon.model import CanonError

from .config import load

__all__ = ["factory", "serve"]


def factory() -> Any:
    app = load(os.environ["CANON_APPLICATION"])
    return create_app(app)


def serve(target: str, *, host: str, port: int, reload: bool) -> None:
    if reload:
        os.environ["CANON_APPLICATION"] = target
        uvicorn.run(
            "canon.cli.server:factory", factory=True, host=host, port=port, reload=True
        )
    else:
        api = create_app(load(target))
        config = uvicorn.Config(api, host=host, port=port)
        server = _Server(config)
        server.run()
        if not server.started:
            raise CanonError("Server startup failed")
        if server.failure is not None:
            raise CanonError("Background worker failed") from server.failure


class _Server(uvicorn.Server):
    failure: BaseException | None = None

    async def on_tick(self, counter: int) -> bool:
        if await super().on_tick(counter):
            return True
        state = getattr(self.config.app, "state", None)
        runtime: Runtime | None = getattr(state, "canon", None)
        if runtime is None or not runtime.shutdown.requested:
            return False
        self.failure = runtime.shutdown.failure
        return True
