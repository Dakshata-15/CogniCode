import { BrowserRouter, Route, Routes } from "react-router-dom";
import { MainLayout } from "./layouts/MainLayout";
import { ArchitecturePage } from "./pages/ArchitecturePage";
import { BenchmarksPage } from "./pages/BenchmarksPage";
import { ChatPage } from "./pages/ChatPage";
import { ContributionsPage } from "./pages/ContributionsPage";
import { DashboardPage } from "./pages/DashboardPage";
import { ExplorerPage } from "./pages/ExplorerPage";
import { ImpactAnalysisPage } from "./pages/ImpactAnalysisPage";
import { RepositoriesPage } from "./pages/RepositoriesPage";
import { ActivityPage } from "./pages/ActivityPage";
import { SettingsPage } from "./pages/SettingsPage";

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
          <Route path="activity" element={<ActivityPage />} />
          <Route path="contributions" element={<ContributionsPage />} />
          <Route path="benchmarks" element={<BenchmarksPage />} />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

export default App;
