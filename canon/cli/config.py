import importlib
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from canon.application import Application
from canon.model import DefinitionError


class _Target(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    app: str
    output: Path


class Client(_Target):
    language: Literal["python", "typescript"]
    standalone: bool = False


type Format = Literal["canon", "openapi", "openrpc", "webrtc", "mcp"]


class Documents(_Target):
    formats: tuple[Format, ...] = Field(min_length=1)


type Target = Client | Documents


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    applications: Mapping[str, str] = Field(default_factory=dict)
    generate: Mapping[str, Target] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> Self:
        source = path if path is not None else Path("canon.toml")
        if path is None and not source.is_file():
            return cls()
        with source.open("rb") as file:
            config = cls.model_validate(tomllib.load(file))
        directory = source.parent
        targets = {
            name: target.model_copy(update={"output": directory / target.output})
            for name, target in config.generate.items()
        }
        paths = {target.output.resolve() for target in targets.values()}
        if len(paths) != len(targets):
            raise DefinitionError(
                "Generation targets must use separate output directories"
            )
        return config.model_copy(update={"generate": targets})

    def resolve(self, target: str | None) -> str:
        if target is None:
            if len(self.applications) != 1:
                raise DefinitionError("Select an application alias or module:attribute")
            return next(iter(self.applications.values()))
        return self.applications.get(target, target)


def load(target: str) -> Application:
    module, separator, name = target.partition(":")
    if not separator or not module or not name:
        raise DefinitionError(
            f"Unknown application {target!r}. Expected module:attribute"
        )
    directory = str(Path.cwd())
    if directory not in sys.path:
        sys.path.insert(0, directory)
    source = importlib.import_module(module)
    app = getattr(source, name, None)
    if not isinstance(app, Application):
        raise DefinitionError(f"{target} must be a Canon Application")
    return app
