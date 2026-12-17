import { useState } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useApp } from "../lib/context";
import { Card, Empty, Segmented, Spinner, Stat } from "../components/ui";
import { LineChart } from "../components/Charts";
import { Freshness } from "../components/Freshness";
import { PageHeader } from "../components/AppShell";
import { fmtDay, fmtInt, fmtNum, fmtTime, isoDay } from "../lib/format";

type Range = "7d" | "30d";

type Summary = {
  count?: number;
  min?: number | null;
  max?: number | null;
  avg?: number | null;
  low_count?: number;
  daily_avg?: Record<string, number>;
};

export default function SpO2Page() {
  const { refreshKey } = useApp();
  const [range, setRange] = useState<Range>("7d");
  const days = range === "7d" ? 6 : 29;
  const start = isoDay(-days);
  const end = isoDay();

  const spo2 = useApi(() => api.spo2(start, end, 20), [start, end, refreshKey]);
  const summary = (spo2.data?.summary ?? {}) as Summary;
  const samples = spo2.data?.samples ?? [];
  const latest = samples[samples.length - 1];

  const points = Object.entries(summary.daily_avg ?? {}).map(([day, value]) => ({
    label: fmtDay(day),
    value,
  }));

  return (
    <>
      <PageHeader
        title="血氧"
        subtitle={<Freshness meta={spo2.meta} />}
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

      <div className="mt-5 grid gap-4 lg:grid-cols-[1fr_1.2fr]">
        <Card className="rise rise-1">
          <div className="label" style={{ color: "#32ADE6" }}>
            最新血氧
          </div>
          <div className="mt-2 flex items-end gap-2">
            <span className="num text-[52px] font-semibold leading-none tracking-[-0.04em]">
              {latest?.spo2_pct ?? "—"}
            </span>
            <span className="muted mb-1 text-[14px]">%</span>
          </div>
          <div className="faint mt-2 text-[12px]">
            {latest ? `测量于 ${fmtTime(latest.ts)}` : "暂无测量"}
          </div>

          <div className="mt-7 grid grid-cols-3 gap-4">
            <Stat label="区间均值" value={summary.avg ?? "—"} unit="%" />
            <Stat label="最低" value={summary.min ?? "—"} unit="%" />
            <Stat label="低于 95%" value={fmtInt(summary.low_count ?? 0)} unit="次" />
          </div>

          <p className="faint mt-6 text-[11px] leading-relaxed">
            血氧为设备光学传感器估算值，仅供日常参考，不作为医疗诊断依据。
          </p>
        </Card>

        <Card className="rise rise-2">
          <div className="mb-4 flex items-baseline justify-between">
            <h3 className="text-[15px] font-semibold">每日平均血氧</h3>
            <span className="faint text-[12px]">{fmtInt(summary.count ?? 0)} 次测量</span>
          </div>
          {spo2.loading && !spo2.data ? (
            <div className="flex h-48 items-center justify-center">
              <Spinner />
            </div>
          ) : points.length ? (
            <LineChart points={points} color="#32ADE6" height={200} unit="%" digits={1} />
          ) : (
            <Empty title="暂无血氧数据" note="部分手环仅在睡眠期间或主动测量时记录血氧。" />
          )}
        </Card>
      </div>

      <Card className="rise rise-3 mt-4">
        <h3 className="mb-3 text-[15px] font-semibold">最近测量</h3>
        {samples.length === 0 ? (
          <Empty title="没有记录" />
        ) : (
          <ul className="divide-y hairline">
            {samples.slice(-20)
              .reverse()
              .map((sample) => (
                <li key={sample.ts} className="flex items-center justify-between py-2.5">
                  <span className="muted text-[13px]">
                    {fmtDay(sample.local_date)} {fmtTime(sample.ts)}
                  </span>
                  <span className="flex items-center gap-2">
                    <span
                      className="h-1.5 w-1.5 rounded-full"
                      style={{ background: sample.spo2_pct < 95 ? "#FF9500" : "#34C759" }}
                    />
                    <span className="num text-[14px] font-semibold">{sample.spo2_pct}%</span>
                  </span>
                </li>
              ))}
          </ul>
        )}
        {summary.max !== undefined && summary.max !== null ? (
          <div className="faint mt-3 text-[11px]">
            区间最高 {fmtNum(summary.max, 1)}%，最低 {fmtNum(summary.min, 1)}%
          </div>
        ) : null}
      </Card>
    </>
  );
}
