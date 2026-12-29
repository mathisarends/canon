import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from canon.workers.jobs import Schedule

__all__ = ["consume", "every", "listener"]


def listener() -> Schedule:
    return Schedule()


def every(interval: timedelta) -> Schedule:
    return Schedule(interval=interval)


def consume(
    claim: Callable[..., Any],
    *,
    concurrency: int = 1,
    poll: timedelta = timedelta(seconds=1),
    wakeup: type[asyncio.Event] | None = None,
) -> Schedule:
    return Schedule(claim=claim, concurrency=concurrency, interval=poll, wakeup=wakeup)
