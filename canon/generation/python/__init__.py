import shutil
import subprocess
from importlib.resources import files

from canon.generation.names import pascal
from canon.generation.plan import SDK
from canon.model import DefinitionError

from .client import render_client
from .models import render_errors, render_models

__all__ = ["python_files"]


def python_files(sdk: SDK, *, standalone: bool) -> dict[str, str]:
    assets = {
        "__init__.py": _format(_facade(sdk)),
        "models.py": _format(render_models(sdk)),
        "errors.py": _format(render_errors(sdk)),
        "client.py": _format(render_client(sdk)),
        "py.typed": "",
    }
    source = files("canon.generation.python.transport")
    modules = ["__init__.py", "auth.py", "data.py", "http.py"]
    if sdk.sockets:
        modules.extend(("sockets.py", "session.py"))
    for filename in modules:
        assets["transport/" + filename] = source.joinpath(filename).read_text(
            encoding="utf-8"
        )
    if standalone:
        assets = {f"src/{sdk.package}/{name}": text for name, text in assets.items()}
        assets["pyproject.toml"] = _packaging(sdk)
    return assets


def _facade(sdk: SDK) -> str:
    lines = [
        "from . import models",
        "from .client import " + sdk.name,
        "from .transport.auth import BearerAuth, TokenProvider",
        "from .transport.data import ApiError, InterruptedStreamError",
        "from .transport.data import RequestOptions, UNSET",
    ]
    public = [
        "models",
        sdk.name,
        "BearerAuth",
        "TokenProvider",
        "ApiError",
        "InterruptedStreamError",
        "RequestOptions",
        "UNSET",
    ]
    for connection in sdk.sessions.values():
        lines.append("from .client import " + connection.symbol)
        public.append(connection.symbol)
    for key in sdk.errors:
        name = pascal(key)
        public.append(name)
        lines.append("from .errors import " + name)
    if sdk.sockets:
        lines.append("from .transport.sockets import Channel, SignalingPeer")
        public.extend(("Channel", "SignalingPeer"))
    lines.append(f"__all__ = {sorted(public)!r}")
    return "\n".join(lines)


def _format(source: str) -> str:
    ruff = shutil.which("ruff")
    if ruff is None:
        raise DefinitionError("Python generation requires canon-app[codegen]")
    commands = [
        [
            ruff,
            "check",
            "--isolated",
            "--fix",
            "--select",
            "I,F401",
            "--target-version",
            "py312",
            "-",
        ],
        [ruff, "format", "--isolated", "--target-version", "py312", "-"],
    ]
    for command in commands:
        result = subprocess.run(
            command,
            input=source,
            text=True,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode:
            raise DefinitionError(f"Invalid generated Python: {result.stderr}")
        source = result.stdout
    return source


def _packaging(sdk: SDK) -> str:
    dependencies = ["pydantic>=2.12,<3", "httpx>=0.28,<1"]
    if sdk.sockets:
        dependencies.append("websockets>=15")
    return f"""[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "{sdk.package.replace("_", "-")}"
version = "1.0.0"
requires-python = ">=3.12"
dependencies = {dependencies!r}

[tool.hatch.build.targets.wheel]
packages = ["src/{sdk.package}"]
"""
