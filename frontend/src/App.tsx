import { BrowserRouter, Route, Routes } from "react-router-dom";
import { MainLayout } from "./layouts/MainLayout";
import { DashboardPage } from "./pages/DashboardPage";
import { RepositoriesPage } from "./pages/RepositoriesPage";
import { SettingsPage } from "./pages/SettingsPage";
import { PhasePlaceholderPage } from "./pages/PhasePlaceholderPage";

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<MainLayout />}>
          <Route index element={<DashboardPage />} />
          <Route path="repositories" element={<RepositoriesPage />} />
          <Route
            path="explorer"
            element={
              <PhasePlaceholderPage
                title="Repository Explorer"
                phase="Phase 2"
                description="Browse the indexed file tree, view syntax-highlighted source code, and inspect Tree-sitter extracted classes, functions, and Spring annotations."
                plannedCapabilities={[
                  "Interactive folder & file tree filtered from ignored/secret files",
                  "Syntax-highlighted source viewer with line numbers",
                  "Symbol & Spring Boot annotation inspector sidebar",
                ]}
              />
            }
          />
          <Route
            path="chat"
            element={
              <PhasePlaceholderPage
                title="AI Code Chat"
                phase="Phase 4"
                description="Evidence-verified repository Q&A powered by Hybrid RAG (pgvector + BM25 + RRF) and an independent citation verifier."
                plannedCapabilities={[
                  "Repository-scoped conversation threads",
                  "VERIFIED / PARTIALLY VERIFIED / INSUFFICIENT EVIDENCE badges",
                  "Expandable line-level citations linking directly to source code",
                ]}
              />
            }
          />
          <Route
            path="architecture"
            element={
              <PhasePlaceholderPage
                title="Architecture Explorer"
                phase="Phase 5"
                description="Interactive React Flow dependency visualization mapping modules, classes, and Spring Boot layers."
                plannedCapabilities={[
                  "Controller -> Service -> Repository -> Entity graph layers",
                  "Verified static references vs inferred edges clearly distinguished",
                  "Filter by module/component type and jump to source",
                ]}
              />
            }
          />
          <Route
            path="impact"
            element={
              <PhasePlaceholderPage
                title="Code Change Impact Analysis"
                phase="Phase 5"
                description="Static-analysis estimate of direct dependents and downstream components affected when a file or symbol changes."
                plannedCapabilities={[
                  "Direct dependents vs downstream impact separation",
                  "Supporting source citations and connection rationale",
                ]}
              />
            }
          />
          <Route
            path="activity"
            element={
              <PhasePlaceholderPage
                title="Repository Activity & Sync"
                phase="Phase 6"
                description="Commit SHA tracking, HMAC-verified GitHub webhooks, Git diff incremental re-indexing, and manual Sync Now."
                plannedCapabilities={[
                  "Added, modified, and deleted file tracking across commits",
                  "Incremental re-parsing and stale chunk pruning",
                ]}
              />
            }
          />
          <Route
            path="contributions"
            element={
              <PhasePlaceholderPage
                title="Contribution Assistant (MCP)"
                phase="Phase 7"
                description="Controlled GitHub automation via Model Context Protocol with mandatory human review before any external action."
                plannedCapabilities={[
                  "Beginner-friendly issue discovery and contribution suggestions",
                  "Draft GitHub issues & PRs with explicit Approve / Reject controls",
                ]}
              />
            }
          />
          <Route
            path="benchmarks"
            element={
              <PhasePlaceholderPage
                title="Benchmark & Evaluation"
                phase="Phase 3"
                description="Quantitative retrieval evaluation comparing BM25, Vector, Hybrid RRF, and Reranked pipelines."
                plannedCapabilities={[
                  "Recall@5, MRR, citation validity, precision, and abstention accuracy",
                  "Versioned benchmark runs persisted in PostgreSQL",
                ]}
              />
            }
          />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

export default App;
