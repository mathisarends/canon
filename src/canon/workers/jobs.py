import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, get_args

from dishka import Scope

from canon.declarations import Worker
from canon.di import Boundary, Graph
from canon.injection import Reference, source_of
from canon.methods.handlers import Handler, functions, handler
from canon.model import DefinitionError


@dataclass(frozen=True, slots=True, kw_only=True)
class Schedule:
    claim: Callable[..., Any] | None = None
    concurrency: int = 1
    interval: timedelta | None = None
    wakeup: type[asyncio.Event] | None = None

    def __call__[F: Callable[..., Any]](self, fn: F) -> F:
        if "__canon_schedule__" in vars(fn):
            raise DefinitionError(f"Duplicate schedule on {fn}")
        vars(fn)["__canon_schedule__"] = self
        return fn


@dataclass(frozen=True, slots=True)
class Job:
    name: str
    worker: type[Worker]
    execute: Handler
    claim: Handler | None
    schedule: Schedule


def jobs(workers: Iterable[type[Worker]], graph: Graph) -> tuple[Job, ...]:
    found: dict[str, Job] = {}
    for worker in workers:
        count = len(found)
        for fn in functions(worker):
            name = getattr(fn, "__name__", "")
            schedule = vars(fn).get("__canon_schedule__")
            if schedule is None and name == "run":
                schedule = Schedule()
            if isinstance(schedule, Schedule):
                key = f"{worker.__name__}.{name}"
                if key in found:
                    raise DefinitionError(f"Duplicate job {key}")
                execute = handler(worker, fn)
                claim = (
                    handler(worker, schedule.claim)
                    if schedule.claim is not None
                    else None
                )
                job = Job(key, worker, execute, claim, schedule)
                _validate(job, graph)
                found[key] = job
        if count == len(found):
            raise DefinitionError(f"{worker.__name__} needs run() or a background job")
    return tuple(found.values())


def _validate(job: Job, graph: Graph) -> None:
    app = Boundary(job.name, Scope.APP)
    schedule = job.schedule
    for field in job.execute.fields:
        graph.require(source_of(field.source), app)
    for value in (schedule.concurrency, schedule.interval):
        if isinstance(value, Reference):
            graph.require(source_of(value), app)
    if schedule.wakeup is not None:
        graph.require(schedule.wakeup, app)
    scope = Scope.APP if schedule.interval is None else Scope.REQUEST
    for field in job.execute.injected:
        graph.require(source_of(field.source), Boundary(job.name, scope))
    if job.claim is None:
        if job.execute.inputs:
            raise DefinitionError(f"{job.name} has unbound inputs")
        return
    _consumer(job, graph, job.claim)


def _consumer(job: Job, graph: Graph, claim: Handler) -> None:
    if claim.inputs or len(job.execute.inputs) != 1:
        raise DefinitionError(f"{job.name} must consume one claimed value")
    expected = job.execute.inputs[0].annotation
    types = get_args(claim.output)
    if not (len(types) == 2 and type(None) in types and expected in types):
        raise DefinitionError(f"{job.name} claim must return {expected} | None")
    for field in claim.injected:
        graph.require(source_of(field.source), Boundary(job.name, Scope.REQUEST))
