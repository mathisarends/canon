from dataclasses import dataclass
from pathlib import Path

from canon.contracts.models import Manifest
from canon.model import DefinitionError

from .plan import SDK
from .python import python_files
from .typescript import typescript_files

__all__ = ["generate"]


@dataclass(frozen=True, slots=True)
class Result:
    changed: tuple[Path, ...]


def generate(
    manifest: Manifest,
    output: Path,
    *,
    language: str,
    standalone: bool = False,
    check: bool = False,
) -> Result:
    sdk = SDK(manifest)
    match language:
        case "python":
            assets = python_files(sdk, standalone=standalone)
        case "typescript":
            assets = typescript_files(sdk, standalone=standalone)
        case _:
            raise DefinitionError(f"Unknown SDK language {language}")
    changed: list[Path] = []
    for name, content in assets.items():
        path = output / name
        if not path.resolve().is_relative_to(output.resolve()):
            raise DefinitionError(f"Output path leaves SDK directory: {path}")
        data = content.replace("\r\n", "\n").encode()
        if path.is_file() and path.read_bytes() == data:
            continue
        changed.append(path)
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return Result(tuple(changed))
