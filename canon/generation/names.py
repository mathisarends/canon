import keyword
import re

from canon.model import DefinitionError, snake_case


def camel(value: str) -> str:
    name = pascal(snake_case(value))
    return name[:1].lower() + name[1:]


def pascal(value: str) -> str:
    words = identifier(value).split("_")
    return "".join(word[:1].upper() + word[1:] for word in words)


def python_name(value: str) -> str:
    return identifier(snake_case(value))


def identifier(value: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_]+", "_", value)
    if not name or not name.strip("_"):
        raise DefinitionError(f"Cannot generate identifier for {value!r}")
    if name[0].isdigit() or name.startswith("_"):
        name = f"field_{name}"
    if keyword.iskeyword(name) or name in {
        "self",
        "options",
        "constructor",
        "prototype",
        "then",
    }:
        return name + "_"
    return name
