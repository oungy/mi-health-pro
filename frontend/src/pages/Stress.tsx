import { useState } from "react";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useApp } from "../lib/context";
import { Card, Empty, Segmented, Spinner, Stat } from "../components/ui";
import { LevelBar, LineChart } from "../components/Charts";
import { Freshness } from "../components/Freshness";
import { PageHeader } from "../components/AppShell";
import { fmtDay, fmtInt, fmtNum, fmtTime, isoDay } from "../lib/format";

type Range = "7d" | "30d";

type Summary = {
  count?: number;
  avg?: number | null;
  min?: number | null;
  max?: number | null;
  levels?: Record<string, number>;
  daily_avg?: Record<string, number>;
};

const LEVEL_LABELS: Record<string, string> = { low: "放松", medium: "中度", high: "高压" };
const LEVEL_COLORS: Record<string, string> = { low: "#34C759", medium: "#FF9500", high: "#FF3B30" };

export default function StressPage() {
  const { refreshKey } = useApp();
  const [range, setRange] = useState<Range>("7d");
  const days = range === "7d" ? 6 : 29;
  const start = isoDay(-days);
  const end = isoDay();

  const stress = useApi(() => api.stress(start, end, 1), [start, end, refreshKey]);
  const summary = (stress.data?.summary ?? {}) as Summary;
  const samples = stress.data?.samples ?? [];
  const latest = samples[samples.length - 1];
  const total = Object.values(summary.levels ?? {}).reduce((a, b) => a + b, 0);

  const points = Object.entries(summary.daily_avg ?? {}).map(([day, value]) => ({
    label: fmtDay(day),
    value,
  }));

  return (
    <>
      <PageHeader
        title="压力"
        subtitle={<Freshness meta={stress.meta} />}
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
          <div className="label" style={{ color: "#AF52DE" }}>
            当前压力
          </div>
          <div className="mt-2 flex items-end gap-2">
            <span className="num text-[52px] font-semibold leading-none tracking-[-0.04em]">
              {latest?.stress_score ?? "—"}
            </span>
            <span className="muted mb-1 text-[14px]">分</span>
          </div>
          <div className="faint mt-2 text-[12px]">
            {latest ? `测量于 ${fmtTime(latest.ts)}` : "暂无测量"}
          </div>

          <div className="mt-6">
            <LevelBar level={latest?.level ?? null} score={latest?.stress_score ?? null} />
          </div>

          <div className="mt-7 grid grid-cols-3 gap-4">
            <Stat label="区间均值" value={summary.avg ?? "—"} />
            <Stat label="最低" value={summary.min ?? "—"} />
            <Stat label="最高" value={summary.max ?? "—"} />
          </div>
        </Card>

        <Card className="rise rise-2">
          <div className="mb-4 flex items-baseline justify-between">
            <h3 className="text-[15px] font-semibold">每日平均压力</h3>
            <span className="faint text-[12px]">{fmtInt(summary.count ?? 0)} 次测量</span>
          </div>
          {stress.loading && !stress.data ? (
            <div className="flex h-48 items-center justify-center">
              <Spinner />
            </div>
          ) : points.length ? (
            <LineChart points={points} color="#AF52DE" height={200} digits={0} />
          ) : (
            <Empty title="暂无压力数据" note="压力需要设备持续佩戴并开启全天压力监测。" />
          )}
        </Card>
      </div>

      <Card className="rise rise-3 mt-4">
        <h3 className="mb-4 text-[15px] font-semibold">压力分布</h3>
        {total === 0 ? (
          <Empty title="没有分布数据" />
        ) : (
          <div className="space-y-4">
            {(["low", "medium", "high"] as const).map((level) => {
              const count = summary.levels?.[level] ?? 0;
              const ratio = total ? count / total : 0;
              return (
                <div key={level}>
                  <div className="mb-1.5 flex items-center justify-between text-[13px]">
                    <span className="font-medium">{LEVEL_LABELS[level]}</span>
                    <span className="faint num">
                      {fmtInt(count)} 次 · {fmtNum(ratio * 100, 0)}%
                    </span>
                  </div>
                  <div className="h-2 overflow-hidden rounded-pill" style={{ background: "var(--ring-track)" }}>
                    <div
                      className="h-full rounded-pill"
                      style={{ width: `${ratio * 100}%`, background: LEVEL_COLORS[level] }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </Card>
    </>
  );
}
