import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import QRCode from "qrcode";
import { version } from "../../package.json";
import { api, sessionApi, type ApiKeyRecord } from "../lib/api";
import { useApp } from "../lib/context";
import { useApi } from "../lib/useApi";
import { Card, Badge, Button, CopyButton, DefinitionRow, Empty, Modal, Spinner } from "../components/ui";
import { PageHeader } from "../components/AppShell";
import { relativeTime } from "../lib/format";
import { IconKey, IconPlus, IconQr, IconTrash } from "../components/Icons";
import DesktopMcp from "../components/DesktopMcp";

const INTERVALS = [
  { value: 5, label: "5 分钟（近实时）" },
  { value: 10, label: "10 分钟" },
  { value: 15, label: "15 分钟" },
  { value: 30, label: "30 分钟" },
  { value: 60, label: "1 小时" },
];

export default function SettingsPage() {
  const desktop = (window as Window & { mihpDesktop?: boolean }).mihpDesktop === true;
  const { status, reloadStatus, bump } = useApp();
  const [params, setParams] = useSearchParams();
  const settings = useApi(() => api.settings(), []);
  const keys = useApi(() => api.keys(), []);
  const [loginOpen, setLoginOpen] = useState(params.get("login") === "1");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [newKey, setNewKey] = useState<string | null>(null);
  const [keyName, setKeyName] = useState("");

  useEffect(() => {
    if (loginOpen) {
      params.delete("login");
      setParams(params, { replace: true });
    }
  }, [loginOpen, params, setParams]);

  const save = async (body: { sync_interval_minutes?: number; auto_sync_enabled?: boolean }) => {
    setSaving(true);
    setNotice(null);
    try {
      await api.saveSettings(body);
      settings.reload();
      void reloadStatus();
      setNotice("已保存。正在进行的同步任务会继续执行。");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const endpoint = `${window.location.origin}/mcp`;
  const snippet = JSON.stringify(
    {
      mcpServers: {
        "mi-health-pro": {
          type: "http",
          url: endpoint,
          headers: { "X-API-Key": "<在下方创建 API Key>" },
        },
      },
    },
    null,
    2
  );

  return (
    <>
      <PageHeader title="设置" subtitle={desktop ? "账号、同步、MCP 与桌面数据" : "账号、同步、MCP 与访问控制"} />

      {notice ? (
        <Card className="rise mt-5 py-3">
          <div className="text-[13px]">{notice}</div>
        </Card>
      ) : null}

      {/* account */}
      <div className="mt-5">
        <Card className="rise rise-1">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h3 className="text-[15px] font-semibold">小米账号</h3>
              <div className="muted mt-1 flex items-center gap-2 text-[13px]">
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ background: status?.account.connected ? "#34C759" : status?.account.configured ? "#FF9500" : "#8E8E93" }}
                />
                {status?.account.configured
                  ? `${status.account.user_id_masked} · ${status.account.region.toUpperCase()}`
                  : "尚未登录"}
                {status?.account.configured && !status.account.connected ? (
                  <span className="faint">（凭据已保存，等待后台校验）</span>
                ) : null}
              </div>
            </div>
            <div className="flex gap-2">
              <Button onClick={() => setLoginOpen(true)}>
                <IconQr size={16} />
                {status?.account.configured ? "重新扫码" : "扫码登录"}
              </Button>
              {status?.account.configured ? (
                <Button
                  variant="danger"
                  onClick={async () => {
                    await api.logout();
                    await reloadStatus();
                    bump();
                  }}
                >
                  退出登录
                </Button>
              ) : null}
            </div>
          </div>
          {status?.account.last_error ? (
            <p className="mt-3 text-[12px]" style={{ color: "#FF9500" }}>
              {status.account.last_error}
            </p>
          ) : null}
        </Card>
      </div>

      {/* sync */}
      <div className="mt-4">
        <Card className="rise rise-2">
          <h3 className="text-[15px] font-semibold">同步</h3>
          <p className="faint mt-1 text-[12px]">
            以下间隔适用于活动、心率、血氧和压力。血氧和压力至少间隔 10 分钟，睡眠、运动等其他数据按各自的周期同步。
          </p>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <label className="muted text-[13px]" htmlFor="interval">
              自动同步频率
            </label>
            <select
              id="interval"
              className="rounded-xl border bg-transparent px-3 py-2 text-[13px] outline-none hairline"
              value={settings.data?.sync_interval_minutes ?? 5}
              disabled={saving}
              onChange={(event) => void save({ sync_interval_minutes: Number(event.target.value) })}
            >
              {INTERVALS.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
            {settings.data ? (
              <span className="faint text-[11px]">下限 {settings.data.min_interval_minutes} 分钟</span>
            ) : null}
          </div>
          <div className="mt-4 flex items-center justify-between border-t pt-4 hairline">
            <div>
              <div className="text-[13px] font-medium">自动同步</div>
              <div className="faint text-[11px]">关闭后仅手动触发</div>
            </div>
            <button
              role="switch"
              aria-label="自动同步"
              disabled={saving || !settings.data}
              aria-checked={settings.data?.auto_sync_enabled ?? true}
              onClick={() => void save({ auto_sync_enabled: !(settings.data?.auto_sync_enabled ?? true) })}
              className="relative h-7 w-12 rounded-pill transition-colors"
              style={{ background: settings.data?.auto_sync_enabled ? "#34C759" : "var(--ring-track)" }}
            >
              <span
                className="absolute top-0.5 h-6 w-6 rounded-full bg-white shadow transition-all"
                style={{ left: settings.data?.auto_sync_enabled ? 22 : 2 }}
              />
            </button>
          </div>
        </Card>
      </div>

      {desktop && <DesktopMcp key={status?.account.binding_id ?? "offline"} signedIn={!!status?.account.configured} />}

      {desktop ? (
        <div className="mt-4">
          <Card className="rise">
            <h3 className="text-[15px] font-semibold">桌面数据</h3>
            <p className="muted mt-1 text-[13px]">
              使用窗口顶部的「应用」菜单打开数据目录，或从旧部署导入数据库和主密钥。
            </p>
          </Card>
        </div>
      ) : null}

      {/* MCP */}
      {!desktop && <div className="mt-4">
        <Card className="rise rise-3">
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-[15px] font-semibold">MCP 接入</h3>
            <Badge tone="info">Streamable HTTP</Badge>
          </div>
          <p className="faint mt-1 text-[12px]">
            支持 Streamable HTTP 的 Agent 可直接查询本服务已同步的健康记录。启用鉴权后，请将示例中的占位符换成下方创建的密钥。
          </p>
          <div className="card-soft mt-3 p-3">
            <div className="flex items-center justify-between gap-3">
              <code className="break-all text-[12px]">{endpoint}</code>
              <CopyButton text={endpoint} />
            </div>
          </div>
          <div className="mt-3 flex items-center justify-between">
            <span className="faint text-[11px]">client 配置示例</span>
            <CopyButton text={snippet} label="复制配置" />
          </div>
          <pre className="card-soft mt-1 overflow-x-auto p-3 text-[11px] leading-relaxed">{snippet}</pre>
          <div className="mt-3 flex flex-wrap gap-1.5">
            {[
              "health_overview",
              "daily_steps",
              "heart_rate",
              "sleep",
              "spo2",
              "stress",
              "workouts",
              "body_measurements",
              "trends",
              "sync_status",
              "trigger_sync",
              "data_coverage",
            ].map((tool) => (
              <span key={tool} className="card-soft rounded-pill px-2 py-0.5 font-mono text-[10px]">
                {tool}
              </span>
            ))}
          </div>
        </Card>
      </div>}

      {/* API keys */}
      {!desktop && <div className="mt-4">
        <Card className="rise rise-4">
          <h3 className="text-[15px] font-semibold">API Key</h3>
          <p className="faint mt-1 text-[12px]">
            服务端只保存 SHA-256 哈希。`trigger_sync` 需要 sync 权限；只读查询用 read 即可。
          </p>
          <div className="mt-3 flex gap-2">
            <input
              className="flex-1 rounded-xl border bg-transparent px-3 py-2 text-[13px] outline-none hairline"
              placeholder="用途，例如 Claude Desktop"
              value={keyName}
              onChange={(event) => setKeyName(event.target.value)}
            />
            <Button
              onClick={async () => {
                const created = await api.createKey(keyName.trim() || "未命名", ["read", "sync"]);
                setNewKey(created.data.key);
                setKeyName("");
                keys.reload();
              }}
            >
              <IconPlus size={15} />
              创建
            </Button>
          </div>
          <div className="mt-3">
            {(keys.data?.keys ?? []).length === 0 ? (
              <p className="faint text-[12px]">还没有 API Key。</p>
            ) : (
              <ul>
                {(keys.data?.keys ?? []).map((key: ApiKeyRecord) => (
                  <li key={key.id} className="flex items-center gap-3 border-t py-2.5 first:border-0 hairline">
                    <IconKey size={15} className="faint" />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px] font-medium">{key.name}</div>
                      <div className="faint text-[11px]">
                        {key.prefix}… · {key.scopes} · 最近使用 {relativeTime(key.last_used_at)}
                      </div>
                    </div>
                    <button
                      className="muted p-1"
                      aria-label="删除"
                      onClick={async () => {
                        await api.deleteKey(key.id);
                        keys.reload();
                      }}
                    >
                      <IconTrash size={15} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>
      </div>}

      {/* security */}
      {!desktop && settings.data && !settings.data.require_auth ? (
        <div className="mt-4">
          <Card className="rise">
            <div className="flex items-start gap-3">
              <span
                className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[13px] font-bold text-white"
                style={{ background: "#FF9500" }}
              >
                !
              </span>
              <div>
                <h3 className="text-[14px] font-semibold">当前未开启强制鉴权</h3>
                <p className="muted mt-1 text-[12px] leading-relaxed">
                  适合本机或可信内网使用。若要暴露到局域网/公网，请设置
                  <code className="mx-1 font-mono">MIHP_REQUIRE_AUTH=1</code>
                  并创建 API Key，否则任何能访问该端口的人都能读取健康数据。
                </p>
              </div>
            </div>
          </Card>
        </div>
      ) : null}

      {/* system access */}
      {!desktop && <div className="mt-4">
        <Card className="rise">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-[15px] font-semibold">系统访问</h3>
              <p className="faint mt-1 text-[12px]">
                {settings.data?.require_auth
                  ? "已开启密码登录：浏览器会话 14 天有效，退出后需要重新输入密码。"
                  : "当前未开启密码登录（仅限本机/隧道访问）。公网部署请设置 MIHP_REQUIRE_AUTH=1。"}
              </p>
            </div>
            <Button
              variant="secondary"
              onClick={async () => {
                await sessionApi.logout();
                window.location.reload();
              }}
            >
              退出系统
            </Button>
          </div>
        </Card>
      </div>}

      {/* about */}
      <div className="mt-4">
        <Card className="rise">
          <h3 className="mb-2 text-[15px] font-semibold">关于</h3>
          <DefinitionRow label="版本" value={version} />
          <DefinitionRow label="数据来源" value="小米运动健康（中国区）" />
          <DefinitionRow label="协议" value="hlth.io.mi.com · RC4 + SHA1 签名" mono />
          <DefinitionRow label="许可证" value="MIT" />
          <p className="faint mt-3 text-[11px] leading-relaxed">
            本项目与小米公司无隶属关系，使用非公开接口，接口变更可能导致同步失效。登录凭据加密保存，健康记录保存在本地数据库中。请妥善保管数据目录和备份。
          </p>
        </Card>
      </div>

      <LoginModal
        open={loginOpen}
        onClose={() => setLoginOpen(false)}
        onSuccess={() => {
          setLoginOpen(false);
          void reloadStatus();
          bump();
        }}
      />

      <Modal open={newKey !== null} onClose={() => setNewKey(null)} title="API Key 已创建">
        <p className="muted text-[13px]">这是唯一一次完整显示。请立即复制并妥善保存。</p>
        <div className="card-soft mt-3 flex items-center gap-2 p-3">
          <code className="flex-1 break-all text-[12px]">{newKey}</code>
          <CopyButton text={newKey ?? ""} />
        </div>
      </Modal>
    </>
  );
}

function LoginModal({
  open,
  onClose,
  onSuccess,
}: {
  open: boolean;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [state, setState] = useState<"loading" | "waiting" | "confirmed" | "error" | "expired">("loading");
  const [image, setImage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const timer = useRef<number | null>(null);
  // Keep the latest callback in a ref: the parent re-renders every few seconds
  // (status polling), and depending on its identity would restart this effect,
  // mint a new QR and orphan the token the user just scanned.
  const onSuccessRef = useRef(onSuccess);
  onSuccessRef.current = onSuccess;

  const stop = useCallback(() => {
    if (timer.current) window.clearInterval(timer.current);
    timer.current = null;
  }, []);

  useEffect(() => {
    if (!open) {
      stop();
      return;
    }
    let cancelled = false;
    let busy = false;
    setState("loading");
    setImage(null);
    setError(null);
    setHint(null);

    const poll = async (token: string) => {
      if (busy || cancelled) return;
      busy = true;
      try {
        const polled = await api.qrPoll(token);
        if (cancelled) return;
        const current = polled.data.state;
        if (current === "confirmed") {
          stop();
          setState("confirmed");
          window.setTimeout(() => onSuccessRef.current(), 700);
        } else if (current === "expired") {
          stop();
          setState("expired");
        } else if (current === "error") {
          stop();
          setState("error");
          setError(polled.data.error ?? "登录失败");
        }
      } catch (pollError) {
        if (cancelled) return;
        stop();
        setState("error");
        setError(pollError instanceof Error ? pollError.message : "轮询失败");
      } finally {
        busy = false;
      }
    };

    const start = async () => {
      try {
        const started = await api.qrStart();
        const dataUrl = await QRCode.toDataURL(started.data.login_url, {
          margin: 1,
          width: 260,
          color: { dark: "#000000", light: "#ffffff" },
        });
        if (cancelled) return;
        setImage(dataUrl);
        setHint(started.data.hint || null);
        setState("waiting");
        // Poll once almost immediately (a fast scan should not wait 2.5s),
        // then settle into the interval. Only depends on `open`.
        window.setTimeout(() => void poll(started.data.token), 600);
        timer.current = window.setInterval(() => void poll(started.data.token), 2500);
      } catch (startError) {
        if (cancelled) return;
        setState("error");
        setError(startError instanceof Error ? startError.message : "无法获取二维码");
      }
    };

    void start();
    return () => {
      cancelled = true;
      stop();
    };
  }, [open, stop]);

  return (
    <Modal open={open} onClose={onClose} title="扫码登录小米账号">
      <div className="flex flex-col items-center">
        {state === "loading" ? (
          <div className="flex h-[260px] w-[260px] items-center justify-center">
            <Spinner size={26} />
          </div>
        ) : null}
        {image && state !== "error" && state !== "expired" ? (
          <div className="rounded-2xl bg-white p-3">
            <img src={image} alt="小米登录二维码" width={260} height={260} />
          </div>
        ) : null}
        {state === "waiting" ? (
          <p className="muted mt-4 text-center text-[13px]">
            {hint ?? "用小米手机「设置 → 小米账号」右上角扫一扫，或用米家 / 小米商城 App 扫码"}
            <br />
            扫描后请在手机上确认登录。小米运动健康里的扫一扫用于绑定设备。
          </p>
        ) : null}
        {state === "confirmed" ? (
          <p className="mt-4 text-[13px] font-medium" style={{ color: "#34C759" }}>
            登录成功，正在建立会话…
          </p>
        ) : null}
        {state === "expired" ? (
          <Empty title="二维码已过期" note="关闭后重新打开即可获取新的二维码。" />
        ) : null}
        {state === "error" ? <Empty title="登录失败" note={error ?? "请稍后重试"} /> : null}
      </div>
    </Modal>
  );
}
