"""Configurable LLM provider abstraction separated from retrieval logic."""

from dataclasses import dataclass
import json
import logging
from typing import Any, Protocol

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMConfigError(RuntimeError):
    """Raised when the configured LLM provider lacks valid API credentials."""


class LLMGenerationError(RuntimeError):
    """Raised when the LLM provider request fails or returns invalid structured output."""


@dataclass(frozen=True, slots=True)
class ChatMessageInput:
    role: str  # "system" | "user" | "assistant"
    content: str


class LLMProvider(Protocol):
    """Abstract provider interface allowing OpenAI or compatible providers to be plugged in."""

    provider_name: str
    model_name: str

    @property
    def is_configured(self) -> bool: ...

    async def generate_json(
        self,
        messages: list[ChatMessageInput],
        schema_cls: type[BaseModel],
        temperature: float = 0.1,
    ) -> BaseModel: ...


class OpenAICompatibleLLMProvider:
    """OpenAI / OpenAI-compatible chat completions provider using structured JSON output."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.provider_name = self.settings.llm_provider
        self.model_name = self.settings.openai_chat_model
        self._injected_client = client

    @property
    def is_configured(self) -> bool:
        if self._injected_client is not None:
            return True
        return self.settings.openai_configured

    def _get_client(self) -> AsyncOpenAI:
        if self._injected_client is not None:
            return self._injected_client
        if not self.settings.openai_configured:
            raise LLMConfigError(
                f"LLM provider '{self.provider_name}' is not configured. "
                "Set a valid OPENAI_API_KEY in backend/.env to enable live AI answers."
            )
        kwargs: dict[str, Any] = {"api_key": self.settings.openai_api_key}
        if self.settings.openai_base_url and self.settings.openai_base_url.strip():
            kwargs["base_url"] = self.settings.openai_base_url.strip()
        return AsyncOpenAI(**kwargs)

    async def generate_json(
        self,
        messages: list[ChatMessageInput],
        schema_cls: type[BaseModel],
        temperature: float = 0.1,
    ) -> BaseModel:
        """Invoke chat completions and validate response against schema_cls."""
        client = self._get_client()
        payload_messages = [{"role": m.role, "content": m.content} for m in messages]

        try:
            resp = await client.chat.completions.create(
                model=self.model_name,
                messages=payload_messages,  # type: ignore[arg-type]
                temperature=temperature,
                response_format={"type": "json_object"},
            )
        except (RateLimitError, APITimeoutError, APIConnectionError) as exc:
            raise LLMGenerationError(
                f"LLM request failed ({type(exc).__name__}). Please retry shortly."
            ) from exc
        except APIStatusError as exc:
            raise LLMGenerationError(
                f"LLM provider returned HTTP {exc.status_code}."
            ) from exc

        raw_text = (resp.choices[0].message.content or "").strip() if resp.choices else ""
        if not raw_text:
            raise LLMGenerationError("LLM returned an empty response.")

        try:
            parsed_json = json.loads(raw_text)
            return schema_cls.model_validate(parsed_json)
        except (json.JSONDecodeError, ValidationError) as exc:
            raise LLMGenerationError(
                f"LLM response did not conform to expected structured schema ({type(exc).__name__})."
            ) from exc


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """Factory returning the configured LLM provider."""
    cfg = settings or get_settings()
    provider = cfg.llm_provider.strip().lower()
    if provider in {"openai", "openai-compatible"}:
        return OpenAICompatibleLLMProvider(settings=cfg)
    raise LLMConfigError(f"Unsupported LLM_PROVIDER '{cfg.llm_provider}'.")
