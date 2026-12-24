"""The one client for the local LLM, and the loader of the prompt files.

The instructions come from a prompt file and go in the system message. The data of the user
goes in a separate message as JSON. It is never a part of the instructions.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel

from app.config import get_settings

PROMPTS = Path(__file__).resolve().parent / "prompts"

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")


class LlmError(Exception):
    """The LLM gave no usable answer."""


class LlmUnavailable(LlmError):
    """The LLM service cannot be reached, is too slow, or gave an error."""


class LlmTimeout(LlmUnavailable):
    """The LLM service took the request, but its answer was not complete in time."""


# After this number of time limits, a job does not try again (Ruling K101).
MAX_TIMEOUTS = 3


class LlmBadOutput(LlmError):
    """The answer of the LLM is not usable, also after one repeat."""


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    text: str


def load_prompt(name: str) -> Prompt:
    """Read prompts/<name>.md. The first line is "version: N"."""
    first, _, rest = (PROMPTS / f"{name}.md").read_text(encoding="utf-8").partition("\n")
    key, _, number = first.partition(":")
    if key != "version":
        raise ValueError(f"The first line of the prompt {name} must be 'version: N'.")
    return Prompt(name, int(number), rest.strip())


class LlmClient(Protocol):
    def complete_json(self, prompt: Prompt, data: dict[str, Any], schema: type[T]) -> T: ...

    def complete_text(self, prompt: Prompt, data: dict[str, Any]) -> str: ...


def _no_thinking(text: str) -> str:
    """Remove the thinking text of a reasoning model."""
    return text.rpartition("</think>")[2].partition("<think>")[0].strip()


def _not_empty(text: str) -> str:
    if not text:
        raise ValueError("The answer is empty.")
    return text


class _BaseLlm:
    def _chat(self, messages: list[dict[str, str]], schema: dict[str, Any] | None) -> str:
        raise NotImplementedError

    def _complete(
        self,
        prompt: Prompt,
        data: dict[str, Any],
        schema: dict[str, Any] | None,
        parse: Callable[[str], R],
    ) -> R:
        messages = [
            {"role": "system", "content": prompt.text},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ]
        last: Exception | None = None
        for _ in range(2):
            try:
                return parse(_no_thinking(self._chat(messages, schema)))
            # The error of a Pydantic schema is also a ValueError.
            except (LlmBadOutput, ValueError) as error:
                last = error
        raise LlmBadOutput(f"The answer for the prompt {prompt.name} is not usable.") from last

    def complete_json(self, prompt: Prompt, data: dict[str, Any], schema: type[T]) -> T:
        return self._complete(prompt, data, schema.model_json_schema(), schema.model_validate_json)

    def complete_text(self, prompt: Prompt, data: dict[str, Any]) -> str:
        return self._complete(prompt, data, None, _not_empty)


class StopAfterFailure:
    """Use an LLM client for one answer. After the service fails, do not call it again.

    One answer needs some calls, and each call to a slow service waits for the time limit.
    """

    def __init__(self, llm: LlmClient) -> None:
        self.llm = llm
        self.failed = False

    def _call(self, call: Callable[[], R]) -> R:
        if self.failed:
            raise LlmUnavailable("The LLM service failed in an earlier step of this answer.")
        try:
            return call()
        except LlmUnavailable:
            self.failed = True
            raise

    def complete_json(self, prompt: Prompt, data: dict[str, Any], schema: type[T]) -> T:
        return self._call(lambda: self.llm.complete_json(prompt, data, schema))

    def complete_text(self, prompt: Prompt, data: dict[str, Any]) -> str:
        return self._call(lambda: self.llm.complete_text(prompt, data))


@lru_cache
def _certificates() -> Any:
    """Read the certificates one time. A new client reads them again, and this is slow."""
    return httpx.create_ssl_context()


class OllamaLlm(_BaseLlm):
    def __init__(
        self, url: str, model: str, timeout: float, client: httpx.Client | None = None
    ) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.client = client

    def _post(self, client: httpx.Client, body: dict[str, Any]) -> tuple[int, bytes]:
        """Send the request. Stop when the answer is not complete after the time limit."""
        deadline = time.monotonic() + self.timeout
        content = bytearray()
        with client.stream("POST", f"{self.url}/api/chat", json=body) as response:
            for part in response.iter_bytes():
                if time.monotonic() > deadline:
                    raise LlmTimeout("The LLM service did not answer in time.")
                content += part
            return response.status_code, bytes(content)

    def _chat(self, messages: list[dict[str, str]], schema: dict[str, Any] | None) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {"temperature": 0},
        }
        if schema is not None:
            body["format"] = schema
        try:
            if self.client is not None:
                status, content = self._post(self.client, body)
            else:
                with httpx.Client(timeout=self.timeout, verify=_certificates()) as client:
                    status, content = self._post(client, body)
        except httpx.ReadTimeout as error:
            raise LlmTimeout("The LLM service did not answer in time.") from error
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise LlmUnavailable(f"The LLM service cannot be reached: {error}") from error
        if status != 200:
            raise LlmUnavailable(f"The LLM service gave status {status}.")
        try:
            text = json.loads(content)["message"]["content"]
        except (ValueError, KeyError, TypeError) as error:
            raise LlmBadOutput("The LLM answer has no content.") from error
        if not isinstance(text, str):
            raise LlmBadOutput("The LLM answer has no content.")
        return text


class FakeLlm(_BaseLlm):
    """Give the listed replies in sequence, for the tests. A dict becomes JSON.

    An exception in the list is raised. `calls` has the messages of each request.
    """

    def __init__(self, replies: list[str | dict[str, Any] | Exception]) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict[str, str]]] = []

    def _chat(self, messages: list[dict[str, str]], schema: dict[str, Any] | None) -> str:
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)


def get_llm() -> LlmClient:
    """Give the LLM client of the settings. This is a FastAPI dependency."""
    settings = get_settings()
    return OllamaLlm(settings.ollama_url, settings.llm_model, settings.llm_timeout)


def get_study_llm() -> LlmClient:
    """Give the LLM client of the book study. No person waits for its answer."""
    settings = get_settings()
    return OllamaLlm(settings.ollama_url, settings.llm_model, settings.study_llm_timeout)
