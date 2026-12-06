"""Google Gemini embedding client using the official Generative Language REST API."""

import asyncio
import logging
import re
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.config.settings import _is_real_secret
from app.embeddings.base import (
    EmbeddingConfigError,
    EmbeddingGenerationError,
    l2_normalize,
    redact_secret_text,
)

logger = logging.getLogger(__name__)

_GEMINI_MAX_BATCH_REQUESTS = 20
_GEMINI_MAX_BATCH_CHARS = 20_000
_RETRY_IN_TEXT_RE = re.compile(r"retry in\s+([0-9]+(?:\.[0-9]+)?)s", re.IGNORECASE)


def _extract_gemini_error_detail(resp: httpx.Response, raw_key: str) -> tuple[str, str]:
    """Return (status_code_label, redacted_detail) from a Google API error response."""
    err_status = ""
    detail = ""
    try:
        payload: Any = resp.json()
        if isinstance(payload, list) and payload:
            payload = payload[0]
        if isinstance(payload, dict):
            err_obj = payload.get("error") if isinstance(payload.get("error"), dict) else payload
            err_status = str(err_obj.get("status") or "")
            msg = err_obj.get("message")
            if isinstance(msg, str) and msg.strip():
                suffix = f" ({err_status})" if err_status else ""
                detail = redact_secret_text(f"{suffix}: {msg.strip()}", raw_key)
                return err_status, detail
    except Exception:  # noqa: BLE001
        pass

    raw_text = (resp.text or "").strip()
    if raw_text:
        detail = redact_secret_text(f": {raw_text[:250]}", raw_key)
    return err_status, detail


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    if seconds <= 0:
        return None
    return min(65.0, seconds)


def _extract_gemini_retry_delay(resp: httpx.Response, detail: str) -> float | None:
    """Inspect Retry-After header, RetryInfo.retryDelay JSON, or text hint for backoff timing."""
    from_header = _parse_retry_after(resp.headers.get("Retry-After"))
    if from_header is not None:
        return from_header
    try:
        payload = resp.json()
        if isinstance(payload, list) and payload:
            payload = payload[0]
        if isinstance(payload, dict):
            err_obj = payload.get("error") if isinstance(payload.get("error"), dict) else payload
            for item in err_obj.get("details") or []:
                if isinstance(item, dict) and isinstance(item.get("retryDelay"), str):
                    val = item["retryDelay"].strip().rstrip("s")
                    secs = float(val)
                    if secs > 0:
                        return min(65.0, secs + 1.0)
    except Exception:  # noqa: BLE001
        pass
    match = _RETRY_IN_TEXT_RE.search(detail)
    if match:
        secs = float(match.group(1))
        if secs > 0:
            return min(65.0, secs + 1.0)
    return None


