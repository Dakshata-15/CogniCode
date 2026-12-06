"""Unit tests for Gemini / OpenAI-compatible LLM provider error extraction, JSON fallback, and secret redaction."""

import json
from types import SimpleNamespace

import httpx
from openai import APIStatusError
import pytest

from app.config import Settings
from app.rag.llm_provider import (
    ChatMessageInput,
    LLMGenerationError,
    OpenAICompatibleLLMProvider,
)
from app.rag.prompt_builder import StructuredRAGResponse


def test_settings_treats_common_placeholders_as_unconfigured() -> None:
    for val in ["your_openai_api_key_here", "your-gemini-key", "paste_key_here", "<GEMINI_KEY>"]:
        s = Settings(openai_api_key=val)
        assert s.openai_configured is False


@pytest.mark.asyncio
async def test_gemini_list_wrapped_400_error_is_extracted_and_secret_redacted() -> None:
    fake_secret = "AIzaSyFakeTestSecret1234567890"
    req = httpx.Request(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    )
    gemini_body = [
        {
            "error": {
                "code": 400,
                "message": f"Please pass a valid API key (received {fake_secret})",
                "status": "INVALID_ARGUMENT",
            }
        }
    ]
    resp = httpx.Response(400, json=gemini_body, request=req)

    class ErrorClient:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=self)

        async def create(self, **kwargs):  # noqa: ANN003
            raise APIStatusError(
                "Error code: 400",
                response=resp,
                body=gemini_body,
            )

    settings = Settings(
        openai_api_key=fake_secret,
        openai_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        openai_chat_model="gemini-2.5-flash",
    )
    provider = OpenAICompatibleLLMProvider(
        settings=settings,
        client=ErrorClient(),  # type: ignore[arg-type]
    )

    with pytest.raises(LLMGenerationError) as exc_info:
        await provider.generate_json(
            [ChatMessageInput(role="user", content="Hi")],
            StructuredRAGResponse,
        )

    msg = str(exc_info.value)
    assert "HTTP 400 (INVALID_ARGUMENT): Please pass a valid API key" in msg
    assert fake_secret not in msg
    assert "[REDACTED]" in msg


@pytest.mark.asyncio
async def test_retries_without_response_format_when_400_mentions_response_format_and_parses_fenced_json() -> None:
    req = httpx.Request(
        "POST",
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    )
    bad_rf_body = {
        "error": {
            "code": 400,
            "message": "Invalid field response_format: json_object not supported for this request",
            "status": "INVALID_ARGUMENT",
        }
    }
    resp_400 = httpx.Response(400, json=bad_rf_body, request=req)

    expected_payload = {
        "answer_markdown": "Verified explanation.",
        "abstained": False,
        "abstention_reason": None,
        "claims": [
            {
                "statement": "OwnerController handles owner lookup.",
                "claim_type": "VERIFIED_FACT",
                "citations": [
                    {
                        "file_path": "OwnerController.java",
                        "start_line": 10,
                        "end_line": 20,
                        "quoted_snippet": "public String processFindForm()",
                        "explanation": "Handles GET /owners.",
                    }
                ],
            }
        ],
    }

    class FallbackClient:
        def __init__(self) -> None:
            self.calls: list[dict] = []
            self.chat = SimpleNamespace(completions=self)

        async def create(self, **kwargs):  # noqa: ANN003
            self.calls.append(kwargs)
            if "response_format" in kwargs:
                raise APIStatusError("Error code: 400", response=resp_400, body=bad_rf_body)
            fenced = f"```json\n{json.dumps(expected_payload)}\n```"
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=fenced))]
            )

    client = FallbackClient()
    settings = Settings(
        openai_api_key="AIzaSyDummyTestKey1234567890",
        openai_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        openai_chat_model="gemini-2.5-flash",
    )
    provider = OpenAICompatibleLLMProvider(
        settings=settings,
        client=client,  # type: ignore[arg-type]
    )

    result = await provider.generate_json(
        [ChatMessageInput(role="user", content="Explain OwnerController")],
        StructuredRAGResponse,
    )
    assert isinstance(result, StructuredRAGResponse)
    assert len(client.calls) == 2
    assert "response_format" in client.calls[0]
    assert "response_format" not in client.calls[1]
    assert result.claims[0].citations[0].file_path == "OwnerController.java"


@pytest.mark.asyncio
async def test_invalid_schema_still_rejected() -> None:
    class BadSchemaClient:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=self)

        async def create(self, **kwargs):  # noqa: ANN003
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"unexpected": 123}'))]
            )

    provider = OpenAICompatibleLLMProvider(
        settings=Settings(openai_api_key="AIzaSyDummyTestKey1234567890"),
        client=BadSchemaClient(),  # type: ignore[arg-type]
    )
    with pytest.raises(LLMGenerationError, match="did not conform"):
        await provider.generate_json(
            [ChatMessageInput(role="user", content="Hi")],
            StructuredRAGResponse,
        )
