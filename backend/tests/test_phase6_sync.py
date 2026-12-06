"""Phase 6 unit & PostgreSQL integration tests for update tracking, incremental sync, and webhooks."""

from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import subprocess
from unittest.mock import AsyncMock, patch
import uuid

import httpx
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.config import Settings
from app.database.session import AsyncSessionLocal, check_database_health
from app.embeddings.openai_embedder import OpenAIEmbeddingClient, compute_chunk_content_hash
from app.ingestion.github_client import (
    GitHubApiError,
    GitHubMetadataError,
    GitHubRateLimitError,
    compare_commits,
    fetch_latest_commit,
)
from app.ingestion.pipeline import run_ingestion_job
from app.main import app
from app.models.enums import SyncStatus, SyncTriggerType, VersionStatus
from app.models.repository import (
    CodeChunk,
    Dependency,
    Embedding,
    IndexedFile,
    Repository,
    RepositoryVersion,
    Symbol,
)
from app.models.sync import RepositorySyncEvent
from app.sync import service as sync_service
from app.sync.webhook import parse_github_push_payload, verify_github_webhook_signature


def _run_git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_git_repo(repo_dir: Path, files: dict[str, str], message: str = "initial commit") -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _run_git(repo_dir, "init", "-b", "main")
    _run_git(repo_dir, "config", "user.email", "test@cognicode.local")
    _run_git(repo_dir, "config", "user.name", "CogniCode Test")
    for rel, content in files.items():
        target = repo_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _run_git(repo_dir, "add", ".")
    _run_git(repo_dir, "commit", "-m", message)
    return _run_git(repo_dir, "rev-parse", "HEAD")


