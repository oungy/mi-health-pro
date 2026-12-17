import { useState } from "react";
import { Link } from "react-router-dom";
import { useApp } from "../lib/context";
import { Card, Empty, Badge, Button, Modal, Spinner } from "../components/ui";
import { PageHeader } from "../components/AppShell";
import { Freshness } from "../components/Freshness";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { fmtInt, relativeTime } from "../lib/format";

const TYPE_LABELS: Record<string, string> = {
  daily_activity: "日常活动",
  heart_rate: "心率",
  sleep: "睡眠",
  workouts: "运动",
  body_measurements: "身体测量",
  spo2: "血氧",
  stress: "压力",
  abnormal_heart_beat: "异常心跳",
};

const MODE_LABELS: Record<string, string> = {
  incremental: "更新记录",
  backfill: "回填历史",
  full: "完整同步",
};

export default function SyncCenterPage() {
  const { status, statusError, refreshKey, triggerSync, syncing, reloadStatus } = useApp();
  const [confirmBackfill, setConfirmBackfill] = useState(false);
  const [retryMessage, setRetryMessage] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const jobs = useApi(() => api.jobs(), [
    refreshKey, status?.queue.pending, status?.queue.running, status?.queue.failed,
  ]);

  const queue = status?.queue;
  const types = status?.types ?? [];
  const signedIn = status?.account.configured;

  const retry = async (id?: string) => {
    setRetrying(true);
    setRetryMessage(null);
    try {
      if (id) {
        await api.retryJob(id);
        setRetryMessage("任务已重新排队。");
      } else {
        const response = await api.retryFailed();
        setRetryMessage(`已重新排队 ${response.data.retried.length} 个任务。只检查最近 200 个任务。`);
      }
      await reloadStatus();
      jobs.reload();
    } catch (error) {
      setRetryMessage(error instanceof Error ? error.message : "重试失败，请稍后再试。");
    } finally {
      setRetrying(false);
    }
  };

  return (
    <>
      <PageHeader
        title="同步"
        subtitle={<Freshness meta={status ? { source: "local_db", data_as_of: null, last_synced_at: status.last_synced_at, stale: status.stale } : null} />}
        action={signedIn && (
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => void triggerSync()} loading={syncing}>
              立即同步
            </Button>
            <Button
              variant="secondary"
              onClick={() => setConfirmBackfill(true)}
              loading={syncing}
            >
              回填历史
            </Button>
          </div>
        )}
      />

      <Modal open={confirmBackfill} onClose={() => setConfirmBackfill(false)}
        title={`回填最近 ${status?.backfill_days} 天的记录？`}
        footer={
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setConfirmBackfill(false)}>取消</Button>
            <Button onClick={() => {
              setConfirmBackfill(false);
              void triggerSync({ mode: "backfill" });
            }}>开始回填</Button>
          </div>
        }>
        <p className="muted text-[14px] leading-relaxed">
          应用会重新向小米云端查询这段时间的所有指标，已保存的记录会按最新结果更新。回填比日常同步耗时更长，请保持应用运行。
        </p>
      </Modal>

      {!signedIn ? (
        <Card className="mt-4">
          <Empty title="尚未登录小米账号" note="登录后才能开始同步。"
            action={<Link to="/settings?login=1"><Button>去登录</Button></Link>} />
        </Card>
      ) : null}

      {statusError ? (
        <Card className="mt-5">
          <Empty title="无法读取同步状态" note={statusError} action={<Button onClick={() => void reloadStatus()}>重试</Button>} />
        </Card>
      ) : null}

      <div className="mt-5 grid gap-4 sm:grid-cols-3">
        <Card className="rise rise-1">
          <div className="label">自动同步</div>
          <div className="num mt-1 text-[26px] font-semibold">
            {status?.auto_sync_enabled ? `每 ${status.interval_minutes} 分钟` : "已关闭"}
          </div>
          <div className="faint mt-1 text-[11px]">
            {!signedIn ? "登录后可同步健康记录。" : status?.auto_sync_enabled
              ? "适用于活动和心率，其他指标按各自周期更新。" : "仍可点击「立即同步」手动更新。"}
          </div>
        </Card>
        <Card className="rise rise-2">
          <div className="label">最近一次成功</div>
          <div className="mt-1 text-[20px] font-semibold">{relativeTime(status?.last_synced_at)}</div>
          <div className="faint mt-1 text-[11px]">
            {status?.last_synced_at ? new Date(status.last_synced_at).toLocaleString("zh-CN") : "尚未同步"}
          </div>
        </Card>
        <Card className="rise rise-3">
          <div className="label">任务队列</div>
          <div className="mt-1 flex items-baseline gap-4">
            <span className="num text-[20px] font-semibold">
              {queue?.running ?? 0}
              <span className="faint ml-1 text-[11px] font-normal">运行</span>
            </span>
            <span className="num text-[20px] font-semibold">
              {queue?.pending ?? 0}
              <span className="faint ml-1 text-[11px] font-normal">等待</span>
            </span>
            <span className="num text-[20px] font-semibold" style={{ color: (queue?.failed ?? 0) > 0 ? "#FF3B30" : undefined }}>
              {queue?.failed ?? 0}
              <span className="faint ml-1 text-[11px] font-normal">失败</span>
            </span>
          </div>
        </Card>
      </div>

      <div className="mt-4">
        <Card className="rise rise-3 p-0">
          <div className="flex items-center justify-between p-5 pb-3">
            <h3 className="text-[15px] font-semibold">各数据类型</h3>
            <button
              className="text-[13px] font-medium"
              style={{ color: "var(--accent)" }}
              onClick={() => void reloadStatus()}
            >
              刷新
            </button>
          </div>
          {types.length === 0 ? (
            <Empty title="还没有同步记录" note={signedIn ? "请确认手机已上传记录，再点击「立即同步」。" : undefined} />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] text-left text-[13px]">
                <thead>
                  <tr className="faint text-[11px] uppercase tracking-wide">
                    <th className="px-5 py-2 font-medium">类型</th>
                    <th className="px-3 py-2 font-medium">记录数</th>
                    <th className="px-3 py-2 font-medium">同步至</th>
                    <th className="px-3 py-2 font-medium">最近成功</th>
                    <th className="px-5 py-2 font-medium">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {types.map((type) => (
                    <tr key={type.data_type} className="border-t hairline">
                      <td className="px-5 py-3 font-medium">{TYPE_LABELS[type.data_type] ?? type.data_type}</td>
                      <td className="num px-3 py-3">{fmtInt(type.rows)}</td>
                      <td className="px-3 py-3">
                        {type.cursor_at ? new Date(type.cursor_at).toLocaleDateString("zh-CN") : "—"}
                      </td>
                      <td className="px-3 py-3">{relativeTime(type.last_success_at)}</td>
                      <td className="px-5 py-3">
                        {type.last_error ? (
                          <span title={type.last_error}>
                            <Badge tone="bad">失败 {type.consecutive_failures} 次</Badge>
                          </span>
                        ) : type.last_success_at ? (
                          <Badge tone="good">正常</Badge>
                        ) : (
                          <Badge tone="warn">待同步</Badge>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <div className="mt-4">
        <Card className="rise rise-4 p-0">
          <div className="flex items-center justify-between p-5 pb-3">
            <h3 className="text-[15px] font-semibold">最近任务</h3>
            <button
              className="text-[13px] font-medium disabled:opacity-50"
              style={{ color: "var(--accent)" }}
              disabled={retrying || !queue?.failed}
              onClick={() => void retry()}
            >
              重试近期失败任务
            </button>
          </div>
          {retryMessage ? <p role="status" className="muted px-5 py-2 text-[13px]">{retryMessage}</p> : null}
          {jobs.error ? (
            <Empty title="无法读取任务" note={jobs.error} action={<Button onClick={jobs.reload}>重试</Button>} />
          ) : jobs.loading && !jobs.data ? (
            <div className="flex h-24 items-center justify-center">
              <Spinner />
            </div>
          ) : (jobs.data?.jobs ?? []).length === 0 ? (
            <Empty title="没有同步任务" />
          ) : (
            <ul className="max-h-[420px] overflow-auto">
              {(jobs.data?.jobs ?? []).slice(0, 30).map((job, index) => (
                <li key={job.id} className={`flex items-center gap-3 px-5 py-3 ${index ? "border-t hairline" : ""}`}>
                  <span className="flex-1">
                    <span className="text-[13px] font-medium">{TYPE_LABELS[job.data_type] ?? job.data_type}</span>
                    <span className="faint ml-2 text-[11px]">
                      {MODE_LABELS[job.mode] ?? job.mode} · {relativeTime(job.created_at)}
                    </span>
                  </span>
                  {job.status === "error" || job.status === "blocked" ? (
                    <button
                      className="text-[12px] font-medium"
                      style={{ color: "var(--accent)" }}
                      disabled={retrying}
                      onClick={() => void retry(job.id)}
                    >
                      重试
                    </button>
                  ) : null}
                  <JobBadge status={job.status} error={job.error} />
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

    </>
  );
}

function JobBadge({ status, error }: { status: string; error: string | null }) {
  const map: Record<string, { tone: "good" | "warn" | "bad" | "neutral" | "info"; label: string }> = {
    done: { tone: "good", label: "完成" },
    running: { tone: "info", label: "进行中" },
    pending: { tone: "neutral", label: "等待" },
    error: { tone: "bad", label: "失败" },
    blocked: { tone: "bad", label: "需要登录" },
  };
  const item = map[status] ?? { tone: "neutral" as const, label: status };
  return (
    <span title={error ?? undefined}>
      <Badge tone={item.tone}>{item.label}</Badge>
    </span>
  );
}
