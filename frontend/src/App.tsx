import { Navigate, Route, Routes, useMatch } from "react-router-dom";
import { AppProvider, useApp } from "./lib/context";
import { useTheme } from "./lib/theme";
import AuthGate from "./components/AuthGate";
import { AppShell } from "./components/AppShell";
import OverviewPage from "./pages/Overview";
import HeartPage from "./pages/Heart";
import SleepPage from "./pages/Sleep";
import SpO2Page from "./pages/SpO2";
import StressPage from "./pages/Stress";
import WorkoutsPage from "./pages/Workouts";
import BodyPage from "./pages/Body";
import CalendarPage from "./pages/Calendar";
import SyncCenterPage from "./pages/SyncCenter";
import SettingsPage from "./pages/Settings";
import DiagnosticsPage from "./pages/Diagnostics";
import MorePage from "./pages/More";

function Shell() {
  const { status } = useApp();
  const { mode, cycle } = useTheme();

  return (
    <AppShell
      account={status?.account ?? null}
      lastSyncedAt={status?.last_synced_at ?? null}
      stale={status?.stale ?? true}
      themeMode={mode}
      onCycleTheme={cycle}
    >
      <Routes key={status?.account.binding_id ?? "unbound"}>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/heart" element={<HeartPage />} />
        <Route path="/sleep" element={<SleepPage />} />
        <Route path="/spo2" element={<SpO2Page />} />
        <Route path="/stress" element={<StressPage />} />
        <Route path="/workouts" element={<WorkoutsPage />} />
        <Route path="/body" element={<BodyPage />} />
        <Route path="/calendar" element={<CalendarPage />} />
        <Route path="/sync" element={<SyncCenterPage />} />
        <Route path="/diagnostics" element={<DiagnosticsPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/more" element={<MorePage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppShell>
  );
}

export default function App() {
  const onSyncPage = useMatch("/sync") !== null;
  return (
    <AuthGate>
      <AppProvider includeCounts={onSyncPage}>
        <Shell />
      </AppProvider>
    </AuthGate>
  );
}
