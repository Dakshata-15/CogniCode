import { BrowserRouter, Route, Routes } from "react-router-dom";
import { MainLayout } from "./layouts/MainLayout";
import { ArchitecturePage } from "./pages/ArchitecturePage";
import { BenchmarksPage } from "./pages/BenchmarksPage";
import { ChatPage } from "./pages/ChatPage";
import { DashboardPage } from "./pages/DashboardPage";
import { ExplorerPage } from "./pages/ExplorerPage";
import { ImpactAnalysisPage } from "./pages/ImpactAnalysisPage";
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
          <Route path="explorer" element={<ExplorerPage />} />
          <Route path="chat" element={<ChatPage />} />
          <Route path="architecture" element={<ArchitecturePage />} />
          <Route path="impact" element={<ImpactAnalysisPage />} />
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
          <Route path="benchmarks" element={<BenchmarksPage />} />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

export default App;
