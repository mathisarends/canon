from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import cached_property

from dishka import AsyncContainer, Provider, Scope

from .access import Override
from .declarations import Feature, Worker
from .di import Graph
from .di.planning import context_types, validate_methods
from .di.sources import combine, constant, sources
from .lifecycle import ApplicationInfo, Hook, Integration, Resources, Shutdown
from .methods import Method, methods
from .model import DefinitionError
from .observation import Activity, Observer, activate, observe
from .workers import Workloads
from .workers.jobs import Job, jobs

type Component = type[Feature] | type[Worker] | Integration | Provider | Hook


@dataclass(frozen=True, slots=True)
class Runtime:
    container: AsyncContainer
    shutdown: Shutdown
    plan: Plan
    observers: tuple[Observer, ...]

    def workers(self, *, stop_on_completion: bool = True) -> Workloads:
        return Workloads(
            self.container,
            self.shutdown,
            self.plan.workers,
            stop_on_completion=stop_on_completion,
        )


@dataclass(frozen=True, slots=True)
class Plan:
    info: ApplicationInfo
    methods: tuple[Method, ...]
    integrations: tuple[Integration, ...]
    hooks: tuple[Hook, ...]
    workers: tuple[Job, ...]
    graph: Graph
    overrides: tuple[Override, ...]


class Application:
    def __init__(
        self,
        *components: Component,
        name: str = "application",
        version: str | None = None,
    ) -> None:
        self.components = components
        self.info = ApplicationInfo(name, version)
        self._overrides: tuple[Provider | Override, ...] = ()

    def override(self, *overrides: Provider | Override) -> Application:
        result = Application(
            *self.components, name=self.info.name, version=self.info.version
        )
        result._overrides = (*self._overrides, *overrides)
        return result

    @cached_property
    def plan(self) -> Plan:
        items = _Components()
        for component in self.components:
            items.add(component)
        return items.compile(self.info, self._overrides)

    async def run(self) -> None:
        if not self.plan.workers:
            raise DefinitionError("No workers registered")
        async with self.open() as runtime, runtime.workers():
            await runtime.shutdown.wait()

    @asynccontextmanager
    async def open(self) -> AsyncGenerator[Runtime, None]:
        plan = self.plan
        async with AsyncExitStack() as stack:
            observers: list[Observer] = []
            for item in sorted(plan.integrations, key=lambda item: item.priority):
                observer = item.install(plan.info, stack)
                if observer is not None:
                    observers.append(observer)
            stack.enter_context(activate(tuple(observers)))
            resources = await stack.enter_async_context(Resources())
            with observe(Activity("application.startup", "application")):
                container = await resources.enter_async_context(plan.graph.container())
                shutdown = await container.get(Shutdown)
                for integration in plan.integrations:
                    await integration.start(container, resources)
                await plan.graph.prepare(container)
                for hook in plan.hooks:
                    await hook.start(container, resources)
            try:
                yield Runtime(container, shutdown, plan, tuple(observers))
            finally:
                shutdown.request()


class _Components:
    def __init__(self) -> None:
        self._features: list[type[Feature]] = []
        self._workers: list[type[Worker]] = []
        self._providers: list[Provider] = []
        self._integrations: list[Integration] = []
        self._hooks: list[Hook] = []

    def add(self, component: Component) -> None:
        match component:
            case Provider():
                self._providers.append(component)
            case Hook():
                self._hooks.append(component)
            case Integration():
                self._integrations.append(component)
                self._providers.extend(component.providers())
            case type() if issubclass(component, Feature):
                self._features.append(component)
            case type() if issubclass(component, Worker):
                self._workers.append(component)
            case _:
                raise DefinitionError(f"Unsupported component {component!r}")

    def compile(
        self, info: ApplicationInfo, overrides: tuple[Provider | Override, ...]
    ) -> Plan:
        operations = methods(self._features)
        providers = tuple(item for item in overrides if isinstance(item, Provider))
        gates = tuple(item for item in overrides if isinstance(item, Override))
        defaults = Provider(scope=Scope.APP)
        defaults.provide(Shutdown)
        self._providers.extend((defaults, constant(ApplicationInfo, info)))
        combined = combine(tuple(self._providers), providers)
        graph = Graph(combined, context_types(operations))
        workloads = jobs(self._workers, graph)
        validate_methods(
            graph, operations, gates, integrations=tuple(self._integrations)
        )
        for integration in self._integrations:
            integration.validate(graph)
        for hook in self._hooks:
            hook.validate(graph)
        for provider in providers:
            for source in sources(provider):
                if source.target not in graph.used:
                    raise DefinitionError(f"Ineffective override: {source.target}")
        graph.validate()
        return Plan(
            info,
            operations,
            tuple(self._integrations),
            tuple(self._hooks),
            workloads,
            graph,
            gates,
        )
