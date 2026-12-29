from pydantic import AnyHttpUrl, BaseModel, Field


class BrowserTask(BaseModel):
    instruction: str = Field(max_length=8000)
    start_url: AnyHttpUrl | None


class BrowserResult(BaseModel):
    output: str
