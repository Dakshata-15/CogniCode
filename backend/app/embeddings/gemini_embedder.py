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
_SHARED_HTTP_CLIENTS: dict[int, httpx.AsyncClient] = {}


def _get_shared_http_client() -> httpx.AsyncClient:
    """Return a per-event-loop persistent HTTP client to reuse TLS/keep-alive connections."""
    loop = asyncio.get_running_loop()
    loop_key = id(loop)
    existing = _SHARED_HTTP_CLIENTS.get(loop_key)
    if existing is not None and not existing.is_closed:
        return existing

    # Prune stale/closed clients from ended event loops (e.g., across asyncio.run calls)
    for k in list(_SHARED_HTTP_CLIENTS):
        if _SHARED_HTTP_CLIENTS[k].is_closed or len(_SHARED_HTTP_CLIENTS) >= 8:
            _SHARED_HTTP_CLIENTS.pop(k, None)

    client = httpx.AsyncClient(
        timeout=30.0,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    )
    _SHARED_HTTP_CLIENTS[loop_key] = client
    return client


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


def _extract_gemini_retry_delay_raw(resp: httpx.Response, detail: str) -> float | None:
    """Return raw server-requested retry delay in seconds (unbounded) if available."""
    if resp.headers.get("Retry-After"):
        try:
            secs = float(resp.headers["Retry-After"].strip())
            if secs > 0:
                return secs
        except ValueError:
            pass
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
                        return secs
    except Exception:  # noqa: BLE001
        pass
    match = _RETRY_IN_TEXT_RE.search(detail)
    if match:
        secs = float(match.group(1))
        if secs > 0:
            return secs
    return None


def _is_daily_quota_exhausted(lower_err: str, raw_retry_delay: float | None) -> bool:
    """Detect daily (RPD) exhaustion where short per-minute retries cannot succeed."""
    if "per day" in lower_err or "requests per day" in lower_err:
        return True
    if raw_retry_delay is not None and raw_retry_delay > 120.0:
        return True
    return False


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
                http_client = self._injected_client or _get_shared_http_client()
                resp = await _post_once(http_client)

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

                raw_retry_delay = _extract_gemini_retry_delay_raw(resp, detail)
                if resp.status_code == 429 and _is_daily_quota_exhausted(lower_err, raw_retry_delay):
                    raise EmbeddingGenerationError(
                        f"Gemini embeddings daily quota exhausted (HTTP {resp.status_code}){detail}"
                    )

                retry_delay = (
                    min(65.0, raw_retry_delay + (0.0 if resp.headers.get("Retry-After") else 1.0))
                    if raw_retry_delay is not None
                    else None
                )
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
