"""Configurable LLM provider abstraction separated from retrieval logic."""

from dataclasses import dataclass
import json
import logging
import re
from typing import Any, Protocol

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_SECRET_REDACT_RE = re.compile(
    r"(AIza[0-9A-Za-z_-]{10,}|sk-[0-9A-Za-z_-]{10,}|ghp_[0-9A-Za-z]{10,}|github_pat_[0-9A-Za-z_]{10,}|Bearer\s+\S+)",
    re.IGNORECASE,
)


def _redact_secrets(text: str, raw_key: str = "") -> str:
    cleaned = text
    stripped_key = raw_key.strip()
    if stripped_key:
        cleaned = cleaned.replace(stripped_key, "[REDACTED]")
    return _SECRET_REDACT_RE.sub("[REDACTED]", cleaned)


def _extract_api_error_detail(exc: APIStatusError, raw_key: str = "") -> str:
    """Extract a concise, secret-redacted upstream error message from OpenAI or Gemini API errors."""
    body: Any = getattr(exc, "body", None)
    if body is None and exc.response is not None:
        try:
            body = exc.response.json()
        except Exception:  # noqa: BLE001
            body = exc.response.text

    # Gemini's OpenAI-compatible endpoint often wraps errors in a single-element list:
    # [{"error": {"code": 400, "message": "...", "status": "INVALID_ARGUMENT"}}]
    if isinstance(body, list) and body:
        body = body[0]

    if isinstance(body, dict):
        err_obj = body.get("error") if isinstance(body.get("error"), dict) else body
        msg = err_obj.get("message")
        err_status = err_obj.get("status") or err_obj.get("code")
        if isinstance(msg, str) and msg.strip():
            prefix = f" ({err_status})" if err_status and str(err_status) != str(exc.status_code) else ""
            return _redact_secrets(f"{prefix}: {msg.strip()}", raw_key)

    if isinstance(body, str) and body.strip():
        return _redact_secrets(f": {body.strip()[:300]}", raw_key)

    return ""


def _strip_json_fences(raw_text: str) -> str:
    """Strip optional markdown code fences while keeping strict JSON validation intact."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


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
    """OpenAI / OpenAI-compatible (including Gemini) chat completions provider with structured JSON validation."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.provider_name = self.settings.llm_provider
        self.model_name = self.settings.openai_chat_model.strip()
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
        api_key = self.settings.openai_api_key.strip().strip('"').strip("'")
        kwargs: dict[str, Any] = {"api_key": api_key}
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

        resp = None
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
            detail = _extract_api_error_detail(exc, self.settings.openai_api_key)
            # Only retry without response_format if the provider explicitly rejects response_format/json_object
            lower_detail = detail.lower()
            if exc.status_code == 400 and (
                "response_format" in lower_detail or "json_object" in lower_detail
            ):
                logger.info(
                    "Provider rejected response_format=json_object; retrying with prompt-enforced JSON mode."
                )
                try:
                    resp = await client.chat.completions.create(
                        model=self.model_name,
                        messages=payload_messages,  # type: ignore[arg-type]
                        temperature=temperature,
                    )
                except (RateLimitError, APITimeoutError, APIConnectionError) as retry_exc:
                    raise LLMGenerationError(
                        f"LLM request failed ({type(retry_exc).__name__}). Please retry shortly."
                    ) from retry_exc
                except APIStatusError as retry_exc:
                    retry_detail = _extract_api_error_detail(retry_exc, self.settings.openai_api_key)
                    logger.warning(
                        "LLM API error HTTP %s%s", retry_exc.status_code, retry_detail
                    )
                    raise LLMGenerationError(
                        f"LLM provider returned HTTP {retry_exc.status_code}{retry_detail}"
                    ) from retry_exc
            else:
                logger.warning("LLM API error HTTP %s%s", exc.status_code, detail)
                raise LLMGenerationError(
                    f"LLM provider returned HTTP {exc.status_code}{detail}"
                ) from exc

        raw_text = (resp.choices[0].message.content or "").strip() if resp and resp.choices else ""
        if not raw_text:
            raise LLMGenerationError("LLM returned an empty response.")

        cleaned_json = _strip_json_fences(raw_text)
        try:
            parsed_json = json.loads(cleaned_json)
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
