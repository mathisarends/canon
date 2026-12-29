from dataclasses import dataclass
from pathlib import Path

from canon.contracts.models import Manifest
from canon.model import DefinitionError

from .output import write_assets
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
    return Result(write_assets(output, assets, check=check))
