import json
import re
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

from pydantic import TypeAdapter

from canon.model import DefinitionError

_INDEX = ".canon-files.json"
_FILES_ADAPTER = TypeAdapter(dict[str, str])
_ARTIFACT = re.compile(
    r"(?:src/(?:[A-Za-z0-9_]+_client/)?)?"
    r"(?:(?:__init__|client|models|errors)\.py|py\.typed|"
    r"(?:index|codec|models|errors|client)\.ts|"
    r"transport/(?:(?:__init__|auth|data|http|session|sockets)\.py|"
    r"(?:auth|http|session|sockets|values|webrtc)\.ts))"
    r"|(?:package\.json|tsconfig\.json|pyproject\.toml)"
    r"|(?:canon|openapi|openrpc|webrtc|mcp)\.json"
)


def write_assets(
    output: Path, assets: Mapping[str, str], *, check: bool
) -> tuple[Path, ...]:
    root = output.resolve()
    index = _safe(root, _INDEX)
    previous = (
        _FILES_ADAPTER.validate_json(index.read_bytes()) if index.is_file() else {}
    )
    contents = {
        key: value.replace("\r\n", "\n").encode() for key, value in assets.items()
    }
    hashes = {name: sha256(value).hexdigest() for name, value in contents.items()}
    text = json.dumps(hashes, sort_keys=True, indent=2)
    contents[_INDEX] = (text + "\n").encode()
    obsolete = _obsolete(root, previous, contents, check=check)
    updates: dict[Path, bytes] = {}
    for name, value in contents.items():
        path = _safe(root, name)
        if path.is_file():
            original = path.read_bytes()
            if original.replace(b"\r\n", b"\n") == value:
                continue
            if original and not check and name != _INDEX and name not in previous:
                raise DefinitionError(
                    f"Refusing to overwrite an unrelated file: {path}"
                )
        updates[path] = value
    if not check:
        for path in obsolete:
            path.unlink()
        for path, data in updates.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    return tuple(output / path.relative_to(root) for path in [*updates, *obsolete])


def _obsolete(
    root: Path,
    previous: Mapping[str, str],
    current: Mapping[str, bytes],
    *,
    check: bool,
) -> list[Path]:
    obsolete: list[Path] = []
    for name in sorted(previous.keys() - current.keys()):
        path = _safe(root, name)
        if not path.is_file():
            continue
        data = path.read_bytes().replace(b"\r\n", b"\n")
        if not check and sha256(data).hexdigest() != previous[name]:
            raise DefinitionError(f"Obsolete generated file has local changes: {path}")
        obsolete.append(path)
    return obsolete


def _safe(root: Path, name: str) -> Path:
    if name != _INDEX and _ARTIFACT.fullmatch(name) is None:
        raise DefinitionError(f"Unexpected generated file name: {name}")
    path = root / name
    if path.resolve() != path or path.is_symlink() or path.is_dir():
        raise DefinitionError(f"Invalid generated file path: {path}")
    return path
