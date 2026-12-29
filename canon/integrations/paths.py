import re

from canon.model import DefinitionError

_PARAMETER = re.compile(r"\{([a-zA-Z_]\w*)\}")


def template(path: str, inputs: tuple[str, ...], name: str) -> str:
    if not path.startswith("/") or path.startswith("//") or "?" in path or "#" in path:
        raise DefinitionError(f"Invalid path for {name}: {path}")
    parameters = _PARAMETER.findall(path)
    if len(set(parameters)) != len(parameters):
        raise DefinitionError(f"Repeated path parameter on {name}")
    for param in parameters:
        if param not in inputs:
            raise DefinitionError(f"{name} has no input for path parameter {param}")
    result = normalized(path)
    if "{" in result or "}" in result:
        raise DefinitionError(f"Invalid path parameter in {path}")
    return result


def normalized(path: str) -> str:
    return _PARAMETER.sub(":", path)
