import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, type StatusPayload } from "./api";

type AppState = {
  status: StatusPayload | null;
  statusError: string | null;
  refreshKey: number;
  syncing: boolean;
  lastAction: string | null;
  reloadStatus: () => Promise<void>;
  triggerSync: (options?: {
    data_types?: string[];
    mode?: "incremental" | "backfill" | "full";
    start_date?: string;
    end_date?: string;
  }) => Promise<void>;
  bump: () => void;
};

const AppContext = createContext<AppState | null>(null);

function syncDataChanged(previous: StatusPayload, current: StatusPayload): boolean {
  if (previous.account.binding_id !== current.account.binding_id ||
      previous.account.configured !== current.account.configured ||
      previous.account.user_id_masked !== current.account.user_id_masked) {
    return true;
  }
  const successTimes = new Map(previous.types.map((type) => [type.data_type, type.last_success_at]));
  if (current.types.some((type) => type.last_success_at &&
      type.last_success_at !== successTimes.get(type.data_type))) {
    return true;
  }
  const completedJobs = new Map(
    previous.jobs.filter((job) => job.status === "done").map((job) => [job.id, job.finished_at])
  );
  return current.jobs.some((job) =>
    job.status === "done" && completedJobs.get(job.id) !== job.finished_at
  );
}

export function AppProvider({ children, includeCounts = false }: {
  children: React.ReactNode;
  includeCounts?: boolean;
}) {
  const [status, setStatus] = useState<StatusPayload | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const [lastAction, setLastAction] = useState<string | null>(null);
  const previousStatus = useRef<StatusPayload | null>(null);
  const pendingStatus = useRef<Promise<void> | null>(null);
  const countsRequested = useRef(includeCounts);

  const bump = useCallback(() => setRefreshKey((value) => value + 1), []);

  const reloadStatus = useCallback(() => {
    // A manual refresh (login, logout, sync) takes precedence over an older poll.
    const request = api.status(countsRequested.current).then(({ data }) => {
      if (pendingStatus.current !== request) return;
      const changed = previousStatus.current
        ? syncDataChanged(previousStatus.current, data)
        : data.types.some((type) => type.last_success_at);
      if (previousStatus.current?.account.binding_id !== data.account.binding_id) {
        setLastAction(null);
      }
      if (changed) bump();
      previousStatus.current = data;
      setStatus(data);
      setStatusError(null);
    }).catch((error: unknown) => {
      if (pendingStatus.current === request) {
        setStatusError(error instanceof Error ? error.message : "无法读取同步状态");
      }
    }).finally(() => {
      if (pendingStatus.current === request) pendingStatus.current = null;
    });
    pendingStatus.current = request;
    return request;
  }, [bump]);

  const triggerSync = useCallback(
    async (options?: {
      data_types?: string[];
      mode?: "incremental" | "backfill" | "full";
      start_date?: string;
      end_date?: string;
    }) => {
      setSyncing(true);
      setLastAction(null);
      try {
        const payload = await api.sync({ mode: "incremental", ...options });
        setLastAction(`已排队 ${payload.data.enqueued.length} 个同步任务，可在「同步」页查看进度。`);
        await reloadStatus();
      } catch (error) {
        setLastAction(error instanceof Error ? error.message : "同步请求失败");
      } finally {
        setSyncing(false);
      }
    },
    [reloadStatus]
  );

  useEffect(() => {
    if (!lastAction) return;
    const timer = setTimeout(() => setLastAction(null), 6000);
    return () => clearTimeout(timer);
  }, [lastAction]);

  useEffect(() => {
    const needCounts = includeCounts && !countsRequested.current;
    countsRequested.current = includeCounts;
    const poll = () => {
      if (!document.hidden && !pendingStatus.current) void reloadStatus();
    };
    if (needCounts) void reloadStatus();
    else poll();
    const timer = window.setInterval(poll, 20000);
    document.addEventListener("visibilitychange", poll);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [includeCounts, reloadStatus]);

  const value = useMemo(
    () => ({ status, statusError, refreshKey, syncing, lastAction, reloadStatus, triggerSync, bump }),
    [status, statusError, refreshKey, syncing, lastAction, reloadStatus, triggerSync, bump]
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppState {
  const context = useContext(AppContext);
  if (!context) throw new Error("useApp must be used inside AppProvider");
  return context;
}
