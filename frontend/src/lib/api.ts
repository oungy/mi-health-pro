export type Meta = {
  source: string;
  timezone?: string;
  data_as_of: string | null;
  last_synced_at: string | null;
  stale: boolean;
};

export type Envelope<T> = {
  status: "ok";
  data: T;
  meta: Meta;
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const KEY_STORAGE = "mihp-api-key";

export function getApiKey(): string {
  return localStorage.getItem(KEY_STORAGE) ?? "";
}

export function setApiKey(value: string): void {
  if (value) localStorage.setItem(KEY_STORAGE, value);
  else localStorage.removeItem(KEY_STORAGE);
}

async function request<T>(path: string, init?: RequestInit): Promise<Envelope<T>> {
  const headers = new Headers(init?.headers);
  if (init?.body) headers.set("Content-Type", "application/json");
  const key = getApiKey();
  if (key) headers.set("X-API-Key", key);

  const response = await fetch(`/api${path}`, { ...init, headers });
  const text = await response.text();
  const payload = text ? JSON.parse(text) : null;
  if (!response.ok) {
    const detail =
      (payload && (payload.detail ?? payload.error)) || `请求失败（HTTP ${response.status}）`;
    throw new ApiError(response.status, typeof detail === "string" ? detail : "请求失败");
  }
  return payload as Envelope<T>;
}

function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

/* ---------- shapes ---------- */

export type Account = {
  configured: boolean;
  connected: boolean;
  user_id_masked: string | null;
  binding_id: string | null;
  region: string;
  last_error: string | null;
};

export type SyncTypeStatus = {
  data_type: string;
  cursor_at: string | null;
  last_success_at: string | null;
  last_attempt_at: string | null;
  last_error: string | null;
  consecutive_failures: number;
  rows: number | null;
};

export type SyncJob = {
  id: string;
  data_type: string;
  mode: string;
  status: string;
  start_date: string | null;
  end_date: string | null;
  attempts: number;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  chunks?: { seq: number; start_date: string; end_date: string; status: string; records: number }[];
};

export type StatusPayload = {
  account: Account;
  types: SyncTypeStatus[];
  last_synced_at: string | null;
  stale: boolean;
  interval_minutes: number;
  auto_sync_enabled: boolean;
  backfill_days: number;
  queue: { running: number; pending: number; failed: number };
  jobs: SyncJob[];
};

export type DayActivity = {
  date: string;
  steps: number;
  distance_m: number;
  active_kcal: number;
  active_minutes?: number | null;
  collected_at?: string | null;
};

export type SleepStage = { stage: "deep" | "light" | "rem" | "awake" | "unknown"; minutes: number };

export type SleepSession = {
  id: string;
  start_at: string;
  end_at: string;
  local_date: string;
  duration_minutes: number;
  time_asleep_minutes: number;
  time_awake_minutes: number;
  sleep_score: number | null;
  is_nap: boolean;
  stages: SleepStage[];
};

export type SleepNight = Omit<SleepSession, "id" | "is_nap"> & { session_count: number };

export type SleepSummary = {
  nights: number;
  avg_asleep_minutes: number | null;
  avg_efficiency: number | null;
  avg_score: number | null;
  bedtime_stddev_minutes: number | null;
  stage_totals: Record<string, number>;
};

export type HeartSample = { ts: string; local_date: string; bpm: number; sample_type: string };

export type HeartSummary = {
  count: number;
  min: number | null;
  max: number | null;
  avg: number | null;
  resting: number | null;
  by_type: Record<string, { count: number; avg: number }>;
  truncated: boolean;
};

export type SpO2Sample = { ts: string; local_date: string; spo2_pct: number };
export type StressSample = { ts: string; local_date: string; stress_score: number; level: string };

export type Workout = {
  id: string;
  workout_id: string;
  activity_type: string;
  start_at: string;
  end_at: string;
  local_date: string;
  duration_minutes: number;
  distance_m: number | null;
  calories_kcal: number | null;
  avg_heart_rate_bpm: number | null;
  max_heart_rate_bpm: number | null;
  total_steps: number | null;
  details: Record<string, unknown> | null;
};

export type BodyMeasurement = {
  id: string;
  ts: string;
  local_date: string;
  weight_kg: number;
  bmi: number | null;
  body_fat_pct: number | null;
  muscle_mass_kg: number | null;
  water_pct: number | null;
  bone_mass_kg: number | null;
  visceral_fat_score: number | null;
  basal_metabolism_kcal: number | null;
  metabolic_age: number | null;
};

export type CalendarDay = {
  date: string;
  steps: number | null;
  sleep_minutes: number | null;
  resting_hr: number | null;
  spo2: number | null;
  stress: number | null;
  workouts: number;
};

export type TrendPoint = { bucket: string; label: string; value: number | null };
export type TrendPayload = {
  metric: string;
  granularity: string;
  points: TrendPoint[];
  summary: { count: number; avg: number | null; min: number | null; max: number | null; total: number | null };
  start: string;
  end: string;
};

export type Overview = {
  date: string;
  activity: {
    available: boolean;
    steps: number;
    distance_m: number;
    active_kcal: number;
    active_minutes: number;
    active_minutes_available?: boolean;
    goals: Record<string, number>;
    rings: { steps: number; active_kcal: number; active_minutes: number };
  };
  heart: {
    latest_bpm: number | null;
    latest_at: string | null;
    resting_bpm: number | null;
    min_bpm: number | null;
    max_bpm: number | null;
    samples: number;
  };
  sleep: {
    session_count: number;
    start_at: string;
    end_at: string;
    duration_minutes: number;
    asleep_minutes: number;
    awake_minutes: number;
    efficiency: number | null;
    score: number | null;
    is_nap: boolean;
    stages: SleepStage[];
  } | null;
  spo2: { latest: number | null; min: number | null; avg: number | null; samples: number };
  stress: { latest: number | null; avg: number | null; level: string | null; samples: number };
  body: BodyMeasurement | null;
  workouts: Workout[];
};

export type ApiKeyRecord = {
  id: string;
  name: string;
  prefix: string;
  scopes: string;
  created_at: string;
  last_used_at: string | null;
};

export type DesktopKey = { id: string; name: string; prefix: string; sync: boolean };
export type DesktopMcpStatus = {
  enabled: boolean;
  running: boolean;
  port: number;
  url: string;
  error: string | null;
  keys: DesktopKey[];
};

export type SettingsPayload = {
  sync_interval_minutes: number;
  min_interval_minutes: number;
  auto_sync_enabled: boolean;
  timezone: string;
  region: string;
  require_auth: boolean;
  backfill_days: number;
  chunk_days: number;
  stale_minutes: number;
  mcp_path: string;
};

/* ---------- endpoints ---------- */

export const api = {
  status: (includeCounts = true) =>
    request<StatusPayload>(includeCounts ? "/status" : "/status?include_counts=false"),
  account: () => request<Account>("/account"),
  overview: (date?: string) => request<Overview>(`/overview${query({ date })}`),
  daily: (start?: string, end?: string) =>
    request<{ days: DayActivity[]; start: string; end: string }>(`/daily${query({ start, end })}`),
  heartRate: (start?: string, end?: string, sampleType?: string, limit?: number, sampling?: "latest" | "range") =>
    request<{ samples: HeartSample[]; summary: HeartSummary; start: string; end: string }>(
      `/heart-rate${query({ start, end, sample_type: sampleType, limit, sampling })}`
    ),
  sleep: (start?: string, end?: string, includeNaps = true) =>
    request<{ sessions: SleepSession[]; nightly: SleepNight[]; summary: SleepSummary; start: string; end: string }>(
      `/sleep${query({ start, end, include_naps: includeNaps })}`
    ),
  spo2: (start?: string, end?: string, limit?: number) =>
    request<{ samples: SpO2Sample[]; summary: Record<string, unknown>; start: string; end: string }>(
      `/spo2${query({ start, end, limit })}`
    ),
  stress: (start?: string, end?: string, limit?: number) =>
    request<{ samples: StressSample[]; summary: Record<string, unknown>; start: string; end: string }>(
      `/stress${query({ start, end, limit })}`
    ),
  workouts: (start?: string, end?: string) =>
    request<{ workouts: Workout[]; summary: Record<string, unknown>; start: string; end: string }>(
      `/workouts${query({ start, end })}`
    ),
  body: (start?: string, end?: string) =>
    request<{ measurements: BodyMeasurement[]; latest: BodyMeasurement | null; start: string; end: string }>(
      `/body${query({ start, end })}`
    ),
  calendar: (month?: string) =>
    request<{ month: string; days: CalendarDay[] }>(`/calendar${query({ month })}`),
  trends: (metric: string, start?: string, end?: string, granularity = "day") =>
    request<TrendPayload>(`/trends${query({ metric, start, end, granularity })}`),
  settings: () => request<SettingsPayload>("/settings"),
  desktopMcp: () => request<DesktopMcpStatus>("/desktop-mcp"),
  configureMcp: (enabled: boolean, port: number) =>
    request<DesktopMcpStatus>("/desktop-mcp", { method: "PUT", body: JSON.stringify({ enabled, port }) }),
  createMcpKey: (name: string, sync: boolean) =>
    request<{ id: string; key: string }>("/desktop-mcp/keys", {
      method: "POST", body: JSON.stringify({ name, sync }),
    }),
  revokeMcpKey: (id: string) =>
    request<DesktopMcpStatus>(`/desktop-mcp/keys/${id}`, { method: "DELETE" }),
  saveSettings: (body: { sync_interval_minutes?: number; auto_sync_enabled?: boolean }) =>
    request<SettingsPayload>("/settings", { method: "PUT", body: JSON.stringify(body) }),
  keys: () => request<{ keys: ApiKeyRecord[] }>("/keys"),
  createKey: (name: string, scopes: string[]) =>
    request<{ id: string; name: string; prefix: string; scopes: string[]; key: string }>("/keys", {
      method: "POST",
      body: JSON.stringify({ name, scopes }),
    }),
  deleteKey: (id: string) => request<unknown>(`/keys/${id}`, { method: "DELETE" }),
  sync: (body: {
    data_types?: string[];
    mode?: "incremental" | "backfill" | "full";
    start_date?: string;
    end_date?: string;
  }) => request<{ enqueued: string[]; data_types: string[]; mode: string }>("/sync", {
    method: "POST",
    body: JSON.stringify(body),
  }),
  jobs: () => request<{ jobs: SyncJob[] }>("/sync/jobs"),
  retryJob: (id: string) => request<unknown>(`/sync/jobs/${id}/retry`, { method: "POST" }),
  retryFailed: () => request<{ retried: string[] }>("/sync/retry-failed", { method: "POST" }),
  qrStart: () => request<{ token: string; login_url: string; expires_in: number; hint: string }>(
    "/auth/qr/start",
    { method: "POST" }
  ),
  qrPoll: (token: string) =>
    request<{ state: string; error?: string; user_id_masked?: string }>(
      `/auth/qr/poll${query({ token })}`
    ),
  logout: () => request<unknown>("/auth/logout", { method: "POST" }),
};

/* ---------- diagnostics ---------- */

export type DiagnosticsField = { name: string; count: number; ratio: number };

export type DiagnosticsType = {
  data_type: string;
  raw: number;
  stored: number;
  sample: number;
  parsed: number;
  aggregated: boolean;
  valid_items: number;
  parse_ratio: number | null;
  last_raw_at: string | null;
  newest_record: string | null;
  fields: DiagnosticsField[];
  recent: { json: string }[];
  diagnosis: string | null;
};

export type DiagnosticsPayload = {
  user_id: string | null;
  types: DiagnosticsType[];
  warnings: string[];
  sample_size: number;
};

export const diagnosticsApi = {
  overview: () => request<DiagnosticsPayload>("/diagnostics"),
  reparse: (data_type: string) =>
    request<{
      data_type: string;
      raw: number;
      parsed: number;
      added_or_changed: number;
      unchanged: number;
      duration_ms: number;
    }>("/diagnostics/reparse", {
      method: "POST",
      body: JSON.stringify({ data_type }),
    }),
};

/* ---------- web session ---------- */

export type SessionInfo = { authenticated: boolean; mode: string };

export const sessionApi = {
  status: () => request<SessionInfo>("/auth/session"),
  login: (password: string) =>
    request<{ authenticated: boolean }>("/auth/session", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),
  logout: () =>
    request<{ authenticated: boolean }>("/auth/session", { method: "DELETE" }),
};
