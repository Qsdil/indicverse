from functools import lru_cache
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings. Each value comes from an environment variable with prefix JG_."""

    model_config = SettingsConfigDict(env_prefix="JG_")

    # The value "test" permits the test-only options of app.cli. Only the tests set it.
    env: str = "production"
    database_url: str
    secret_key: str
    signing_key_path: str
    ollama_url: str = "http://ollama:11434"
    embed_model: str = "bge-m3"
    storage_dir: str = "/data/files"
    cookie_secure: bool = False
    # Comma-separated CIDR list. Only these hosts can set X-Forwarded-For (Ruling R4).
    trusted_proxies: Annotated[list[str], NoDecode] = [
        "127.0.0.1/32",
        "172.16.0.0/12",
        "10.0.0.0/8",
        "192.168.0.0/16",
    ]

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def split_proxies(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