class GeminiEmbeddingClient:
    """Async Google Gemini embedding client (gemini-embedding-001) with batching, retries, and dimension enforcement."""

    provider_name = "gemini"

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        raw_model = self.settings.gemini_embedding_model.strip() or "gemini-embedding-001"
        self.model_name = raw_model.removeprefix("models/")
        self._resource_model = f"models/{self.model_name}"
        self._base_url = self.settings.gemini_embedding_base_url.strip().rstrip("/")
        self._injected_client = http_client

        raw_key = (
            self.settings.gemini_api_key
            if _is_real_secret(self.settings.gemini_api_key)
            else self.settings.openai_api_key
        )
        self._api_key = raw_key.strip().strip('"').strip("'")
        if self._injected_client is None and not _is_real_secret(self._api_key):
            raise EmbeddingConfigError(
                "Gemini embeddings require GEMINI_API_KEY (or OPENAI_API_KEY with a valid Google AI key) "
                "to be configured in backend/.env."
            )

    async def embed_query(self, query: str, max_retries: int = 5) -> list[float]:
        """Embed a single retrieval search query using RETRIEVAL_QUERY task optimization."""
        vectors = await self.embed_texts(
            [query],
            max_retries=max_retries,
            task_type="RETRIEVAL_QUERY",
        )
        return vectors[0]

    async def embed_texts(
        self,
        texts: list[str],
        max_retries: int = 5,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        """Embed texts in count- and char-bounded batches via Gemini :batchEmbedContents."""
        if not texts:
            return []

        all_vectors: list[list[float]] = []
        idx = 0
        while idx < len(texts):
            batch: list[str] = []
            batch_chars = 0
            while idx < len(texts) and len(batch) < _GEMINI_MAX_BATCH_REQUESTS:
                item = texts[idx]
                item_len = len(item)
                if batch and (batch_chars + item_len > _GEMINI_MAX_BATCH_CHARS):
                    break
                batch.append(item)
                batch_chars += item_len
                idx += 1

            batch_vectors = await self._embed_batch(
                batch,
                max_retries=max_retries,
                task_type=task_type,
            )
            all_vectors.extend(batch_vectors)
        return all_vectors

    async def _embed_batch(
        self,
        texts: list[str],
        max_retries: int,
        task_type: str,
    ) -> list[list[float]]:
        url = f"{self._base_url}/{self._resource_model}:batchEmbedContents"
        expected_dim = self.settings.embedding_dimensions
        payload = {
            "requests": [
                {
                    "model": self._resource_model,
                    "content": {"parts": [{"text": text}]},
                    "taskType": task_type,
                    "outputDimensionality": expected_dim,
                }
                for text in texts
            ]
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }

        last_exc: Exception | None = None
        last_status: int | None = None
        last_detail = ""

        async def _post_once(client: httpx.AsyncClient) -> httpx.Response:
            return await client.post(url, headers=headers, json=payload, timeout=30.0)

        for attempt in range(max_retries + 1):
            retry_delay: float | None = None
            try:
                if self._injected_client is not None:
                    resp = await _post_once(self._injected_client)
                else:
                    async with httpx.AsyncClient() as client:
                        resp = await _post_once(client)

                if resp.status_code == 200:
                    data = resp.json()
                    raw_items = data.get("embeddings") if isinstance(data, dict) else None
                    if not isinstance(raw_items, list) or len(raw_items) != len(texts):
                        got_count = len(raw_items) if isinstance(raw_items, list) else 0
                        raise EmbeddingGenerationError(
                            f"Expected {len(texts)} Gemini embeddings, received {got_count}."
                        )
                    vectors: list[list[float]] = []
                    for idx, item in enumerate(raw_items):
                        vals = item.get("values") if isinstance(item, dict) else None
                        if not isinstance(vals, list):
                            raise EmbeddingGenerationError(
                                f"Malformed Gemini embedding response at index {idx}."
                            )
                        vec = [float(v) for v in vals]
                        if len(vec) != expected_dim:
                            raise EmbeddingGenerationError(
                                f"Embedding dimension mismatch at index {idx}: expected {expected_dim}, got {len(vec)}."
                            )
                        if expected_dim < 3072:
                            vec = l2_normalize(vec)
                        vectors.append(vec)
                    return vectors

                err_status, detail = _extract_gemini_error_detail(resp, self._api_key)
                last_status = resp.status_code
                last_detail = detail

                # Invalid API keys / permission errors fail immediately without noisy retries
                lower_err = f"{err_status} {detail}".lower()
                if resp.status_code in {401, 403} or "api_key_invalid" in lower_err or "api key not valid" in lower_err:
                    raise EmbeddingConfigError(
                        f"Gemini API credentials rejected (HTTP {resp.status_code}){detail}"
                    )

                # Non-retryable client validation errors
                if resp.status_code < 500 and resp.status_code != 429:
                    raise EmbeddingGenerationError(
                        f"Gemini embeddings API error (HTTP {resp.status_code}){detail}"
                    )

                retry_delay = _extract_gemini_retry_delay(resp, detail)
                if retry_delay is not None:
                    logger.info(
                        "Gemini embedding API rate-limited (HTTP %s); retrying in %.1fs (attempt %s/%s).",
                        resp.status_code,
                        retry_delay,
                        attempt + 1,
                        max_retries + 1,
                    )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc

            if attempt < max_retries:
                sleep_s = retry_delay if retry_delay is not None else min(16.0, 1.0 * (2**attempt))
                await asyncio.sleep(sleep_s)

        if last_status is not None:
            raise EmbeddingGenerationError(
                f"Gemini embeddings request failed after {max_retries + 1} attempts (HTTP {last_status}){last_detail}"
            )
        raise EmbeddingGenerationError(
            f"Gemini embeddings request failed after {max_retries + 1} attempts ({type(last_exc).__name__})."
        ) from last_exc
