"""Phase 5 unit & PostgreSQL integration tests for Architecture Graph and Change Impact Analysis."""

import hashlib
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select

from app.architecture.graph_builder import deduplicate_edges
from app.database.session import AsyncSessionLocal, check_database_health
from app.main import app
from app.models.enums import DependencyConfidence, DependencyType, SymbolType, VersionStatus
from app.models.repository import (
    Dependency,
    IndexedFile,
    Repository,
    RepositoryVersion,
    Symbol,
)
from app.parsing.registry import parse_source_file, resolve_dependency_target


def test_deduplicate_edges_merges_evidence_lines_and_skips_self_loops() -> None:
    f1, f2 = uuid.uuid4(), uuid.uuid4()
    v_id = uuid.uuid4()
    deps = [
        Dependency(
            version_id=v_id,
            source_file_id=f1,
            target_file_id=f2,
            target_name="OrderService",
            dependency_type=DependencyType.INJECTS,
            confidence=DependencyConfidence.VERIFIED_STATIC,
            evidence_line=15,
        ),
        Dependency(
            version_id=v_id,
            source_file_id=f1,
            target_file_id=f2,
            target_name="OrderService",
            dependency_type=DependencyType.INJECTS,
            confidence=DependencyConfidence.VERIFIED_STATIC,
            evidence_line=22,
        ),
        # Self-loop must be dropped
        Dependency(
            version_id=v_id,
            source_file_id=f1,
            target_file_id=f1,
            target_name="OrderController",
            dependency_type=DependencyType.IMPORT,
            confidence=DependencyConfidence.VERIFIED_STATIC,
            evidence_line=3,
        ),
    ]
    edges = deduplicate_edges(deps, {f1, f2})
    assert len(edges) == 1
    assert edges[0].evidence_lines == [15, 22]


