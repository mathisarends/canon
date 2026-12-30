from collections.abc import Mapping
from itertools import product

from pydantic.json_schema import JsonSchemaValue

from canon.access import BearerToken, Mode
from canon.methods import Method
from canon.methods.guards import Branch, Check, Rule
from canon.model import DefinitionError


class Security:
    def __init__(self, names: Mapping[str, str]) -> None:
        self._names = names
        self.schemes: dict[str, JsonSchemaValue] = {}

    def describe(self, method: Method, operation: JsonSchemaValue) -> None:
        alternatives = self._requirements(method.access)
        if any(alternatives):
            operation["security"] = [
                {name: [] for name in sorted(group)}
                for group in dict.fromkeys(alternatives)
            ]

    def _requirements(self, rule: Rule) -> list[frozenset[str]]:
        if isinstance(rule, Branch):
            left = self._requirements(rule.left)
            right = self._requirements(rule.right)
            if rule.mode == Mode.ANY:
                return left + right
            return list(dict.fromkeys(a | b for a, b in product(left, right)))
        if isinstance(rule, Check):
            cookie = rule.gate.cookie
            if cookie is not None:
                name = self._names.get(cookie.scheme, cookie.name)
                self._register(
                    cookie.scheme, {"type": "apiKey", "in": "cookie", "name": name}
                )
                return [frozenset({cookie.scheme})]
            if BearerToken in rule.target.dependencies:
                self._register("bearer", {"type": "http", "scheme": "bearer"})
                return [frozenset({"bearer"})]
        return [frozenset()]

    def _register(self, key: str, definition: JsonSchemaValue) -> None:
        if self.schemes.setdefault(key, definition) != definition:
            raise DefinitionError(f"Conflicting security scheme {key}")


def bearer_challenge(method: Method) -> bool:
    cookies = False
    for check in method.checks:
        if BearerToken in check.target.dependencies:
            return True
        if check.gate.cookie is not None:
            cookies = True
    return not cookies
