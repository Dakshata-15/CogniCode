"""HMAC SHA-256 verification and payload parsing for GitHub push webhooks."""

from dataclasses import dataclass, field
import hashlib
import hmac
from typing import Any


class WebhookPayloadError(ValueError):
    """Raised when a GitHub webhook payload is malformed or missing required fields."""


@dataclass(frozen=True, slots=True)
class ParsedWebhookPush:
    """Validated GitHub push event metadata."""

    owner: str
    name: str
    html_url: str | None
    ref: str
    branch: str
    before_sha: str | None
    after_sha: str
    is_deleted: bool
    commit_message: str | None = None
    commit_author: str | None = None
    added_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)


def verify_github_webhook_signature(
    payload_body: bytes,
    signature_header: str | None,
    secret: str,
) -> bool:
    """Verify X-Hub-Signature-256 using constant-time HMAC SHA-256 comparison."""
    if not secret or not signature_header:
        return False
    if not signature_header.startswith("sha256="):
        return False
    digest = hmac.new(secret.encode("utf-8"), payload_body, hashlib.sha256).hexdigest()
    expected = f"sha256={digest}"
    return hmac.compare_digest(expected, signature_header.strip())


def parse_github_push_payload(payload: dict[str, Any]) -> ParsedWebhookPush:
    """Extract repository identity, branch, commit range, and changed paths from push payload."""
    repo_obj = payload.get("repository")
    if not isinstance(repo_obj, dict):
        raise WebhookPayloadError("Webhook payload missing 'repository' object.")

    full_name = str(repo_obj.get("full_name") or "").strip()
    owner_obj = repo_obj.get("owner")
    owner = ""
    if isinstance(owner_obj, dict):
        owner = str(owner_obj.get("login") or owner_obj.get("name") or "").strip()
    name = str(repo_obj.get("name") or "").strip()

    if (not owner or not name) and "/" in full_name:
        parts = full_name.split("/", 1)
        owner = owner or parts[0].strip()
        name = name or parts[1].strip()

    if not owner or not name:
        raise WebhookPayloadError("Webhook payload missing repository owner/name.")

    ref = str(payload.get("ref") or "").strip()
    if not ref:
        raise WebhookPayloadError("Webhook payload missing 'ref'.")
    branch = ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else ref

    after_sha = str(payload.get("after") or "").strip()
    if not after_sha:
        raise WebhookPayloadError("Webhook payload missing 'after' commit SHA.")
    before_sha_raw = str(payload.get("before") or "").strip()
    before_sha = None if not before_sha_raw or set(before_sha_raw) == {"0"} else before_sha_raw
    is_deleted = bool(payload.get("deleted")) or set(after_sha) == {"0"}

    head_commit = payload.get("head_commit") if isinstance(payload.get("head_commit"), dict) else {}
    raw_msg = head_commit.get("message")
    commit_message = raw_msg.splitlines()[0][:300] if isinstance(raw_msg, str) and raw_msg else None
    author_obj = head_commit.get("author") if isinstance(head_commit.get("author"), dict) else {}
    commit_author = str(author_obj.get("name") or "")[:255] or None

    added: list[str] = []
    modified: list[str] = []
    deleted: list[str] = []
    seen_a: set[str] = set()
    seen_m: set[str] = set()
    seen_d: set[str] = set()

    for commit in payload.get("commits") or []:
        if not isinstance(commit, dict):
            continue
        for p in commit.get("added") or []:
            if isinstance(p, str) and p not in seen_a:
                seen_a.add(p)
                added.append(p)
        for p in commit.get("modified") or []:
            if isinstance(p, str) and p not in seen_m:
                seen_m.add(p)
                modified.append(p)
        for p in commit.get("removed") or []:
            if isinstance(p, str) and p not in seen_d:
                seen_d.add(p)
                deleted.append(p)

    html_url = repo_obj.get("html_url")
    return ParsedWebhookPush(
        owner=owner,
        name=name,
        html_url=str(html_url) if html_url else None,
        ref=ref,
        branch=branch,
        before_sha=before_sha,
        after_sha=after_sha,
        is_deleted=is_deleted,
        commit_message=commit_message,
        commit_author=commit_author,
        added_files=added,
        modified_files=modified,
        deleted_files=deleted,
    )
