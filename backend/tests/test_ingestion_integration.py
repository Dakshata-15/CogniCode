"""Phase 2 integration test: end-to-end ingestion of a real git repo into live PostgreSQL."""

from pathlib import Path
import subprocess
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.database.session import AsyncSessionLocal, check_database_health
from app.ingestion.pipeline import run_ingestion_job
from app.main import app
from app.models.enums import VersionStatus
from app.models.repository import Repository, RepositoryVersion


def _create_fixture_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    (repo_dir / ".env").write_text("SECRET_KEY=do_not_index\n", encoding="utf-8")
    (repo_dir / "ignored.tmp").write_text("ignore me", encoding="utf-8")

    java_dir = repo_dir / "src" / "main" / "java" / "com" / "acme" / "orders"
    java_dir.mkdir(parents=True)
    (java_dir / "OrderController.java").write_text(
        """package com.acme.orders;

import com.acme.orders.OrderService;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    @Autowired
    private OrderService orderService;

    @PostMapping
    public String placeOrder() {
        return orderService.processOrder();
    }
}
""",
        encoding="utf-8",
    )
    (java_dir / "OrderService.java").write_text(
        """package com.acme.orders;

@Service
public class OrderService {
    public String processOrder() {
        return "ok";
    }
}
""",
        encoding="utf-8",
    )

    fe_dir = repo_dir / "frontend" / "src"
    fe_dir.mkdir(parents=True)
    (fe_dir / "checkout.ts").write_text(
        "export async function submitOrder() { return fetch('/api/orders'); }\n",
        encoding="utf-8",
    )

    for cmd in [
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "test@cognicode.local"],
        ["git", "config", "user.name", "CogniCode Test"],
        ["git", "add", "."],
        ["git", "commit", "-m", "Initial fixture commit"],
    ]:
        subprocess.run(cmd, cwd=repo_dir, check=True, capture_output=True)


@pytest.mark.asyncio
async def test_full_ingestion_and_explorer_against_live_postgres(tmp_path: Path) -> None:
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected for live integration test.")

    fixture_repo = tmp_path / "sample-ecommerce-repo"
    _create_fixture_git_repo(fixture_repo)

    slug_suffix = uuid.uuid4().hex[:8]
    repo_url = f"https://github.com/cognicode-verify/phase2-int-{slug_suffix}"
    repo_id: uuid.UUID | None = None

    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=repo_url,
                owner="cognicode-verify",
                name=f"phase2-int-{slug_suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            version = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=f"queued-{slug_suffix}",
                status=VersionStatus.QUEUED,
                progress_pct=0,
            )
            db.add(version)
            await db.commit()
            repo_id = repo.id
            version_id = version.id

        await run_ingestion_job(
            repository_id=repo_id,
            version_id=version_id,
            settings=get_settings(),
            clone_url_override=str(fixture_repo),
        )

        async with AsyncSessionLocal() as db:
            refreshed = await db.scalar(
                select(RepositoryVersion).where(RepositoryVersion.id == version_id)
            )
            assert refreshed is not None
            assert refreshed.status == VersionStatus.COMPLETED
            assert refreshed.progress_pct == 100
            assert refreshed.stats_json["files_indexed"] >= 3
            assert refreshed.stats_json["excluded_secrets"] >= 1
            assert "java" in refreshed.languages_json
            assert "typescript" in refreshed.languages_json

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            tree_resp = await client.get(f"/api/v1/repositories/{repo_id}/tree")
            assert tree_resp.status_code == 200
            tree_body = tree_resp.json()
            assert tree_body["total_files"] >= 3

            file_resp = await client.get(
                f"/api/v1/repositories/{repo_id}/files",
                params={"path": "src/main/java/com/acme/orders/OrderController.java"},
            )
            assert file_resp.status_code == 200
            file_body = file_resp.json()
            sym_types = {s["name"]: s["symbol_type"] for s in file_body["symbols"]}
            assert sym_types["OrderController"] == "CONTROLLER"
            assert sym_types["placeOrder"] == "ENDPOINT"
            assert any(
                d["target_name"] == "OrderService"
                and d["dependency_type"] == "INJECTS"
                and d["target_file_path"] == "src/main/java/com/acme/orders/OrderService.java"
                for d in file_body["dependencies"]
            )

            search_resp = await client.get(
                f"/api/v1/repositories/{repo_id}/search", params={"q": "OrderService"}
            )
            assert search_resp.status_code == 200
            assert len(search_resp.json()["hits"]) >= 1
    finally:
        if repo_id is not None:
            async with AsyncSessionLocal() as db:
                repo_row = await db.scalar(select(Repository).where(Repository.id == repo_id))
                if repo_row is not None:
                    await db.delete(repo_row)
                    await db.commit()
