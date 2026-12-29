from datetime import timedelta

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BROWSERPLANE_")

    database_url: str = "sqlite+aiosqlite:///browserplane.sqlite3"
    poll_interval: timedelta = Field(
        default=timedelta(milliseconds=250), gt=timedelta(0)
    )
    max_concurrent_runs: int = Field(default=2, gt=0)
    lease_duration: timedelta = Field(default=timedelta(seconds=30), gt=timedelta(0))
    drain_timeout: timedelta = Field(default=timedelta(seconds=10), ge=timedelta(0))
    reap_interval: timedelta = Field(default=timedelta(seconds=5), gt=timedelta(0))
    browser_url: str = "http://127.0.0.1:8001"
