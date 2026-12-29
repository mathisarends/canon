import os
from typing import Any

import uvicorn

from canon.cli.config import load
from canon.integrations.fastapi import create_app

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
        uvicorn.run(api, host=host, port=port)
