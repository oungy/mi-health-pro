const numberFormat = new Intl.NumberFormat("zh-CN");

export function fmtInt(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return numberFormat.format(Math.round(value));
}

export function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toFixed(digits).replace(/\.0+$/, "");
}

export function fmtKm(meters: number | null | undefined): string {
  if (!meters) return "0.00";
  return (meters / 1000).toFixed(2);
}

export function fmtDuration(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined) return "—";
  const total = Math.max(0, Math.round(minutes));
  const hours = Math.floor(total / 60);
  const mins = total % 60;
  if (hours === 0) return `${mins} 分钟`;
  return `${hours} 小时 ${mins} 分`;
}

export function fmtDurationShort(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined) return "—";
  const total = Math.max(0, Math.round(minutes));
  const hours = Math.floor(total / 60);
  const mins = total % 60;
  if (hours === 0) return `${mins}分`;
  return `${hours}小时${mins > 0 ? `${mins}分` : ""}`;
}

export function parseDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function fmtTime(value: string | null | undefined): string {
  const date = parseDate(value);
  if (!date) return "—";
  return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function fmtDay(value: string | Date | null | undefined): string {
  const date = typeof value === "string" ? parseDate(value) : value;
  if (!date) return "—";
  return date.toLocaleDateString("zh-CN", { month: "long", day: "numeric" });
}

export function fmtDayWithWeek(value: string | null | undefined): string {
  const date = parseDate(value);
  if (!date) return "—";
  const weekday = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][date.getDay()];
  return `${date.toLocaleDateString("zh-CN", { month: "long", day: "numeric" })} ${weekday}`;
}

export function relativeTime(value: string | null | undefined): string {
  const date = parseDate(value);
  if (!date) return "从未同步";
  const diff = Date.now() - date.getTime();
  if (diff < 0) return "刚刚";
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  const months = Math.floor(days / 30);
  if (months < 12) return `${months} 个月前`;
  return `${Math.floor(months / 12)} 年前`;
}

export function isoDay(offsetDays = 0): string {
  const date = new Date();
  date.setDate(date.getDate() + offsetDays);
  return date.toLocaleDateString("en-CA");
}

export function isoMonth(offsetMonths = 0): string {
  const date = new Date();
  date.setMonth(date.getMonth() + offsetMonths, 1);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

export function pct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export const SLEEP_STAGE_LABELS: Record<string, string> = {
  deep: "深睡",
  light: "浅睡",
  rem: "快速眼动",
  awake: "清醒",
  unknown: "未识别",
};

export const SLEEP_STAGE_COLORS: Record<string, string> = {
  deep: "#5E5CE6",
  light: "#5AC8FA",
  rem: "#32ADE6",
  awake: "#FF9F0A",
  unknown: "#8E8E93",
};