def _sign_webhook(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def test_webhook_hmac_verification_and_payload_parsing() -> None:
    secret = "super-secret-webhook-key"
    payload = {
        "ref": "refs/heads/main",
        "before": "1111111111111111111111111111111111111111",
        "after": "2222222222222222222222222222222222222222",
        "repository": {
            "name": "spring-petclinic",
            "full_name": "spring-projects/spring-petclinic",
            "html_url": "https://github.com/spring-projects/spring-petclinic",
            "owner": {"login": "spring-projects"},
        },
        "head_commit": {"message": "Add clinic endpoint\n\nDetails", "author": {"name": "Alice"}},
        "commits": [
            {
                "added": ["src/NewFile.java"],
                "modified": ["src/Owner.java"],
                "removed": ["src/OldFile.java"],
            }
        ],
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = _sign_webhook(secret, raw)

    assert verify_github_webhook_signature(raw, sig, secret) is True
    assert verify_github_webhook_signature(raw, "sha256=deadbeef", secret) is False
    assert verify_github_webhook_signature(raw, None, secret) is False
    assert verify_github_webhook_signature(raw, sig, "") is False

    parsed = parse_github_push_payload(payload)
    assert parsed.owner == "spring-projects"
    assert parsed.name == "spring-petclinic"
    assert parsed.branch == "main"
    assert parsed.after_sha == "2222222222222222222222222222222222222222"
    assert parsed.commit_message == "Add clinic endpoint"
    assert parsed.added_files == ["src/NewFile.java"]
    assert parsed.modified_files == ["src/Owner.java"]
    assert parsed.deleted_files == ["src/OldFile.java"]


@pytest.mark.asyncio
async def test_github_api_commit_detection_rate_limits_and_failures() -> None:
    settings = Settings(github_token="ghp_secret_should_never_leak_12345")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/commits/main"):
            return httpx.Response(
                200,
                json={
                    "sha": "abcdef1234567890abcdef1234567890abcdef12",
                    "html_url": "https://github.com/org/repo/commit/abcdef",
                    "commit": {
                        "message": "Bump version\nBody",
                        "author": {"name": "Bob", "date": "2026-12-06T00:00:00Z"},
                    },
                },
            )
        if "/compare/" in path:
            return httpx.Response(
                200,
                json={
                    "status": "ahead",
                    "ahead_by": 2,
                    "behind_by": 0,
                    "total_commits": 2,
                    "files": [
                        {"filename": "src/A.java", "status": "added"},
                        {"filename": "src/B.java", "status": "modified"},
                        {"filename": "src/C.java", "status": "removed"},
                        {"filename": "src/E.java", "status": "renamed", "previous_filename": "src/D.java"},
                    ],
                    "commits": [
                        {
                            "sha": "abcdef1234567890abcdef1234567890abcdef12",
                            "commit": {"message": "Refactor D to E", "author": {"name": "Bob"}},
                        }
                    ],
                },
            )
        if path.endswith("/commits/ratelimit"):
            return httpx.Response(
                403,
                headers={"X-RateLimit-Remaining": "0", "Retry-After": "60"},
                json={"message": "API rate limit exceeded"},
            )
        if path.endswith("/commits/servererr"):
            return httpx.Response(502, json={"message": "Bad gateway"})
        return httpx.Response(404, json={"message": "Not Found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        c = await fetch_latest_commit("org", "repo", "main", settings, http_client=client)
        assert c.sha == "abcdef1234567890abcdef1234567890abcdef12"
        assert c.message == "Bump version"
        assert c.author == "Bob"

        diff = await compare_commits("org", "repo", "1111", c.sha, settings, http_client=client)
        assert diff.added_files == ["src/A.java"]
        assert diff.modified_files == ["src/B.java"]
        assert diff.deleted_files == ["src/C.java"]
        assert [(r.old_path, r.new_path) for r in diff.renamed_files] == [("src/D.java", "src/E.java")]

        with pytest.raises(GitHubRateLimitError) as rl_exc:
            await fetch_latest_commit("org", "repo", "ratelimit", settings, http_client=client)
        assert "ghp_secret" not in str(rl_exc.value)

        with pytest.raises(GitHubApiError) as api_exc:
            await fetch_latest_commit("org", "repo", "servererr", settings, http_client=client)
        assert "ghp_secret" not in str(api_exc.value)

        with pytest.raises(GitHubMetadataError):
            await fetch_latest_commit("org", "repo", "missing", settings, http_client=client)


@pytest.mark.asyncio
async def test_incremental_sync_added_modified_deleted_renamed_and_embedding_reuse(
    tmp_path: Path,
) -> None:
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected.")

    local_repo = tmp_path / "sample-java-repo"
    c1_sha = _init_git_repo(
        local_repo,
        {
            "src/main/java/com/demo/Unchanged.java": (
                "package com.demo;\n"
                "public class Unchanged {\n"
                "    private Target target;\n"
                "    public int stableValue() { return 42; }\n"
                "}\n"
            ),
            "src/main/java/com/demo/Target.java": (
                "package com.demo;\n"
                "public class Target {\n"
                "    public String hello() { return \"v1\"; }\n"
                "}\n"
            ),
            "src/main/java/com/demo/ToDelete.java": (
                "package com.demo;\n"
                "public class ToDelete {\n"
                "    public void obsolete() {}\n"
                "}\n"
            ),
            "src/main/java/com/demo/OldName.java": (
                "package com.demo;\n"
                "public class OldName {\n"
                "    public String movedMethod() { return \"moved\"; }\n"
                "}\n"
            ),
            "src/main/java/com/demo/Modified.java": (
                "package com.demo;\n"
                "public class Modified {\n"
                "    public String compute() { return \"old\"; }\n"
                "}\n"
            ),
        },
        message="Commit C1",
    )

    suffix = uuid.uuid4().hex[:8]
    created_repo_ids: list[uuid.UUID] = []
    cfg = Settings(repo_storage_dir=tmp_path / "clone_tmp", openai_api_key="")

    try:
        async with AsyncSessionLocal() as db:
            repo_a = Repository(
                url=f"https://github.com/cognicode-verify/phase6-a-{suffix}",
                owner="cognicode-verify",
                name=f"phase6-a-{suffix}",
                default_branch="main",
            )
            repo_b = Repository(
                url=f"https://github.com/cognicode-verify/phase6-b-{suffix}",
                owner="cognicode-verify",
                name=f"phase6-b-{suffix}",
                default_branch="main",
            )
            db.add_all([repo_a, repo_b])
            await db.flush()
            created_repo_ids.extend([repo_a.id, repo_b.id])

            v1 = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"queued-{suffix}",
                status=VersionStatus.QUEUED,
                progress_pct=0,
            )
            db.add(v1)
            await db.commit()
            repo_a_id = repo_a.id
            repo_b_id = repo_b.id
            v1_id = v1.id

        # Initial full ingestion of C1
        await run_ingestion_job(
            repository_id=repo_a_id,
            version_id=v1_id,
            settings=cfg,
            clone_url_override=str(local_repo),
        )

        # Attach deterministic 1536-dim embeddings to every chunk in v1 so reuse can be verified
        async with AsyncSessionLocal() as db:
            repo_a = await db.scalar(select(Repository).where(Repository.id == repo_a_id))
            assert repo_a is not None
            assert repo_a.active_version_id == v1_id
            v1_chunks = list(
                (await db.scalars(select(CodeChunk).where(CodeChunk.version_id == v1_id))).all()
            )
            assert len(v1_chunks) >= 5
            for idx, ch in enumerate(v1_chunks):
                vec = [0.001 * ((idx % 10) + 1)] * cfg.embedding_dimensions
                db.add(
                    Embedding(
                        chunk_id=ch.id,
                        version_id=v1_id,
                        model_name=cfg.openai_embedding_model,
                        embedding=vec,
                    )
                )
            await db.commit()

        # Check unchanged commit short-circuit before making C2
        async with AsyncSessionLocal() as db:
            unchanged_ev = RepositorySyncEvent(
                repository_id=repo_a_id,
                trigger_type=SyncTriggerType.MANUAL,
                from_commit_sha=c1_sha,
                status=SyncStatus.PENDING,
            )
            db.add(unchanged_ev)
            await db.commit()
            unchanged_ev_id = unchanged_ev.id

        await sync_service.run_incremental_sync_job(
            repository_id=repo_a_id,
            sync_event_id=unchanged_ev_id,
            settings=cfg,
            clone_url_override=str(local_repo),
        )
        async with AsyncSessionLocal() as db:
            ev_check = await db.scalar(
                select(RepositorySyncEvent).where(RepositorySyncEvent.id == unchanged_ev_id)
            )
            assert ev_check is not None
            assert ev_check.status == SyncStatus.COMPLETED
            assert ev_check.version_id == v1_id
            assert ev_check.stats_json.get("up_to_date") is True

        # Make commit C2: add Added.java, modify Modified.java, delete ToDelete.java, rename OldName -> Renamed.java
        (local_repo / "src/main/java/com/demo/ToDelete.java").unlink()
        (local_repo / "src/main/java/com/demo/OldName.java").rename(
            local_repo / "src/main/java/com/demo/Renamed.java"
        )
        (local_repo / "src/main/java/com/demo/Added.java").write_text(
            "package com.demo;\npublic class Added { public int addOne(int x) { return x + 1; } }\n",
            encoding="utf-8",
        )
        (local_repo / "src/main/java/com/demo/Modified.java").write_text(
            "package com.demo;\npublic class Modified {\n    public String compute() { return \"new\"; }\n}\n",
            encoding="utf-8",
        )
        _run_git(local_repo, "add", "-A")
        _run_git(local_repo, "commit", "-m", "Commit C2: add, modify, delete, rename")
        c2_sha = _run_git(local_repo, "rev-parse", "HEAD")

        # Spy on parse_source_file & mock OpenAI embedder to verify selective parsing & embedding reuse
        parsed_paths: list[str] = []
        orig_parse = sync_service.parse_source_file

        def spy_parse(path: str, lang: str, content: str):
            parsed_paths.append(path)
            return orig_parse(path, lang, content)

        embedded_batches: list[list[str]] = []

        class _FakeEmbedder(OpenAIEmbeddingClient):
            def __init__(self) -> None:
                self.settings = cfg

            async def embed_texts(self, texts: list[str], max_retries: int = 3) -> list[list[float]]:
                embedded_batches.append(texts)
                return [[0.05] * cfg.embedding_dimensions for _ in texts]

        async with AsyncSessionLocal() as db:
            sync_ev = RepositorySyncEvent(
                repository_id=repo_a_id,
                trigger_type=SyncTriggerType.MANUAL,
                from_commit_sha=c1_sha,
                to_commit_sha=c2_sha,
                status=SyncStatus.PENDING,
            )
            db.add(sync_ev)
            await db.commit()
            sync_ev_id = sync_ev.id

        with patch.object(sync_service, "parse_source_file", side_effect=spy_parse):
            await sync_service.run_incremental_sync_job(
                repository_id=repo_a_id,
                sync_event_id=sync_ev_id,
                settings=cfg,
                clone_url_override=str(local_repo),
                embedder=_FakeEmbedder(),
            )

        # Verify ONLY changed files (Added, Modified, Renamed) were parsed — NOT Unchanged or Target!
        assert sorted(parsed_paths) == [
            "src/main/java/com/demo/Added.java",
            "src/main/java/com/demo/Modified.java",
            "src/main/java/com/demo/Renamed.java",
        ]

        # Verify embeddings were ONLY requested for changed chunks (unchanged files were reused without OpenAI!)
        all_embedded_text = "\n".join(t for batch in embedded_batches for t in batch)
        assert "Unchanged.java" not in all_embedded_text
        assert "Target.java" not in all_embedded_text
        assert "Added.java" in all_embedded_text
        assert "Modified.java" in all_embedded_text

        async with AsyncSessionLocal() as db:
            repo_a = await db.scalar(select(Repository).where(Repository.id == repo_a_id))
            ev = await db.scalar(select(RepositorySyncEvent).where(RepositorySyncEvent.id == sync_ev_id))
            assert repo_a is not None and ev is not None
            assert ev.status == SyncStatus.COMPLETED
            assert ev.version_id is not None and ev.version_id != v1_id
            assert repo_a.active_version_id == ev.version_id
            assert ev.added_files == ["src/main/java/com/demo/Added.java"]
            assert ev.modified_files == ["src/main/java/com/demo/Modified.java"]
            assert ev.deleted_files == ["src/main/java/com/demo/ToDelete.java"]
            assert ev.renamed_files == [
                {
                    "old_path": "src/main/java/com/demo/OldName.java",
                    "new_path": "src/main/java/com/demo/Renamed.java",
                }
            ]
            assert ev.stats_json["files_reused"] == 2
            assert ev.stats_json["files_reprocessed"] == 3
            assert ev.stats_json["embeddings_reused"] >= 2

            # Deleted file and its symbols/chunks/embeddings must NOT exist in new version
            v2_id = ev.version_id
            v2_paths = set(
                (await db.scalars(select(IndexedFile.file_path).where(IndexedFile.version_id == v2_id))).all()
            )
            assert "src/main/java/com/demo/ToDelete.java" not in v2_paths
            assert "src/main/java/com/demo/OldName.java" not in v2_paths
            assert {
                "src/main/java/com/demo/Added.java",
                "src/main/java/com/demo/Modified.java",
                "src/main/java/com/demo/Renamed.java",
                "src/main/java/com/demo/Target.java",
                "src/main/java/com/demo/Unchanged.java",
            } == v2_paths

            # Deleted file symbols & chunks must also be absent from v2 (note: Renamed.java still declares class OldName at its new path)
            stale_syms = (
                await db.scalars(
                    select(Symbol).where(
                        Symbol.version_id == v2_id,
                        Symbol.name.in_(["ToDelete", "obsolete"]),
                    )
                )
            ).all()
            assert stale_syms == []
            stale_chunks = (
                await db.scalars(
                    select(CodeChunk).where(
                        CodeChunk.version_id == v2_id,
                        CodeChunk.file_path.in_(
                            ["src/main/java/com/demo/ToDelete.java", "src/main/java/com/demo/OldName.java"]
                        ),
                    )
                )
            ).all()
            assert stale_chunks == []

            # Unchanged.java's dependency to Target.java remains intact in v2
            unchanged_file = await db.scalar(
                select(IndexedFile).where(
                    IndexedFile.version_id == v2_id,
                    IndexedFile.file_path == "src/main/java/com/demo/Unchanged.java",
                )
            )
            target_file = await db.scalar(
                select(IndexedFile).where(
                    IndexedFile.version_id == v2_id,
                    IndexedFile.file_path == "src/main/java/com/demo/Target.java",
                )
            )
            assert unchanged_file is not None and target_file is not None
            dep_row = await db.scalar(
                select(Dependency).where(
                    Dependency.version_id == v2_id,
                    Dependency.source_file_id == unchanged_file.id,
                    Dependency.target_file_id == target_file.id,
                )
            )
            assert dep_row is not None

            # Historical v1 snapshot still preserves ToDelete.java (version history preserved)
            v1_paths = set(
                (await db.scalars(select(IndexedFile.file_path).where(IndexedFile.version_id == v1_id))).all()
            )
            assert "src/main/java/com/demo/ToDelete.java" in v1_paths

            # Activity & cross-repo isolation checks via HTTP API
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                act_resp = await client.get(f"/api/v1/repositories/{repo_a_id}/activity")
                assert act_resp.status_code == 200
                act = act_resp.json()
                assert act["indexed_commit_sha"] == c2_sha
                assert len(act["versions"]) == 2
                assert len(act["sync_history"]) == 2

                # Sync event requested under wrong repository_id -> 404 isolation
                iso_resp = await client.get(
                    f"/api/v1/repositories/{repo_b_id}/sync/events/{sync_ev_id}"
                )
                assert iso_resp.status_code == 404
    finally:
        async with AsyncSessionLocal() as db:
            for rid in created_repo_ids:
                row = await db.scalar(select(Repository).where(Repository.id == rid))
                if row is not None:
                    await db.delete(row)
            await db.commit()


@pytest.mark.asyncio
async def test_failed_sync_rollback_preserves_active_snapshot(tmp_path: Path) -> None:
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected.")

    local_repo = tmp_path / "rollback-repo"
    c1_sha = _init_git_repo(
        local_repo,
        {"src/App.py": "def run():\n    return 'v1'\n"},
        message="v1",
    )
    (local_repo / "src/App.py").write_text("def run():\n    return 'v2'\n", encoding="utf-8")
    _run_git(local_repo, "add", ".")
    _run_git(local_repo, "commit", "-m", "v2")

    suffix = uuid.uuid4().hex[:8]
    created_repo_id: uuid.UUID | None = None
    cfg = Settings(repo_storage_dir=tmp_path / "clone_tmp", openai_api_key="")

    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=f"https://github.com/cognicode-verify/rollback-{suffix}",
                owner="cognicode-verify",
                name=f"rollback-{suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            created_repo_id = repo.id

            v1 = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=c1_sha,
                status=VersionStatus.COMPLETED,
                progress_pct=100,
                indexed_at=datetime.now(timezone.utc),
            )
            db.add(v1)
            await db.flush()
            repo.active_version_id = v1.id
            v1_id = v1.id

            sync_ev = RepositorySyncEvent(
                repository_id=repo.id,
                trigger_type=SyncTriggerType.MANUAL,
                from_commit_sha=c1_sha,
                status=SyncStatus.PENDING,
            )
            db.add(sync_ev)
            await db.commit()
            sync_ev_id = sync_ev.id

        # Inject a failure right when staging chunks (mid-transaction)
        with patch.object(
            sync_service,
            "persist_chunks_for_files",
            side_effect=RuntimeError("Simulated persistence failure ghp_secret_token123"),
        ):
            await sync_service.run_incremental_sync_job(
                repository_id=created_repo_id,
                sync_event_id=sync_ev_id,
                settings=cfg,
                clone_url_override=str(local_repo),
            )

        async with AsyncSessionLocal() as db:
            repo_after = await db.scalar(select(Repository).where(Repository.id == created_repo_id))
            assert repo_after is not None
            # Active version stayed intact at v1
            assert repo_after.active_version_id == v1_id

            # Partial RepositoryVersion must have been rolled back
            versions = list(
                (
                    await db.scalars(
                        select(RepositoryVersion).where(RepositoryVersion.repository_id == created_repo_id)
                    )
                ).all()
            )
            assert [v.id for v in versions] == [v1_id]

            ev_after = await db.scalar(
                select(RepositorySyncEvent).where(RepositorySyncEvent.id == sync_ev_id)
            )
            assert ev_after is not None
            assert ev_after.status == SyncStatus.FAILED
            assert ev_after.error_message is not None
            assert "ghp_[REDACTED]" in ev_after.error_message
            assert "ghp_secret_token123" not in ev_after.error_message
    finally:
        if created_repo_id is not None:
            async with AsyncSessionLocal() as db:
                row = await db.scalar(select(Repository).where(Repository.id == created_repo_id))
                if row is not None:
                    await db.delete(row)
                await db.commit()


@pytest.mark.asyncio
async def test_webhook_endpoints_signatures_deduplication_and_api_rate_limits() -> None:
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected.")

    suffix = uuid.uuid4().hex[:8]
    webhook_secret = f"whsec-test-{suffix}"
    test_settings = Settings(github_webhook_secret=webhook_secret)
    created_repo_id: uuid.UUID | None = None

    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=f"https://github.com/cognicode-verify/wh-{suffix}",
                owner="cognicode-verify",
                name=f"wh-{suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            created_repo_id = repo.id
            v1 = RepositoryVersion(
                repository_id=repo.id,
                commit_sha="aaaa1111aaaa1111aaaa1111aaaa1111aaaa1111",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add(v1)
            await db.flush()
            repo.active_version_id = v1.id
            await db.commit()

        push_payload = {
            "ref": "refs/heads/main",
            "before": "aaaa1111aaaa1111aaaa1111aaaa1111aaaa1111",
            "after": "bbbb2222bbbb2222bbbb2222bbbb2222bbbb2222",
            "repository": {
                "name": f"wh-{suffix}",
                "full_name": f"cognicode-verify/wh-{suffix}",
                "owner": {"login": "cognicode-verify"},
            },
            "head_commit": {"message": "Webhook push", "author": {"name": "CI"}},
            "commits": [{"added": ["README.md"], "modified": [], "removed": []}],
        }
        raw_body = json.dumps(push_payload).encode("utf-8")
        valid_sig = _sign_webhook(webhook_secret, raw_body)
        delivery_id = f"delivery-{suffix}"

        with (
            patch("app.api.sync.get_settings", return_value=test_settings),
            patch("app.api.sync.schedule_incremental_sync") as mock_sched,
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # 1. Invalid signature -> 401
                bad_sig = await client.post(
                    "/api/v1/webhooks/github",
                    content=raw_body,
                    headers={
                        "X-GitHub-Event": "push",
                        "X-Hub-Signature-256": "sha256=badsignature",
                        "X-GitHub-Delivery": delivery_id,
                    },
                )
                assert bad_sig.status_code == 401
                mock_sched.assert_not_called()

                # 2. Valid push webhook -> 202 queued
                ok_resp = await client.post(
                    "/api/v1/webhooks/github",
                    content=raw_body,
                    headers={
                        "X-GitHub-Event": "push",
                        "X-Hub-Signature-256": valid_sig,
                        "X-GitHub-Delivery": delivery_id,
                    },
                )
                assert ok_resp.status_code == 202
                ok_body = ok_resp.json()
                assert ok_body["status"] == "queued"
                assert ok_body["delivery_id"] == delivery_id
                assert mock_sched.call_count == 1

                # 3. Duplicate X-GitHub-Delivery -> 200 duplicate, no second sync queued
                dup_resp = await client.post(
                    "/api/v1/webhooks/github",
                    content=raw_body,
                    headers={
                        "X-GitHub-Event": "push",
                        "X-Hub-Signature-256": valid_sig,
                        "X-GitHub-Delivery": delivery_id,
                    },
                )
                assert dup_resp.status_code == 200
                assert dup_resp.json()["status"] == "duplicate"
                assert mock_sched.call_count == 1

                # 4. Manual check_updates handling GitHub rate limit gracefully -> 429
                with patch(
                    "app.api.sync.check_repository_updates",
                    new=AsyncMock(side_effect=GitHubRateLimitError("Rate limit exceeded")),
                ):
                    rl_resp = await client.post(
                        f"/api/v1/repositories/{created_repo_id}/sync/check"
                    )
                    assert rl_resp.status_code == 429
                    assert "rate limit" in rl_resp.json()["detail"].lower()

                # 5. Manual sync/status endpoint check
                st_resp = await client.get(f"/api/v1/repositories/{created_repo_id}/sync/status")
                assert st_resp.status_code == 200
                assert st_resp.json()["is_syncing"] is True
    finally:
        if created_repo_id is not None:
            async with AsyncSessionLocal() as db:
                row = await db.scalar(select(Repository).where(Repository.id == created_repo_id))
                if row is not None:
                    await db.delete(row)
                await db.commit()


@pytest.mark.asyncio
async def test_failed_sync_then_manual_retry_up_to_date_and_atomic_embedding_rollback(
    tmp_path: Path,
) -> None:
    """Verify up-to-date manual sync, atomic rollback after embeddings, and successful manual retry."""
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected.")

    from app.ingestion.github_client import GitHubCommitInfo

    local_repo = tmp_path / "retry-repo"
    c1_sha = _init_git_repo(
        local_repo,
        {"src/app.py": "def greet():\n    return 'hello v1'\n"},
        message="v1",
    )

    suffix = uuid.uuid4().hex[:8]
    created_repo_id: uuid.UUID | None = None
    cfg = Settings(repo_storage_dir=tmp_path / "clone_tmp", openai_api_key="")

    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=f"https://github.com/cognicode-verify/retry-{suffix}",
                owner="cognicode-verify",
                name=f"retry-{suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            created_repo_id = repo.id
            v1 = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=f"queued-{suffix}",
                status=VersionStatus.QUEUED,
                progress_pct=0,
            )
            db.add(v1)
            await db.commit()
            v1_id = v1.id

        await run_ingestion_job(
            repository_id=created_repo_id,
            version_id=v1_id,
            settings=cfg,
            clone_url_override=str(local_repo),
        )

        # 1. Manual sync with no changes -> 200 up_to_date
        c1_info = GitHubCommitInfo(sha=c1_sha, message="v1", author="Dev", committed_at=None)
        with patch("app.api.sync.fetch_latest_commit", new=AsyncMock(return_value=c1_info)):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                up_resp = await client.post(f"/api/v1/repositories/{created_repo_id}/sync")
                assert up_resp.status_code == 200
                assert up_resp.json()["status"] == "up_to_date"

        # 2. Push c2 locally, simulate failure AFTER embeddings stage (commit=False must preserve rollback!)
        (local_repo / "src/app.py").write_text("def greet():\n    return 'hello v2'\n", encoding="utf-8")
        _run_git(local_repo, "add", ".")
        _run_git(local_repo, "commit", "-m", "v2")
        c2_sha = _run_git(local_repo, "rev-parse", "HEAD")

        c2_info = GitHubCommitInfo(sha=c2_sha, message="v2", author="Dev", committed_at=None)
        with (
            patch("app.api.sync.fetch_latest_commit", new=AsyncMock(return_value=c2_info)),
            patch("app.api.sync.schedule_incremental_sync") as mock_sched,
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                q1 = await client.post(f"/api/v1/repositories/{created_repo_id}/sync")
                assert q1.status_code == 202
                ev1_id = uuid.UUID(q1.json()["sync_event"]["id"])
                assert mock_sched.call_count == 1

        class _BoomEmbedder(OpenAIEmbeddingClient):
            def __init__(self) -> None:
                self.settings = cfg

            async def embed_texts(self, texts: list[str], max_retries: int = 3) -> list[list[float]]:
                return [[0.02] * cfg.embedding_dimensions for _ in texts]

        with patch.object(
            sync_service,
            "_format_change_summary",
            side_effect=RuntimeError("Post-embedding failure"),
        ):
            await sync_service.run_incremental_sync_job(
                repository_id=created_repo_id,
                sync_event_id=ev1_id,
                settings=cfg,
                clone_url_override=str(local_repo),
                embedder=_BoomEmbedder(),
            )

        async with AsyncSessionLocal() as db:
            repo_mid = await db.scalar(select(Repository).where(Repository.id == created_repo_id))
            assert repo_mid is not None and repo_mid.active_version_id == v1_id
            vers_mid = (
                await db.scalars(
                    select(RepositoryVersion).where(RepositoryVersion.repository_id == created_repo_id)
                )
            ).all()
            assert [v.id for v in vers_mid] == [v1_id]
            ev1_row = await db.scalar(select(RepositorySyncEvent).where(RepositorySyncEvent.id == ev1_id))
            assert ev1_row is not None and ev1_row.status == SyncStatus.FAILED

        # 3. Retry manual sync -> queues new event & completes atomically
        with (
            patch("app.api.sync.fetch_latest_commit", new=AsyncMock(return_value=c2_info)),
            patch("app.api.sync.schedule_incremental_sync") as mock_sched2,
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                q2 = await client.post(f"/api/v1/repositories/{created_repo_id}/sync")
                assert q2.status_code == 202
                ev2_id = uuid.UUID(q2.json()["sync_event"]["id"])
                assert ev2_id != ev1_id
                assert mock_sched2.call_count == 1

        await sync_service.run_incremental_sync_job(
            repository_id=created_repo_id,
            sync_event_id=ev2_id,
            settings=cfg,
            clone_url_override=str(local_repo),
            embedder=_BoomEmbedder(),
        )

        async with AsyncSessionLocal() as db:
            repo_end = await db.scalar(select(Repository).where(Repository.id == created_repo_id))
            assert repo_end is not None and repo_end.active_version_id != v1_id
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                hist_resp = await client.get(f"/api/v1/repositories/{created_repo_id}/sync/history")
                assert hist_resp.status_code == 200
                statuses = [e["status"] for e in hist_resp.json()]
                assert statuses == ["COMPLETED", "FAILED"]
                act_resp = await client.get(f"/api/v1/repositories/{created_repo_id}/activity")
                assert act_resp.status_code == 200
                assert act_resp.json()["indexed_commit_sha"] == c2_sha
                assert act_resp.json()["last_successful_sync_at"] is not None
    finally:
        if created_repo_id is not None:
            async with AsyncSessionLocal() as db:
                row = await db.scalar(select(Repository).where(Repository.id == created_repo_id))
                if row is not None:
                    await db.delete(row)
                await db.commit()
