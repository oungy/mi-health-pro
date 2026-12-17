import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useApp } from "../lib/context";
import { Card, Empty, Spinner } from "../components/ui";
import { Freshness } from "../components/Freshness";
import { PageHeader } from "../components/AppShell";
import { fmtDayWithWeek, fmtDurationShort, fmtInt, isoDay, isoMonth } from "../lib/format";
import { IconChevron, IconRun } from "../components/Icons";

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];

function monthTitle(month: string): string {
  const [year, m] = month.split("-");
  return `${year} 年 ${Number(m)} 月`;
}

function shiftMonth(month: string, delta: number): string {
  const [year, m] = month.split("-").map(Number);
  const date = new Date(year, m - 1 + delta, 1);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

export default function CalendarPage() {
  const { refreshKey } = useApp();
  const [month, setMonth] = useState(isoMonth());
  const [selected, setSelected] = useState<string | null>(null);

  const calendar = useApi(() => api.calendar(month), [month, refreshKey]);
  const days = calendar.data?.days ?? [];
  const maxSteps = Math.max(1, ...days.map((day) => day.steps ?? 0));
  const first = days[0]?.date ? new Date(`${days[0].date}T12:00:00`) : null;
  const offset = first ? (first.getDay() + 6) % 7 : 0;
  const today = isoDay();
  const active = days.find((day) => day.date === selected)
    ?? days.find((day) => day.date === today) ?? days[days.length - 1];

  return (
    <>
      <PageHeader
        title="日历"
        subtitle={<Freshness meta={calendar.meta} />}
        action={
          <div className="flex items-center gap-1">
            <button
              className="muted rounded-full p-2 hover:bg-black/5 dark:hover:bg-white/10"
              onClick={() => setMonth(shiftMonth(month, -1))}
              aria-label="上个月"
            >
              <IconChevron size={16} className="rotate-180" />
            </button>
            <span className="min-w-[110px] text-center text-[14px] font-semibold">{monthTitle(month)}</span>
            <button
              className="muted rounded-full p-2 hover:bg-black/5 dark:hover:bg-white/10"
              onClick={() => setMonth(shiftMonth(month, 1))}
              aria-label="下个月"
            >
              <IconChevron size={16} />
            </button>
          </div>
        }
      />

      <Card className="rise rise-1 mt-5">
        <div className="mb-2 grid grid-cols-7 gap-1">
          {WEEKDAYS.map((day) => (
            <div key={day} className="py-1 text-center text-[11px] font-medium faint">
              {day}
            </div>
          ))}
        </div>
        {calendar.loading && !calendar.data ? (
          <div className="flex h-64 items-center justify-center">
            <Spinner />
          </div>
        ) : (
          <div className="grid grid-cols-7 gap-1">
            {Array.from({ length: offset }).map((_, index) => (
              <div key={`pad-${index}`} />
            ))}
            {days.map((day) => {
              const number = Number(day.date.slice(8, 10));
              const intensity = day.steps ? Math.min(1, day.steps / maxSteps) : 0;
              const isSelected = active?.date === day.date;
              const hasData = day.steps !== null || day.sleep_minutes !== null || day.workouts > 0
                || day.resting_hr !== null || day.spo2 !== null || day.stress !== null;
              return (
                <button
                  key={day.date}
                  onClick={() => setSelected(day.date)}
                  className="tap relative flex aspect-square flex-col items-center justify-center rounded-xl border text-[13px]"
                  style={{
                    borderColor: isSelected ? "var(--accent)" : "transparent",
                    background: hasData
                      ? `color-mix(in srgb, #FF3B30 ${Math.round(6 + intensity * 22)}%, transparent)`
                      : "var(--card-2)",
                  }}
                >
                  <span className={`num font-medium ${hasData ? "" : "faint"}`}>{number}</span>
                  {day.steps !== null ? (
                    <span className="num mt-0.5 text-[9px] leading-none faint">
                      {day.steps >= 10000 ? `${Math.round(day.steps / 1000)}k` : day.steps}
                    </span>
                  ) : (
                    <span className="mt-0.5 text-[9px] leading-none faint">—</span>
                  )}
                  {day.workouts > 0 ? (
                    <span
                      className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full"
                      style={{ background: "#34C759" }}
                    />
                  ) : null}
                </button>
              );
            })}
          </div>
        )}
      </Card>

      {active ? (
        <Card className="rise rise-2 mt-4">
          <div className="mb-4 flex items-center justify-between">
            <h3 className="text-[16px] font-semibold">{fmtDayWithWeek(`${active.date}T12:00:00`)}</h3>
            <Link to={`/?date=${active.date}`} className="text-[13px] font-medium" style={{ color: "var(--accent)" }}>
              查看详情
            </Link>
          </div>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
            <Metric label="步数" value={active.steps === null ? "—" : fmtInt(active.steps)} unit="步" />
            <Metric
              label="睡眠"
              value={active.sleep_minutes === null ? "—" : fmtDurationShort(active.sleep_minutes)}
            />
            <Metric label="静息心率" value={active.resting_hr ?? "—"} unit="bpm" />
            <Metric label="血氧" value={active.spo2 ?? "—"} unit="%" />
            <Metric label="压力" value={active.stress ?? "—"} unit="分" />
            <Metric label="运动" value={active.workouts} unit="次" icon={<IconRun size={13} />} />
          </div>
        </Card>
      ) : (
        <Card className="mt-4">
          <Empty title="这个月还没有数据" note="同步完成后，日历会按天显示步数热度。" />
        </Card>
      )}
    </>
  );
}

function Metric({
  label,
  value,
  unit,
  icon,
}: {
  label: string;
  value: string | number;
  unit?: string;
  icon?: React.ReactNode;
}) {
  return (
    <div className="card-soft p-3">
      <div className="faint flex items-center gap-1 text-[11px]">
        {icon}
        {label}
      </div>
      <div className="num mt-1 text-[18px] font-semibold">
        {value}
        {unit ? <span className="faint ml-1 text-[11px] font-normal">{unit}</span> : null}
      </div>
    </div>
  );
}
