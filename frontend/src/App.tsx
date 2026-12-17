import { Navigate, Route, Routes, useMatch } from "react-router-dom";
import { AppProvider, useApp } from "./lib/context";
import { useTheme } from "./lib/theme";
import AuthGate from "./components/AuthGate";
import { AppShell } from "./components/AppShell";
import { Button, Empty, Spinner } from "./components/ui";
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
  const { status, statusError, reloadStatus, lastAction } = useApp();
  const { mode, cycle } = useTheme();

  // Resolve the account before mounting a page. Its data belongs to this binding.
  if (!status) {
    return (
      <main className="flex min-h-screen items-center justify-center">
        {statusError ? (
          <Empty title="无法读取同步状态" note={statusError}
            action={<Button onClick={() => void reloadStatus()}>重试</Button>} />
        ) : (
          <div role="status" className="muted flex items-center gap-2 text-sm">
            <Spinner /> 正在读取同步状态…
          </div>
        )}
      </main>
    );
  }

  return (
    <AppShell
      account={status?.account ?? null}
      lastSyncedAt={status?.last_synced_at ?? null}
      stale={status?.stale ?? true}
      themeMode={mode}
      onCycleTheme={cycle}
    >
      {lastAction ? (
        <div role="status" className="card-soft mb-4 flex flex-wrap justify-between gap-2 px-4 py-3 text-[13px]">
          {lastAction}
        </div>
      ) : null}
      <Routes key={status.account.binding_id ?? "unbound"}>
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
