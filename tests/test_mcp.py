from fastmcp import Client
from pydantic import BaseModel

from canon import Application, Feature, contract, inject, public
from canon.errors import NotFound
from canon.integrations import http, mcp
from canon.testing import instance


class Item(BaseModel):
    id: int
    name: str


class Catalog(Feature, requires=public):
    name = inject(str)

    @mcp.tool(description="Look up an item.")
    @http.get("/items/{id}")
    @contract(raises=[NotFound(KeyError)])
    async def get(self, id: int) -> Item:
        if id < 1:
            raise KeyError("private message")
        return Item(id=id, name=self.name)

    @mcp.tool(name="available")
    def count(self) -> int:
        return 2

    @http.delete("/items/{id}")
    def delete(self, id: int) -> None:
        pass


async def test_real_mcp_client_sees_only_declared_tools() -> None:
    app = Application(Catalog, instance(str, "Orion"))
    server = mcp.create_server(app)
    async with Client(server) as client:
        tools = await client.list_tools()
        by_name = {item.name: item for item in tools}
        assert set(by_name) == {"catalog.get", "available"}
        assert by_name["catalog.get"].description == "Look up an item."
        assert set(by_name["catalog.get"].input_schema["properties"]) == {"id"}
        response = await client.call_tool("catalog.get", {"id": 5})
        assert response.structured_content == {"name": "Orion", "id": 5}
        result = await client.call_tool("available")
        assert result.structured_content == {"result": 2}
        missing = await client.call_tool("catalog.get", {"id": 0}, raise_on_error=False)
        assert missing.is_error
        assert "key" in str(missing.content)
        assert "private message" not in str(missing.content)
