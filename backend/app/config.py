import ipaddress
import re
from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

HOST_NAME = re.compile(r"(?=.*[A-Za-z])[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?")


class Settings(BaseSettings):
    """Application settings. Each value comes from an environment variable with prefix JG_."""

    model_config = SettingsConfigDict(env_prefix="JG_")

    # The value "test" permits the test-only options of app.cli. Only the tests set it.
    env: str = "production"
    database_url: str
    secret_key: str
    # The commit of the code. A test run keeps it. Without it, a test run asks the program git.
    git_version: str = ""
    signing_key_path: str
    ollama_url: str = "http://ollama:11434"
    embed_model: str = "bge-m3"
    # The LLM that makes facts from a query and puts a result into words.
    llm_model: str = "qwen3:1.7b"
    # The time limit in seconds for one answer of the LLM.
    llm_timeout: float = Field(default=60, gt=0)
    # The same limit for a book study. It runs in the worker, and no person waits for it.
    study_llm_timeout: float = Field(default=600, gt=0)
    # The number of verses of other books that the first step of the link search collects.
    study_candidates: int = Field(default=50, ge=1)
    # A public request waits this time for the embedding service. Then the answer tells that the
    # meaning search did not run.
    public_embed_seconds: float = Field(default=3, gt=0)
    # The address of the optional Neo4j copy, for example bolt://neo4j:7687. Empty: the copy is off.
    neo4j_url: str = ""
    neo4j_password: str = ""
    storage_dir: str = "/data/files"
    # The number of requests that the api does at the same time. Each one has a thread and a
    # database connection. The other requests wait for their turn.
    api_threads: int = Field(default=20, ge=1)
    cookie_secure: bool = False
    # The two OCR engines. Write each one as module:name.
    ocr_engine_a: str = "app.modules.ocr.engines:tesseract_a"
    ocr_engine_b: str = "app.modules.ocr.engines:tesseract_b"
    # The class that analyzes the words of a text. Write it as module:name.
    word_analyzer: str = "app.modules.words.analyzer:DictionaryAnalyzer"
    # Comma-separated list of host names, addresses, and networks (CIDR).
    # Only these hosts can set X-Forwarded-For. docker-compose.yml sets the name of the service web.
    # Do not trust a full private network: its clients could set their address.
    trusted_proxies: Annotated[list[str], NoDecode] = ["127.0.0.1/32"]

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def split_proxies(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("trusted_proxies")
    @classmethod
    def check_proxies(cls, value: list[str]) -> list[str]:
        # Without a proxy, all the users behind the web container share one rate limit.
        if not value:
            raise ValueError(
                "JG_TRUSTED_PROXIES is empty. Write the name or the address of a proxy."
            )
        for part in value:
            if HOST_NAME.fullmatch(part):
                continue
            try:
                ipaddress.ip_network(part, strict=False)
            except ValueError as error:
                raise ValueError(
                    f"JG_TRUSTED_PROXIES has an incorrect value: {part}. "
                    "Use a host name, an address, or a network, for example 10.1.0.0/16."
                ) from error
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
