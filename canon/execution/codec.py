from collections.abc import Mapping
from inspect import Parameter
from typing import Any

from pydantic import ConfigDict, TypeAdapter, ValidationError, create_model

from canon.errors import Failure
from canon.methods import Handshake, Method

from .wire import invalid_input

# smelt: open-mapping -- The method signature defines both the argument names and their concrete Python types.
type Arguments = dict[str, object]


class Inputs:
    def __init__(self, method: Method | Handshake) -> None:
        fields: dict[str, Any] = {}
        for param in method.parameters:
            default = ... if param.default is Parameter.empty else param.default
            fields[param.name] = (param.annotation, default)
        config = ConfigDict(extra="forbid")
        self.inputs = create_model("Arguments", __config__=config, **fields)

    def handshake(self, query: Mapping[str, str], path: Mapping[str, Any]) -> Arguments:
        declared = self.inputs.model_fields
        supplied = {key: value for key, value in query.items() if key in declared}
        return self.parse({**supplied, **path})

    def parse(self, values: Mapping[str, Any]) -> Arguments:
        try:
            model = self.inputs.model_validate(values)
        except ValidationError as error:
            raise Failure(invalid_input()) from error
        return dict(model)


class Codec(Inputs):
    def __init__(self, method: Method) -> None:
        super().__init__(method)
        self.output = TypeAdapter[Any](method.output)

    def serialize(self, value: Any) -> Any:
        item = self.output.validate_python(value)
        return self.output.dump_python(item, mode="json", by_alias=True)