@pytest.mark.asyncio
async def test_architecture_and_impact_end_to_end_with_cycles_isolation_and_limits() -> None:
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL not connected.")

    suffix = uuid.uuid4().hex[:8]
    created_repos: list[uuid.UUID] = []

    try:
        async with AsyncSessionLocal() as db:
            # Repo A with two versions (v1 stale, v2 active) + Repo B for isolation
            repo_a = Repository(
                url=f"https://github.com/cognicode-verify/phase5-a-{suffix}",
                owner="cognicode-verify",
                name=f"phase5-a-{suffix}",
                default_branch="main",
            )
            repo_b = Repository(
                url=f"https://github.com/cognicode-verify/phase5-b-{suffix}",
                owner="cognicode-verify",
                name=f"phase5-b-{suffix}",
                default_branch="main",
            )
            db.add_all([repo_a, repo_b])
            await db.flush()
            created_repos.extend([repo_a.id, repo_b.id])

            v1 = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"v1-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            v2 = RepositoryVersion(
                repository_id=repo_a.id,
                commit_sha=f"v2-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            vb = RepositoryVersion(
                repository_id=repo_b.id,
                commit_sha=f"vb-{suffix}",
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add_all([v1, v2, vb])
            await db.flush()
            repo_a.active_version_id = v2.id
            repo_b.active_version_id = vb.id

            async def make_component(
                version_id: uuid.UUID,
                path: str,
                sym_name: str,
                sym_type: SymbolType,
            ) -> tuple[IndexedFile, Symbol]:
                code = f"// {sym_name}\nclass {sym_name} {{}}\n"
                f = IndexedFile(
                    version_id=version_id,
                    file_path=path,
                    language="java",
                    sha256=hashlib.sha256(code.encode()).hexdigest(),
                    size_bytes=len(code),
                    line_count=2,
                    content=code,
                    is_important=True,
                )
                db.add(f)
                await db.flush()
                s = Symbol(
                    version_id=version_id,
                    file_id=f.id,
                    name=sym_name,
                    qualified_name=f"com.shop.{sym_name}",
                    symbol_type=sym_type,
                    annotations=[],
                    signature=f"class {sym_name}",
                    start_line=2,
                    end_line=2,
                )
                db.add(s)
                await db.flush()
                return f, s

            # v1 legacy file (must stay isolated to v1)
            f_v1, _ = await make_component(v1.id, "src/OldLegacy.java", "OldLegacy", SymbolType.CLASS)
            # Repo B file (must stay isolated to repo_b)
            f_rb, _ = await make_component(vb.id, "src/OtherRepo.java", "OtherRepo", SymbolType.CLASS)

            # v2 Spring Boot architecture + cycle (ServiceA <-> ServiceB) + Test + Isolated leaf
            f_ctrl, s_ctrl = await make_component(v2.id, "src/OrderController.java", "OrderController", SymbolType.CONTROLLER)
            f_srv_a, s_srv_a = await make_component(v2.id, "src/OrderService.java", "OrderService", SymbolType.SERVICE)
            f_srv_b, s_srv_b = await make_component(v2.id, "src/PricingService.java", "PricingService", SymbolType.SERVICE)
            f_repo, s_repo = await make_component(v2.id, "src/OrderRepository.java", "OrderRepository", SymbolType.REPOSITORY)
            f_ent, s_ent = await make_component(v2.id, "src/Order.java", "Order", SymbolType.ENTITY)
            f_test, _ = await make_component(v2.id, "src/test/OrderServiceTests.java", "OrderServiceTests", SymbolType.CLASS)
            f_orphan, _ = await make_component(v2.id, "src/IsolatedUtil.java", "IsolatedUtil", SymbolType.CLASS)

            # Edges:
            # OrderController -> OrderService (duplicate lines)
            # OrderService -> OrderRepository -> Order (Entity)
            # Cycle: OrderService <-> PricingService
            # Test: OrderServiceTests -> OrderService
            db.add_all(
                [
                    Dependency(
                        version_id=v2.id,
                        source_file_id=f_ctrl.id,
                        source_symbol_id=s_ctrl.id,
                        target_file_id=f_srv_a.id,
                        target_symbol_id=s_srv_a.id,
                        target_name="OrderService",
                        dependency_type=DependencyType.INJECTS,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                        evidence_line=10,
                    ),
                    Dependency(
                        version_id=v2.id,
                        source_file_id=f_ctrl.id,
                        source_symbol_id=s_ctrl.id,
                        target_file_id=f_srv_a.id,
                        target_symbol_id=s_srv_a.id,
                        target_name="OrderService",
                        dependency_type=DependencyType.INJECTS,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                        evidence_line=14,
                    ),
                    Dependency(
                        version_id=v2.id,
                        source_file_id=f_srv_a.id,
                        source_symbol_id=s_srv_a.id,
                        target_file_id=f_repo.id,
                        target_symbol_id=s_repo.id,
                        target_name="OrderRepository",
                        dependency_type=DependencyType.INJECTS,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                        evidence_line=8,
                    ),
                    Dependency(
                        version_id=v2.id,
                        source_file_id=f_repo.id,
                        source_symbol_id=s_repo.id,
                        target_file_id=f_ent.id,
                        target_symbol_id=s_ent.id,
                        target_name="Order",
                        dependency_type=DependencyType.IMPORT,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                        evidence_line=3,
                    ),
                    # Cycle between OrderService and PricingService
                    Dependency(
                        version_id=v2.id,
                        source_file_id=f_srv_a.id,
                        source_symbol_id=s_srv_a.id,
                        target_file_id=f_srv_b.id,
                        target_symbol_id=s_srv_b.id,
                        target_name="PricingService",
                        dependency_type=DependencyType.INJECTS,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                        evidence_line=9,
                    ),
                    Dependency(
                        version_id=v2.id,
                        source_file_id=f_srv_b.id,
                        source_symbol_id=s_srv_b.id,
                        target_file_id=f_srv_a.id,
                        target_symbol_id=s_srv_a.id,
                        target_name="OrderService",
                        dependency_type=DependencyType.INJECTS,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                        evidence_line=7,
                    ),
                    Dependency(
                        version_id=v2.id,
                        source_file_id=f_test.id,
                        target_file_id=f_srv_a.id,
                        target_symbol_id=s_srv_a.id,
                        target_name="OrderService",
                        dependency_type=DependencyType.IMPORT,
                        confidence=DependencyConfidence.VERIFIED_STATIC,
                        evidence_line=2,
                    ),
                ]
            )
            await db.commit()

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. Architecture graph retrieval + duplicate edge collapsing + test exclusion
            graph_resp = await client.get(f"/api/v1/repositories/{repo_a.id}/architecture")
            assert graph_resp.status_code == 200
            g = graph_resp.json()
            labels = {n["label"] for n in g["nodes"]}
            assert {"OrderController", "OrderService", "PricingService", "OrderRepository", "Order"} <= labels
            assert "OldLegacy" not in labels
            assert "OtherRepo" not in labels
            assert "OrderServiceTests" not in labels

            ctrl_to_srv = [
                e for e in g["edges"] if e["source"] == str(f_ctrl.id) and e["target"] == str(f_srv_a.id)
            ]
            assert len(ctrl_to_srv) == 1
            assert ctrl_to_srv[0]["evidence_lines"] == [10, 14]

            # 2. Version isolation: querying v1 explicitly returns v1's OldLegacy only
            v1_resp = await client.get(
                f"/api/v1/repositories/{repo_a.id}/architecture",
                params={"version_id": str(v1.id)},
            )
            assert v1_resp.status_code == 200
            v1_labels = {n["label"] for n in v1_resp.json()["nodes"]}
            assert v1_labels == {"OldLegacy"}

            # 3. Large graph limit truncation
            lim_resp = await client.get(
                f"/api/v1/repositories/{repo_a.id}/architecture",
                params={"limit": 2},
            )
            assert lim_resp.status_code == 200
            lim_body = lim_resp.json()
            assert len(lim_body["nodes"]) == 2
            assert lim_body["truncated"] is True
            assert lim_body["total_nodes_available"] >= 5

            # 4. Node details & direct dependencies + cross-repo 404 isolation
            det_resp = await client.get(
                f"/api/v1/repositories/{repo_a.id}/architecture/nodes/{f_srv_a.id}"
            )
            assert det_resp.status_code == 200
            assert len(det_resp.json()["incoming_edges"]) == 3  # Controller, PricingService, Test
            assert len(det_resp.json()["outgoing_edges"]) == 2  # OrderRepository, PricingService

            deps_resp = await client.get(
                f"/api/v1/repositories/{repo_a.id}/architecture/nodes/{f_srv_a.id}/dependencies"
            )
            assert deps_resp.status_code == 200
            assert len(deps_resp.json()["direct_dependencies"]) == 2

            # Repo B node requested under Repo A -> 404
            iso_node = await client.get(
                f"/api/v1/repositories/{repo_a.id}/architecture/nodes/{f_rb.id}"
            )
            assert iso_node.status_code == 404

            # Invalid node UUID -> 422; unknown UUID -> 404
            bad_uuid = await client.get(
                f"/api/v1/repositories/{repo_a.id}/architecture/nodes/not-a-uuid"
            )
            assert bad_uuid.status_code == 422
            missing_node = await client.get(
                f"/api/v1/repositories/{repo_a.id}/architecture/nodes/{uuid.uuid4()}"
            )
            assert missing_node.status_code == 404

            # 5. Change Impact Analysis on Order (Entity):
            # Direct (depth 1): OrderRepository
            # Indirect (depth 2+): OrderService, OrderController, PricingService (via cycle!)
            # Related tests: OrderServiceTests
            imp_resp = await client.post(
                f"/api/v1/repositories/{repo_a.id}/impact-analysis",
                json={"target_type": "file", "node_id": str(f_ent.id), "max_depth": 5},
            )
            assert imp_resp.status_code == 200
            rep = imp_resp.json()
            direct_labels = {d["node"]["label"] for d in rep["direct_dependents"]}
            indirect_labels = {d["node"]["label"] for d in rep["indirect_impacts"]}
            test_labels = {d["node"]["label"] for d in rep["related_tests"]}

            assert direct_labels == {"OrderRepository"}
            assert {"OrderService", "OrderController", "PricingService"} <= indirect_labels
            assert "OrderServiceTests" in test_labels
            assert rep["summary"]["cycles_detected"] >= 1
            assert len(rep["limitations"]) >= 1

            # 6. Detailed impact paths endpoint: OrderController -> OrderService -> OrderRepository -> Order
            paths_resp = await client.get(
                f"/api/v1/repositories/{repo_a.id}/impact-analysis/paths",
                params={"target_id": str(f_ent.id), "affected_id": str(f_ctrl.id)},
            )
            assert paths_resp.status_code == 200
            paths = paths_resp.json()["paths"]
            assert len(paths) >= 1
            assert paths[0][0]["from_label"] == "OrderController"
            assert paths[0][-1]["to_label"] == "Order"

            # 7. Missing dependency information on isolated file -> clean empty report (not 500)
            orphan_imp = await client.post(
                f"/api/v1/repositories/{repo_a.id}/impact-analysis",
                json={"target_type": "file", "node_id": str(f_orphan.id)},
            )
            assert orphan_imp.status_code == 200
            assert orphan_imp.json()["summary"]["direct_dependents_count"] == 0
            assert orphan_imp.json()["summary"]["indirect_impacts_count"] == 0

            # 8. Invalid symbol_id -> 404; empty request -> 422
            bad_imp = await client.post(
                f"/api/v1/repositories/{repo_a.id}/impact-analysis",
                json={"target_type": "symbol", "symbol_id": str(uuid.uuid4())},
            )
            assert bad_imp.status_code == 404
            empty_imp = await client.post(
                f"/api/v1/repositories/{repo_a.id}/impact-analysis",
                json={"target_type": "file"},
            )
            assert empty_imp.status_code == 422
    finally:
        async with AsyncSessionLocal() as db:
            for rid in created_repos:
                row = await db.scalar(select(Repository).where(Repository.id == rid))
                if row is not None:
                    await db.delete(row)
            await db.commit()


