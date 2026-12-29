import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from dishka import AsyncContainer

from canon.access import Gate, Mode, Override
from canon.di.resolve import Resolver
from canon.errors import Failure, Problem
from canon.methods.guards import Branch, Check, Rule


class Denied(Failure):
    pass


class Identities:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.values: dict[Gate, object] = {}


class Admission:
    def __init__(
        self,
        values: Mapping[str, Any],
        context: Mapping[Any, Any],
        overrides: tuple[Override, ...],
        *,
        identities: Identities | None = None,
    ) -> None:
        self._values = values
        self.context = dict(context)
        self._cache: dict[tuple[Gate, tuple[object, ...]], Any] = {}
        self._overrides = {item.gate: item.value for item in overrides}
        self.expires: datetime | None = None
        self._identities = identities

    async def check(self, rule: Rule, request: AsyncContainer) -> None:
        match rule:
            case None:
                return
            case Check():
                await self._gate(rule, request)
            case Branch(mode=Mode.ALL):
                await self.check(rule.left, request)
                await self.check(rule.right, request)
            case Branch():
                previous = self.context.copy()
                expiry = self.expires
                try:
                    await self.check(rule.left, request)
                except Denied:
                    self.context.clear()
                    self.context.update(previous)
                    self.expires = expiry
                    await self.check(rule.right, request)

    async def _gate(self, check: Check, request: AsyncContainer) -> None:
        gate = check.gate
        key = (gate, check.arguments)
        if gate in self._overrides:
            value = self._overrides[gate]
        elif key in self._cache:
            value = self._cache[key]
        elif (
            gate.authenticated
            and self._identities is not None
            and not check.target.inputs
        ):
            async with self._identities.lock:
                if gate not in self._identities.values:
                    resolver = Resolver(request, self.context)
                    self._identities.values[gate] = await resolver.call(
                        check.target, self._values
                    )
                value = self._identities.values[gate]
        else:
            resolver = Resolver(request, self.context)
            value = await resolver.call(
                check.target, self._values, arguments=check.arguments
            )
            self._cache[key] = value
        if check.target.output is bool:
            if value is not True:
                raise Denied(_denial(gate))
        elif value is None:
            raise Denied(_denial(gate))
        else:
            self.context[check.target.output] = value
        if gate.expires_at is not None:
            self._expire(gate.expires_at(value))

    def _expire(self, expiry: datetime | None) -> None:
        if expiry is None:
            return
        if expiry <= datetime.now(UTC):
            raise expired()
        if self.expires is None or expiry < self.expires:
            self.expires = expiry


def expired() -> Failure:
    return Failure(Problem("credentials_expired", "Credentials expired", 401))


def _denial(gate: Gate) -> Problem:
    if gate.denied is not None:
        return gate.denied.describe(gate.denied.exceptions[0])
    if gate.authenticated:
        return Problem("unauthenticated", "Authentication required", 401)
    return Problem("forbidden", "Forbidden", 403)
