"""Phase 1 FastAPI endpoint tests."""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.database import get_db
from app.database.session import DatabaseHealth
from app.main import app
from app.models.enums import VersionStatus
from app.models.repository import Repository, RepositoryVersion


@pytest.mark.asyncio
async def test_root_and_settings_do_not_expose_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.settings.get_settings",
        lambda: Settings(openai_api_key="", github_token="", github_webhook_secret=""),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        root_resp = await client.get("/")
        assert root_resp.status_code == 200
        assert root_resp.json()["name"] == "CogniCode"

        settings_resp = await client.get("/api/v1/settings")
        assert settings_resp.status_code == 200
        data = settings_resp.json()
        assert "openai_api_key" not in data
        assert "github_token" not in data
        assert "github_webhook_secret" not in data
        assert data["openai_configured"] is False
        assert data["github_token_configured"] is False


@pytest.mark.asyncio
async def test_health_endpoint_reports_ok_when_pgvector_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_health() -> DatabaseHealth:
        return DatabaseHealth(connected=True, pgvector_enabled=True)

    monkeypatch.setattr("app.api.health.check_database_health", fake_health)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["database_connected"] is True
        assert body["pgvector_enabled"] is True


@pytest.mark.asyncio
async def test_health_endpoint_reports_degraded_when_db_down(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_health() -> DatabaseHealth:
        return DatabaseHealth(connected=False, pgvector_enabled=False, error="Connection refused")

    monkeypatch.setattr("app.api.health.check_database_health", fake_health)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/api/v1/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "degraded"
        assert body["database_connected"] is False


@pytest.mark.asyncio
async def test_register_repository_rejects_invalid_url() -> None:
    fake_db = AsyncMock()
    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.post(
                "/api/v1/repositories",
                json={"url": "http://evil.local/owner/repo"},
            )
            assert resp.status_code == 422
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_register_and_list_repositories_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    scheduled: list[tuple[uuid.UUID, uuid.UUID]] = []
    monkeypatch.setattr(
        "app.api.repositories.schedule_ingestion",
        lambda repo_id, version_id: scheduled.append((repo_id, version_id)),
    )
    now = datetime.now(timezone.utc)
    repo_id = uuid.uuid4()
    version_id = uuid.uuid4()

    created_version = RepositoryVersion(
        id=version_id,
        repository_id=repo_id,
        commit_sha="pending-ingestion",
        status=VersionStatus.QUEUED,
        progress_pct=0,
        languages_json={},
        stats_json={"phase": "Phase 1 - Foundation"},
        created_at=now,
    )
    created_repo = Repository(
        id=repo_id,
        url="https://github.com/spring-projects/spring-petclinic",
        owner="spring-projects",
        name="spring-petclinic",
        default_branch="main",
        is_private=False,
        created_at=now,
        updated_at=now,
        versions=[created_version],
    )

    fake_db = AsyncMock()
    fake_db.add = MagicMock()
    # 1st scalar: check duplicate -> None; 2nd scalar: reload with versions -> created_repo
    fake_db.scalar = AsyncMock(side_effect=[None, created_repo])

    scalars_result = MagicMock()
    scalars_result.all.return_value = [created_repo]
    fake_db.scalars = AsyncMock(return_value=scalars_result)

    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            create_resp = await client.post(
                "/api/v1/repositories",
                json={"url": "https://github.com/spring-projects/spring-petclinic/"},
            )
            assert create_resp.status_code == 201
            created = create_resp.json()
            assert created["owner"] == "spring-projects"
            assert created["name"] == "spring-petclinic"
            assert created["latest_version"]["status"] == "QUEUED"

            list_resp = await client.get("/api/v1/repositories")
            assert list_resp.status_code == 200
            listed = list_resp.json()
            assert listed["total"] == 1
            assert listed["items"][0]["url"] == "https://github.com/spring-projects/spring-petclinic"
    finally:
        app.dependency_overrides.clear()