@pytest.mark.asyncio
async def test_same_package_java_impact_analysis_end_to_end() -> None:
    health = await check_database_health()
    if not health.connected:
        pytest.skip("PostgreSQL database is not reachable")

    files = {
        "src/main/java/com/acme/owner/BaseEntity.java": (
            "package com.acme.owner;\npublic class BaseEntity { private Integer id; }\n"
        ),
        "src/main/java/com/acme/owner/Owner.java": (
            "package com.acme.owner;\npublic class Owner extends BaseEntity { private String city; }\n"
        ),
        "src/main/java/com/acme/owner/OwnerRepository.java": (
            "package com.acme.owner;\n"
            "import org.springframework.data.jpa.repository.JpaRepository;\n"
            "public interface OwnerRepository extends JpaRepository<Owner, Integer> {}\n"
        ),
        "src/main/java/com/acme/owner/OwnerController.java": (
            "package com.acme.owner;\n"
            "import org.springframework.stereotype.Controller;\n"
            "@Controller\n"
            "public class OwnerController {\n"
            "    private final OwnerRepository owners;\n"
            "    public OwnerController(OwnerRepository owners) { this.owners = owners; }\n"
            "    public Owner findOwner() { return new Owner(); }\n"
            "}\n"
        ),
        "src/main/java/com/acme/system/WelcomeController.java": (
            "package com.acme.system;\n"
            "import com.acme.owner.OwnerController;\n"
            "public class WelcomeController { private final OwnerController ctrl; public WelcomeController(OwnerController ctrl) { this.ctrl = ctrl; } }\n"
        ),
        "src/test/java/com/acme/owner/OwnerControllerTests.java": (
            "package com.acme.owner;\n"
            "public class OwnerControllerTests { private Owner testOwner; }\n"
        ),
    }

    created_repo_id: uuid.UUID | None = None
    suffix = uuid.uuid4().hex[:8]
    try:
        async with AsyncSessionLocal() as db:
            repo = Repository(
                url=f"https://github.com/cognicode-verify/java-impact-{suffix}",
                owner="cognicode-verify",
                name=f"java-impact-{suffix}",
                default_branch="main",
            )
            db.add(repo)
            await db.flush()
            created_repo_id = repo.id

            ver = RepositoryVersion(
                repository_id=repo.id,
                commit_sha=uuid.uuid4().hex + "0" * 8,
                status=VersionStatus.COMPLETED,
                progress_pct=100,
            )
            db.add(ver)
            await db.flush()
            repo.active_version_id = ver.id

            parsed_list = [parse_source_file(path, "java", src) for path, src in files.items()]
            file_id_by_path: dict[str, uuid.UUID] = {}
            symbol_id_by_qname: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
            symbol_id_by_short_name: dict[str, list[tuple[uuid.UUID, uuid.UUID]]] = {}

            for parsed, (path, src) in zip(parsed_list, files.items(), strict=True):
                row = IndexedFile(
                    version_id=ver.id,
                    file_path=path,
                    language="java",
                    size_bytes=len(src),
                    line_count=src.count("\n") + 1,
                    sha256=hashlib.sha256(src.encode()).hexdigest(),
                    content=src,
                    is_important=True,
                )
                db.add(row)
                await db.flush()
                file_id_by_path[path] = row.id

                for p_sym in parsed.symbols:
                    sym = Symbol(
                        file_id=row.id,
                        version_id=ver.id,
                        name=p_sym.name,
                        qualified_name=p_sym.qualified_name,
                        symbol_type=p_sym.symbol_type,
                        start_line=p_sym.start_line,
                        end_line=p_sym.end_line,
                        signature=p_sym.signature,
                        annotations=p_sym.annotations,
                    )
                    db.add(sym)
                    await db.flush()
                    symbol_id_by_qname[p_sym.qualified_name] = (row.id, sym.id)
                    symbol_id_by_short_name.setdefault(p_sym.name, []).append((row.id, sym.id))

            for parsed in parsed_list:
                src_fid = file_id_by_path[parsed.file_path]
                for dep in parsed.dependencies:
                    target_fid, target_sid = resolve_dependency_target(
                        source_file_path=parsed.file_path,
                        dep=dep,
                        file_id_by_path=file_id_by_path,
                        symbol_id_by_qname=symbol_id_by_qname,
                        symbol_id_by_short_name=symbol_id_by_short_name,
                        source_package=parsed.package_name,
                        source_imports=parsed.imports,
                    )
                    if target_fid == src_fid:
                        continue
                    src_entry = (
                        symbol_id_by_qname.get(dep.source_symbol_qualified_name)
                        if dep.source_symbol_qualified_name
                        else None
                    )
                    db.add(
                        Dependency(
                            version_id=ver.id,
                            source_file_id=src_fid,
                            source_symbol_id=src_entry[1] if src_entry else None,
                            target_file_id=target_fid,
                            target_symbol_id=target_sid,
                            target_name=dep.target_name,
                            dependency_type=dep.dependency_type,
                            confidence=dep.confidence,
                            evidence_line=dep.evidence_line,
                        )
                    )
            await db.commit()

            owner_fid = file_id_by_path["src/main/java/com/acme/owner/Owner.java"]
            base_fid = file_id_by_path["src/main/java/com/acme/owner/BaseEntity.java"]

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.post(
                f"/api/v1/repositories/{created_repo_id}/impact-analysis",
                json={"target_type": "file", "node_id": str(owner_fid), "max_depth": 5},
            )
            assert resp.status_code == 200
            rep = resp.json()
            direct_labels = {d["node"]["label"] for d in rep["direct_dependents"]}
            indirect_labels = {d["node"]["label"] for d in rep["indirect_impacts"]}
            test_labels = {d["node"]["label"] for d in rep["related_tests"]}
            outgoing_labels = {d["peer"]["label"] for d in rep["outgoing_dependencies"]}

            assert direct_labels == {"OwnerRepository", "OwnerController"}
            assert indirect_labels == {"WelcomeController"}
            assert test_labels == {"OwnerControllerTests"}
            assert outgoing_labels == {"BaseEntity"}
            assert str(base_fid) == rep["outgoing_dependencies"][0]["peer"]["id"]
    finally:
        if created_repo_id is not None:
            async with AsyncSessionLocal() as db:
                row = await db.scalar(select(Repository).where(Repository.id == created_repo_id))
                if row is not None:
                    await db.delete(row)
                await db.commit()
