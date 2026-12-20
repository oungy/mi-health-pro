import { Link, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useApp } from "../lib/context";
import { Card, Empty, Badge, Button, Spinner } from "../components/ui";
import { BarChart, LevelBar, Rings, SleepStages, Sparkline } from "../components/Charts";
import { Freshness } from "../components/Freshness";
import { PageHeader } from "../components/AppShell";
import {
  fmtDuration,
  fmtDurationShort,
  fmtInt,
  fmtKm,
  fmtNum,
  fmtTime,
  fmtDayWithWeek,
  isoDay,
  pct,
} from "../lib/format";
import { activityMeta } from "../lib/activities";
import { IconChevron, IconHeart, IconMoon, IconRun } from "../components/Icons";

export default function OverviewPage() {
  const { status, refreshKey, triggerSync, syncing } = useApp();
  const [params] = useSearchParams();
  const today = params.get("date") || isoDay();
  const isToday = today === isoDay();
  const weekStart = shiftDay(today, -6);

  const overview = useApi(() => api.overview(today), [today, refreshKey]);
  const week = useApi(() => api.daily(weekStart, today), [weekStart, today, refreshKey]);
  const heart = useApi(() => api.heartRate(today, today, undefined, 500), [today, refreshKey]);

  const data = overview.data;
  const configured = status?.account.configured ?? false;

  const weekDays = week.data?.days ?? [];
  const weekAverage = weekDays.length
    ? Math.round(weekDays.reduce((sum, day) => sum + day.steps, 0) / weekDays.length)
    : null;

  const subtitle = (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span>{fmtDayWithWeek(today)}</span>
      <Freshness meta={overview.meta} />
    </div>
  );

  const action = configured && (
    <Button variant="secondary" onClick={() => void triggerSync()} loading={syncing}>
      立即同步
    </Button>
  );

  if (overview.loading && !data) {
    return (
      <Shell title="摘要" subtitle={subtitle} action={action}>
        <div className="flex h-64 items-center justify-center">
          <Spinner size={22} />
        </div>
      </Shell>
    );
  }

  if (overview.error && !data) {
    return (
      <Shell title="摘要" subtitle={subtitle} action={action}>
        <Card>
          <Empty title="无法读取健康数据" note={overview.error} action={<Button onClick={overview.reload}>重试</Button>} />
        </Card>
      </Shell>
    );
  }

  if (!configured) {
    return (
      <Shell title="摘要" subtitle={subtitle} action={action}>
        <Card className="rise">
          <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center">
            <div
              className="flex h-14 w-14 items-center justify-center rounded-2xl text-white"
              style={{ background: "linear-gradient(145deg, #FF375F, #FF9F0A)" }}
            >
              <IconHeart size={26} />
            </div>
            <div className="flex-1">
              <h2 className="text-[18px] font-semibold">连接你的小米账号</h2>
              <p className="muted mt-1 text-[13px] leading-relaxed">
                用小米手机「设置 → 小米账号」、米家或小米商城扫码。请在手机上确认登录，登录凭据会加密保存。
              </p>
            </div>
            <Link to="/settings?login=1">
              <Button>开始连接</Button>
            </Link>
          </div>
        </Card>
      </Shell>
    );
  }

  const activity = data?.activity;
  const hasAnyData =
    activity?.available ||
    (data?.heart.samples ?? 0) > 0 ||
    Boolean(data?.sleep) ||
    (data?.spo2.samples ?? 0) > 0 ||
    (data?.stress.samples ?? 0) > 0 ||
    (data?.workouts.length ?? 0) > 0 ||
    data?.body?.local_date === today;
  const inProgress = Boolean(status?.queue.pending || status?.queue.running);

  return (
    <Shell title="摘要" subtitle={subtitle} action={action}>
      {!hasAnyData ? (
        <Card className="mb-4">
          <Empty
            title="这一天还没有记录"
            note={inProgress
              ? "同步任务正在排队或执行，完成后这里会自动更新。"
              : "先在手机上同步手环或手表。若缺少较早的记录，可在同步页回填历史。"}
            action={
              <Link to="/sync" className="text-sm font-medium" style={{ color: "var(--accent)" }}>
                查看同步状态
              </Link>
            }
          />
        </Card>
      ) : null}

      {/* activity hero */}
      <Card className="rise rise-1 overflow-hidden p-0">
        <div className="flex flex-col items-center gap-6 p-6 sm:flex-row sm:gap-10">
          <div className="relative">
            <Rings rings={activity?.rings ?? { steps: 0, active_kcal: 0, active_minutes: 0 }} />
          </div>
          <div className="grid w-full grid-cols-3 gap-4">
            <div>
              <div className="label" style={{ color: "#FF3B30" }}>
                步数
              </div>
              <div className="display mt-1">{activity?.available ? fmtInt(activity.steps) : "—"}</div>
              <div className="faint mt-1 text-[12px]">
                {activity?.available ? `${fmtKm(activity.distance_m)} 公里 · ` : ""}目标 {fmtInt(activity?.goals.steps)}
              </div>
            </div>
            <div>
              <div className="label" style={{ color: "#34C759" }}>
                活动消耗
              </div>
              <div className="display mt-1">{activity?.available ? fmtInt(activity.active_kcal) : "—"}</div>
              <div className="faint mt-1 text-[12px]">千卡 · 目标 {fmtInt(activity?.goals.active_kcal)}</div>
            </div>
            <div>
              <div className="label" style={{ color: "#0A84FF" }}>
                活动时间
              </div>
              <div className="display mt-1">
                {activity?.active_minutes_available ? fmtInt(activity.active_minutes) : "—"}
              </div>
              <div className="faint mt-1 text-[12px]">分钟 · 目标 {fmtInt(activity?.goals.active_minutes)}</div>
            </div>
          </div>
        </div>
      </Card>

      {/* 7 day steps */}
      <Card className="rise rise-2 mt-4">
        <div className="mb-4 flex items-baseline justify-between">
          <h3 className="text-[15px] font-semibold">近 7 天步数</h3>
          <span className="faint text-[12px]">
            {weekDays.length ? `有记录的 ${weekDays.length} 天日均 ${fmtInt(weekAverage)} 步` : "暂无记录"}
          </span>
        </div>
        <BarChart
          color="#FF3B30"
          height={120}
          unit=" 步"
          points={(week.data?.days ?? []).map((day) => ({
            label: `${Number(day.date.slice(5, 7))}/${Number(day.date.slice(8, 10))}`,
            value: day.steps,
          }))}
        />
      </Card>

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <Link to="/heart" className="block">
          <Card className="rise rise-2 h-full">
            <div className="flex items-start justify-between">
              <div className="label flex items-center gap-1.5" style={{ color: "#FF3B30" }}>
                <IconHeart size={15} /> 心率
              </div>
              <IconChevron size={15} className="faint" />
            </div>
            <div className="mt-2 flex items-baseline gap-1.5">
              <span className="num text-[32px] font-semibold leading-none">
                {data?.heart.latest_bpm ?? "—"}
              </span>
              <span className="muted text-[13px]">次/分</span>
            </div>
            <div className="faint mt-1 text-[12px]">
              {data?.heart.latest_bpm ? `最近测量 ${fmtTime(data.heart.latest_at)}` : "暂无测量"}
              {data?.heart.resting_bpm ? ` · 静息 ${data.heart.resting_bpm}` : ""}
            </div>
            <div className="mt-3 opacity-90">
              <Sparkline
                color="#FF3B30"
                height={44}
                points={(heart.data?.samples ?? [])
                  .filter((sample) => sample.sample_type !== "resting")
                  .slice(-120)
                  .map((sample) => ({ label: fmtTime(sample.ts), value: sample.bpm }))}
              />
            </div>
          </Card>
        </Link>

        <Link to="/sleep" className="block">
          <Card className="rise rise-3 h-full">
            <div className="flex items-start justify-between">
              <div className="label flex items-center gap-1.5" style={{ color: "#5E5CE6" }}>
                <IconMoon size={15} /> {isToday ? "昨晚睡眠" : "夜间睡眠"}
              </div>
              <IconChevron size={15} className="faint" />
            </div>
            {data?.sleep ? (
              <>
                <div className="mt-2 flex items-baseline gap-1.5">
                  <span className="num text-[32px] font-semibold leading-none">
                    {fmtDurationShort(data.sleep.asleep_minutes)}
                  </span>
                  {data.sleep.score ? <Badge tone="info">{data.sleep.score} 分</Badge> : null}
                </div>
                <div className="faint mt-1 text-[12px]">
                  {fmtTime(data.sleep.start_at)} – {fmtTime(data.sleep.end_at)}
                  {data.sleep.session_count > 1 ? ` · 共 ${data.sleep.session_count} 段` : ""} · 效率{" "}
                  {pct(data.sleep.efficiency)}
                </div>
                <div className="mt-3">
                  <SleepStages stages={data.sleep.stages} />
                </div>
              </>
            ) : (
              <p className="muted mt-4 text-[13px]">暂无睡眠记录</p>
            )}
          </Card>
        </Link>

        <Link to="/spo2" className="block">
          <Card className="rise rise-3 h-full">
            <div className="flex items-start justify-between">
              <div className="label flex items-center gap-1.5" style={{ color: "#32ADE6" }}>
                血氧
              </div>
              <IconChevron size={15} className="faint" />
            </div>
            <div className="mt-2 flex items-baseline gap-1.5">
              <span className="num text-[32px] font-semibold leading-none">
                {data?.spo2.latest ?? "—"}
              </span>
              <span className="muted text-[13px]">%</span>
            </div>
            <div className="faint mt-1 text-[12px]">
              {data?.spo2.samples ? `${data.spo2.samples} 次测量` : "暂无测量"}
              {data?.spo2.min ? ` · 最低 ${data.spo2.min}%` : ""}
            </div>
          </Card>
        </Link>

        <Link to="/stress" className="block">
          <Card className="rise rise-4 h-full">
            <div className="flex items-start justify-between">
              <div className="label flex items-center gap-1.5" style={{ color: "#AF52DE" }}>
                压力
              </div>
              <IconChevron size={15} className="faint" />
            </div>
            <div className="mt-2 flex items-baseline gap-1.5">
              <span className="num text-[32px] font-semibold leading-none">
                {data?.stress.latest ?? "—"}
              </span>
              <span className="muted text-[13px]">分</span>
            </div>
            <div className="mt-3">
              <LevelBar level={data?.stress.level ?? null} score={data?.stress.latest ?? null} />
            </div>
          </Card>
        </Link>
      </div>

      {/* workouts */}
      <div className="mt-8">
        <div className="mb-3 flex items-end justify-between px-1">
          <h2 className="text-[17px] font-semibold tracking-tight">{isToday ? "今日运动" : "当日运动"}</h2>
          <Link to="/workouts" className="text-[13px] font-medium" style={{ color: "var(--accent)" }}>
            全部
          </Link>
        </div>
        <Card className="rise rise-4 p-0">
          {(data?.workouts ?? []).length === 0 ? (
            <Empty
              icon={<IconRun size={26} />}
              title="这一天没有运动记录"
              note="小米手环 / 手表的运动记录会在同步后出现在这里。"
            />
          ) : (
            <ul>
              {(data?.workouts ?? []).map((workout, index) => {
                const meta = activityMeta(workout.activity_type);
                const Icon = meta.icon;
                return (
                <li
                  key={workout.id}
                  className={`flex items-center gap-4 p-4 ${index ? "border-t hairline" : ""}`}
                >
                  <div
                    className="flex h-10 w-10 items-center justify-center rounded-full"
                    style={{
                      background: `color-mix(in srgb, ${meta.color} 16%, transparent)`,
                      color: meta.color,
                    }}
                  >
                    <Icon size={18} />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="text-[14px] font-semibold">{meta.label}</div>
                    <div className="faint text-[12px]">
                      {fmtTime(workout.start_at)} · {fmtDuration(workout.duration_minutes)}
                      {workout.distance_m ? ` · ${fmtKm(workout.distance_m)} 公里` : ""}
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="num text-[14px] font-semibold">
                      {fmtInt(workout.calories_kcal ?? 0)}
                    </div>
                    <div className="faint text-[11px]">千卡</div>
                  </div>
                </li>
                );
              })}
            </ul>
          )}
        </Card>
      </div>

      {/* body */}
      {data?.body ? (
        <div className="mt-8">
          <div className="mb-3 flex items-end justify-between px-1">
            <h2 className="text-[17px] font-semibold tracking-tight">身体</h2>
            <Link to="/body" className="text-[13px] font-medium" style={{ color: "var(--accent)" }}>
              全部
            </Link>
          </div>
          <Card className="rise rise-4">
            <div className="grid grid-cols-3 gap-4">
              <div>
                <div className="label">体重</div>
                <div className="num mt-1 text-[24px] font-semibold">{fmtNum(data.body.weight_kg, 1)}</div>
                <div className="faint text-[11px]">kg</div>
              </div>
              <div>
                <div className="label">BMI</div>
                <div className="num mt-1 text-[24px] font-semibold">{fmtNum(data.body.bmi, 1)}</div>
                <div className="faint text-[11px]">指数</div>
              </div>
              <div>
                <div className="label">体脂率</div>
                <div className="num mt-1 text-[24px] font-semibold">{fmtNum(data.body.body_fat_pct, 1)}</div>
                <div className="faint text-[11px]">%</div>
              </div>
            </div>
            <div className="faint mt-4 text-[11px]">最近测量 {data.body.local_date} {fmtTime(data.body.ts)}</div>
          </Card>
        </div>
      ) : null}
    </Shell>
  );
}

function shiftDay(day: string, delta: number): string {
  const date = new Date(`${day}T12:00:00`);
  date.setDate(date.getDate() + delta);
  return date.toLocaleDateString("en-CA");
}

function Shell({
  title,
  subtitle,
  action,
  children,
}: {
  title: string;
  subtitle: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <>
      <PageHeader title={title} subtitle={subtitle} action={action} />
      <div className="mt-5">{children}</div>
    </>
  );
}
