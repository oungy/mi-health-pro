import { useState } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useApp } from "../lib/context";
import { Card, Empty, Segmented, Spinner } from "../components/ui";
import { BarChart, SleepStages } from "../components/Charts";
import { Freshness } from "../components/Freshness";
import { PageHeader } from "../components/AppShell";
import {
  fmtDay,
  fmtDuration,
  fmtDurationShort,
  fmtNum,
  fmtTime,
  isoDay,
  pct,
  SLEEP_STAGE_LABELS,
} from "../lib/format";

type Range = "7d" | "30d";

export default function SleepPage() {
  const { refreshKey } = useApp();
  const [range, setRange] = useState<Range>("7d");
  const days = range === "7d" ? 6 : 29;
  const start = isoDay(-days);
  const end = isoDay();

  const sleep = useApi(() => api.sleep(start, end, false), [start, end, refreshKey]);
  const sessions = sleep.data?.sessions ?? [];
  const nights = sleep.data?.nightly ?? sessions.map((session) => ({ ...session, session_count: 1 }));
  const last = nights[nights.length - 1];
  const summary = sleep.data?.summary;

  const bars = nights.map((night) => ({
    label: fmtDay(`${night.local_date}T00:00:00`),
    value: night.time_asleep_minutes,
  }));

  const bedtimes = nights
    .map((night) => new Date(night.start_at))
    .filter((date) => !Number.isNaN(date.getTime()));
  const avgBedtime = bedtimes.length
    ? (() => {
        const minutes = bedtimes.map((date) => (date.getHours() < 12 ? date.getHours() + 24 : date.getHours()) * 60 + date.getMinutes());
        const mean = minutes.reduce((a, b) => a + b, 0) / minutes.length;
        const normalized = Math.round(mean) % 1440;
        return `${String(Math.floor(normalized / 60)).padStart(2, "0")}:${String(normalized % 60).padStart(2, "0")}`;
      })()
    : "—";

  return (
    <>
      <PageHeader
        title="睡眠"
        subtitle={<Freshness meta={sleep.meta} />}
        action={
          <Segmented
            options={[
              { value: "7d", label: "7 天" },
              { value: "30d", label: "30 天" },
            ]}
            value={range}
            onChange={setRange}
          />
        }
      />

      <div className="mt-5 grid gap-4 lg:grid-cols-[1.2fr_1fr]">
        <Card className="rise rise-1">
          <div className="flex items-start justify-between">
            <div>
              <div className="label" style={{ color: "#5E5CE6" }}>
                最近一晚{last?.session_count > 1 ? ` · 共 ${last.session_count} 段` : ""}
              </div>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="num text-[40px] font-semibold leading-none tracking-tight">
                  {last ? fmtDurationShort(last.time_asleep_minutes) : "—"}
                </span>
                {last?.sleep_score ? (
                  <span className="muted text-[13px]">评分 {last.sleep_score}</span>
                ) : null}
              </div>
            </div>
            {last ? (
              <div className="text-right">
                <div className="faint text-[11px]">入睡 / 起床</div>
                <div className="num mt-1 text-[13px] font-medium">
                  {fmtTime(last.start_at)} – {fmtTime(last.end_at)}
                </div>
              </div>
            ) : null}
          </div>

          {last ? (
            <>
              <div className="mt-6">
                <SleepStages stages={last.stages} height={16} showLegend />
              </div>
              <div className="mt-6 grid grid-cols-3 gap-3">
                <div className="card-soft p-3">
                  <div className="faint text-[11px]">在床时间</div>
                  <div className="num mt-1 text-[18px] font-semibold">{fmtDurationShort(last.duration_minutes)}</div>
                </div>
                <div className="card-soft p-3">
                  <div className="faint text-[11px]">清醒</div>
                  <div className="num mt-1 text-[18px] font-semibold">{fmtDurationShort(last.time_awake_minutes)}</div>
                </div>
                <div className="card-soft p-3">
                  <div className="faint text-[11px]">睡眠效率</div>
                  <div className="num mt-1 text-[18px] font-semibold">
                    {last.duration_minutes ? pct(last.time_asleep_minutes / last.duration_minutes) : "—"}
                  </div>
                </div>
              </div>
            </>
          ) : (
            <Empty title="暂无睡眠记录" note="睡眠数据通常在起床后一段时间才会上报。" />
          )}
        </Card>

        <Card className="rise rise-2">
          <h3 className="text-[15px] font-semibold">睡眠规律</h3>
          <p className="faint mt-1 text-[12px]">按起床日期统计，共 {summary?.nights ?? 0} 晚</p>
          <div className="mt-5 space-y-4">
            <Row label="平均睡眠" value={summary?.avg_asleep_minutes ? fmtDuration(summary.avg_asleep_minutes) : "—"} />
            <Row label="平均评分" value={summary?.avg_score ? `${summary.avg_score}` : "—"} />
            <Row label="平均效率" value={summary?.avg_efficiency ? pct(summary.avg_efficiency, 0) : "—"} />
            <Row label="平均入睡" value={avgBedtime} />
            <Row
              label="入睡时间波动"
              value={summary?.bedtime_stddev_minutes !== null && summary?.bedtime_stddev_minutes !== undefined ? `± ${fmtNum(summary.bedtime_stddev_minutes, 0)} 分钟` : "—"}
            />
          </div>
          {summary?.stage_totals && Object.keys(summary.stage_totals).length ? (
            <div className="mt-6 border-t pt-4 hairline">
              <div className="faint mb-2 text-[11px]">阶段累计</div>
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[12px]">
                {Object.entries(summary.stage_totals).map(([stage, minutes]) => (
                  <span key={stage} className="muted">
                    {SLEEP_STAGE_LABELS[stage] ?? stage} <span className="num font-medium text-[var(--text)]">{fmtDurationShort(minutes)}</span>
                  </span>
                ))}
              </div>
            </div>
          ) : null}
        </Card>
      </div>

      <Card className="rise rise-3 mt-4">
        <div className="mb-4 flex items-baseline justify-between">
          <h3 className="text-[15px] font-semibold">每晚睡眠时长</h3>
          <span className="faint text-[12px]">实际入睡时间</span>
        </div>
        {sleep.loading && !sleep.data ? (
          <div className="flex h-40 items-center justify-center">
            <Spinner />
          </div>
        ) : bars.length ? (
          <BarChart points={bars} color="#5E5CE6" height={170} unit=" 分" digits={0} />
        ) : (
          <Empty title="这段区间没有睡眠数据" />
        )}
      </Card>

      <div className="mt-8">
        <h2 className="mb-3 px-1 text-[17px] font-semibold tracking-tight">睡眠记录</h2>
        <Card className="rise rise-4 p-0">
          {sessions.length === 0 ? (
            <Empty title="没有记录" />
          ) : (
            <ul>
              {[...sessions].reverse().map((session, index) => (
                <li key={session.id} className={`p-4 ${index ? "border-t hairline" : ""}`}>
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <div className="text-[14px] font-semibold">{fmtDay(`${session.local_date}T00:00:00`)}</div>
                      <div className="faint text-[12px]">
                        {fmtTime(session.start_at)} – {fmtTime(session.end_at)} · 清醒 {session.time_awake_minutes} 分
                      </div>
                    </div>
                    <div className="text-right">
                      <div className="num text-[15px] font-semibold">{fmtDurationShort(session.time_asleep_minutes)}</div>
                      <div className="faint text-[11px]">{session.sleep_score ? `${session.sleep_score} 分` : "无评分"}</div>
                    </div>
                  </div>
                  <div className="mt-3">
                    <SleepStages stages={session.stages} height={8} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-4">
      <span className="muted text-[13px]">{label}</span>
      <span className="num text-[14px] font-semibold">{value}</span>
    </div>
  );
}
