from contextlib import AbstractContextManager, AsyncExitStack

from sqlalchemy import event
from sqlalchemy.engine import ExceptionContext, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncEngine

from canon.observation import Activity, observe, observers


def instrument(engine: AsyncEngine, stack: AsyncExitStack) -> None:
    if not observers():
        return
    queries = _Queries()
    target = engine.sync_engine
    for name, handler in (
        ("before_cursor_execute", queries.start),
        ("after_cursor_execute", queries.finish),
        ("handle_error", queries.failure),
    ):
        event.listen(target, name, handler, named=name != "handle_error")
        stack.callback(event.remove, target, name, handler)


class _Queries:
    def __init__(self) -> None:
        self._active: dict[ExecutionContext, AbstractContextManager[None]] = {}

    def start(
        self,
        *,
        context: ExecutionContext | None,
        **_details: object,
    ) -> None:
        if context is not None:
            span = observe(Activity("database.query", "database"))
            span.__enter__()
            self._active[context] = span

    def finish(
        self,
        *,
        context: ExecutionContext | None,
        **_details: object,
    ) -> None:
        if (
            context is not None
            and (span := self._active.pop(context, None)) is not None
        ):
            span.__exit__(None, None, None)

    def failure(self, info: ExceptionContext) -> None:
        context = info.execution_context
        if (
            context is not None
            and (span := self._active.pop(context, None)) is not None
        ):
            error = info.original_exception
            span.__exit__(type(error), error, error.__traceback__)
