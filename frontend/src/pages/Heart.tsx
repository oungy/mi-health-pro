import { useState } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useApp } from "../lib/context";
import { Card, Empty, Segmented, Spinner, Stat } from "../components/ui";
import { LineChart } from "../components/Charts";
import { Freshness } from "../components/Freshness";
import { PageHeader } from "../components/AppShell";
import { fmtDay, fmtInt, fmtNum, fmtTime, isoDay } from "../lib/format";

type Range = "today" | "7d" | "30d";
const RANGES = [
  { value: "today" as const, label: "今天" },
  { value: "7d" as const, label: "7 天" },
  { value: "30d" as const, label: "30 天" },
];

export default function HeartPage() {
  const { refreshKey } = useApp();
  const [range, setRange] = useState<Range>("today");
  const days = range === "today" ? 0 : range === "7d" ? 6 : 29;
  const start = isoDay(-days);
  const end = isoDay();

  const samples = useApi(
    () => api.heartRate(start, end, undefined, range === "today" ? 3000 : 4000, "range"),
    [start, end, refreshKey]
  );
  const resting = useApi(() => api.trends("resting_hr", start, end, "day"), [start, end, refreshKey]);

  const summary = samples.data?.summary;
  const points = (samples.data?.samples ?? []).map((sample) => ({
    label: range === "today" ? fmtTime(sample.ts) : fmtDay(sample.ts),
    value: sample.bpm,
  }));

  const restingPoints = (resting.data?.points ?? []).map((point) => ({
    label: fmtDay(point.bucket),
    value: point.value,
  }));

  return (
    <>
      <PageHeader
        title="心率"
        subtitle={<Freshness meta={samples.meta} />}
        action={<Segmented options={RANGES} value={range} onChange={setRange} />}
      />

      <div className="mt-5 grid gap-4 lg:grid-cols-[1.15fr_1fr]">
        <Card className="rise rise-1">
          <div className="label" style={{ color: "#FF3B30" }}>
            最新测量
          </div>
          <div className="mt-2 flex items-end gap-2">
            <span className="num text-[52px] font-semibold leading-none tracking-[-0.04em]">
              {summary?.count ? points[points.length - 1]?.value ?? "—" : "—"}
            </span>
            <span className="muted mb-1 text-[14px]">次/分</span>
          </div>
          <div className="faint mt-2 text-[12px]">
            {samples.data?.samples.length
              ? `最近一条 ${fmtTime(samples.data.samples[samples.data.samples.length - 1].ts)}`
              : "所选区间没有心率样本"}
          </div>

          <div className="mt-6 grid grid-cols-3 gap-4">
            <Stat label="静息" value={summary?.resting ?? "—"} unit="bpm" />
            <Stat label="区间最低" value={summary?.min ?? "—"} unit="bpm" />
            <Stat label="区间最高" value={summary?.max ?? "—"} unit="bpm" />
          </div>
        </Card>

        <Card className="rise rise-2">
          <div className="mb-4 flex items-baseline justify-between">
            <h3 className="text-[15px] font-semibold">静息心率</h3>
            <span className="faint text-[12px]">日均最低值</span>
          </div>
          {restingPoints.length ? (
            <LineChart points={restingPoints} color="#FF375F" height={150} unit=" bpm" />
          ) : (
            <Empty title="暂无静息心率" note="小米设备需要佩戴一段时间后才会上报静息心率。" />
          )}
        </Card>
      </div>

      <Card className="rise rise-3 mt-4">
        <div className="mb-4 flex items-baseline justify-between">
          <h3 className="text-[15px] font-semibold">
            {range === "today" ? "今日心率曲线" : `${range === "7d" ? "7" : "30"} 天心率记录`}
          </h3>
          <span className="faint text-[12px]">
            {summary?.count ? `${fmtInt(summary.count)} 个样本 · 均值 ${fmtNum(summary.avg, 0)}` : "无样本"}
            {summary?.truncated ? ` · 曲线抽样 ${fmtInt(points.length)} 点` : null}
          </span>
        </div>
        {samples.loading && !samples.data ? (
          <div className="flex h-40 items-center justify-center">
            <Spinner />
          </div>
        ) : points.length ? (
          <LineChart points={points} color="#FF3B30" height={230} unit=" bpm" />
        ) : (
          <Empty title="这段区间没有心率数据" note="确认手环已佩戴且后台同步已开启。" />
        )}
      </Card>

      <Card className="rise rise-4 mt-4">
        <h3 className="mb-3 text-[15px] font-semibold">样本构成</h3>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {Object.entries(summary?.by_type ?? {}).map(([type, value]) => (
            <div key={type} className="card-soft p-3">
              <div className="faint text-[11px] uppercase tracking-wide">{type}</div>
              <div className="num mt-1 text-[18px] font-semibold">{fmtNum(value.avg, 0)}</div>
              <div className="faint text-[11px]">{fmtInt(value.count)} 条</div>
            </div>
          ))}
          {!summary?.count ? <p className="muted text-[13px]">暂无数据</p> : null}
        </div>
      </Card>
    </>
  );
}
