import { useState } from "react";
import { api, type DesktopKey } from "../lib/api";
import { useApi } from "../lib/useApi";
import { Badge, Button, Card, CopyButton, Modal, Segmented, Spinner } from "./ui";
import { IconKey, IconPlus } from "./Icons";

type Client = "codex" | "claude" | "json";
const clients: { value: Client; label: string }[] = [
  { value: "codex", label: "Codex" },
  { value: "claude", label: "Claude Code" },
  { value: "json", label: "通用 JSON" },
];

export function clientConfig(client: Client, url: string, key?: string) {
  if (client === "codex") {
    return ['[mcp_servers.mi-health-pro]', 'url = "' + url + '"', 'bearer_token_env_var = "MIHP_API_KEY"'].join("\n");
  }
  const credential = client === "claude" ? "${MIHP_API_KEY}" : key ?? "<替换为你的 MCP 密钥>";
  return JSON.stringify({
    mcpServers: {
      "mi-health-pro": { type: "http", url, headers: { "X-API-Key": credential } },
    },
  }, null, 2);
}

function ClientSetup({ url, secret }: { url: string; secret?: string }) {
  const [client, setClient] = useState<Client>("codex");
  const configuration = clientConfig(client, url, secret);
  const includesSecret = client === "json" && !!secret;
  const hint = {
    codex: "将密钥保存到启动 Codex 的环境变量 MIHP_API_KEY，把以下内容加入 config.toml，重启客户端。",
    claude: "将密钥保存到启动 Claude Code 的环境变量 MIHP_API_KEY，将此服务加入项目的 .mcp.json。",
    json: includesSecret
      ? "复制的配置含完整密钥，只能粘贴到可信客户端的私有配置。请勿发送到对话或提交到仓库。"
      : "将占位符替换为密钥。支持手动配置的客户端可选择 Streamable HTTP，添加 X-API-Key 请求头。",
  };
  return (
    <div className="mt-4">
      <Segmented<Client> options={clients} value={client} onChange={setClient} />
      <p className="muted mt-2 text-[12px] leading-relaxed">{hint[client]}</p>
      <div className="card-soft mt-2 min-w-0 p-3">
        <pre className="overflow-x-auto whitespace-pre-wrap break-all text-[11px] leading-relaxed">
          {clientConfig(client, url)}
        </pre>
        <div className="mt-2 flex justify-end">
          <CopyButton text={configuration} label={includesSecret ? "复制配置（含密钥）" : "复制配置"} />
        </div>
      </div>
    </div>
  );
}

export default function DesktopMcp({ signedIn }: { signedIn: boolean }) {
  const { data, error, reload, loading } = useApi(api.desktopMcp, []);
  const [port, setPort] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [sync, setSync] = useState(false);
  const [secret, setSecret] = useState<string | null>(null);
  const [revoke, setRevoke] = useState<DesktopKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const update = async (action: () => Promise<void>) => {
    setFailure(null);
    setBusy(true);
    try {
      await action();
      reload();
    } catch (e) {
      setFailure(e instanceof Error ? e.message : "操作失败，请重试。");
    } finally {
      setBusy(false);
    }
  };

  if (!data) return (
    <Card className="mt-4">
      {loading ? <Spinner /> : <div className="flex items-center justify-between gap-2 text-[13px]">
        {error || "无法读取 MCP 设置"}<Button variant="secondary" onClick={reload}>重试</Button>
      </div>}
    </Card>
  );

  const selectedPort = port ?? String(data.port);
  const disabled = busy || loading;
  const configure = (enabled: boolean) => update(async () => {
    const next = enabled ? Number(selectedPort) : data.port;
    if (!/^\d+$/.test(String(next)) || next < 1024 || next > 65535) {
      throw new Error("请输入 1024 至 65535 之间的端口号。");
    }
    await api.configureMcp(enabled, next);
    setPort(String(next));
  });

  return (
    <>
    <Card className="mt-4">
      <div className="flex items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-[15px] font-semibold">MCP 接入</h3>
          <Badge tone={data.running ? "good" : data.error ? "warn" : "neutral"}>
            {data.running ? "运行中" : data.error ? "未启动" : "已关闭"}
          </Badge>
        </div>
        <button
          type="button" role="switch" aria-label="启用 MCP" aria-checked={data.enabled}
          disabled={disabled} onClick={() => void configure(!data.enabled)}
          className="relative h-7 w-12 shrink-0 rounded-pill transition-colors disabled:opacity-50"
          style={{ background: data.enabled ? "#34C759" : "var(--ring-track)" }}
        >
          <span className="absolute top-0.5 h-6 w-6 rounded-full bg-white shadow transition-all"
            style={{ left: data.enabled ? 22 : 2 }} />
        </button>
      </div>
      <p className="muted mt-2 text-[13px] leading-relaxed">
        允许本机的 Agent 通过密钥查询已同步的记录。退出应用后服务停止，下次打开时沿用当前设置。
        使用云端模型时，Agent 可能将查询结果发给模型服务商。
      </p>

      {data.running ? (
        <div className="card-soft mt-3 flex items-center justify-between gap-2 p-3">
          <div className="min-w-0">
            <p className="faint mb-1 text-[11px]">Streamable HTTP · 仅本机</p>
            <code className="break-all text-[12px]">{data.url}</code>
          </div>
          <CopyButton text={data.url} label="复制地址" />
        </div>
      ) : (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <label htmlFor="mcp-port" className="muted text-[13px]">本机端口</label>
          <input id="mcp-port" type="number" min={1024} max={65535} value={selectedPort}
            disabled={disabled} onChange={(e) => setPort(e.target.value)}
            className="w-24 rounded-xl border bg-transparent px-3 py-2 text-[13px] outline-none hairline" />
          {data.enabled && <Button disabled={disabled} variant="secondary" onClick={() => void configure(true)}>重试</Button>}
          {!data.enabled && <span className="faint text-[11px]">开启后生效</span>}
        </div>
      )}

      {(failure || error || data.error) && (
        <p role="alert" className="mt-3 text-[13px] text-[#FF453A]">{failure || error || data.error}</p>
      )}

      {data.running && (signedIn ? (
        <div className="mt-4">
          <h4 className="text-[13px] font-semibold">为 Agent 创建密钥</h4>
          <div className="mt-2 flex flex-wrap gap-2">
            <input aria-label="密钥名称" placeholder="名称，例如 Codex" value={name} maxLength={64}
              onChange={(e) => setName(e.target.value)}
              className="min-w-0 flex-1 rounded-xl border bg-transparent px-3 py-2 text-[13px] outline-none hairline" />
            <Button disabled={disabled} onClick={() => void update(async () => {
              const created = await api.createMcpKey(name.trim() || "Agent", sync);
              setSecret(created.data.key);
              setName("");
              setSync(false);
            })}>
              <IconPlus size={15} />创建密钥
            </Button>
          </div>
          <label className="muted mt-3 flex items-center gap-2 text-[12px]">
            <input type="checkbox" checked={sync} onChange={(e) => setSync(e.target.checked)} />
            允许触发同步（默认只读）
          </label>
        </div>
      ) : <p className="mt-3 text-[13px]">请先在上方扫码登录，再为当前账号创建密钥。</p>)}

      {data.keys.length > 0 && (
        <div className="mt-4 border-t pt-3 hairline">
          <h4 className="text-[13px] font-semibold">已授权的 Agent</h4>
          <p className="faint mt-1 text-[11px]">关闭服务会保留密钥。撤销密钥或重新扫码绑定后，旧密钥失效。</p>
          <ul>
            {data.keys.map((key) => (
              <li key={key.id} className="flex items-center gap-3 pt-3">
                <IconKey size={16} />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[13px] font-medium">{key.name}</div>
                  <div className="faint text-[11px]">{key.prefix}… · {key.sync ? "读取和同步" : "只读"}</div>
                </div>
                <Button variant="ghost" disabled={disabled} onClick={() => setRevoke(key)}>撤销</Button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {data.running && <details className="mt-4 border-t pt-3 hairline">
        <summary className="cursor-pointer text-[13px] font-medium">客户端配置示例</summary>
        <ClientSetup url={data.url} />
        <p className="muted mt-2 text-[12px]">连接后，可以让 Agent 调用 sync_status 查看最近一次同步时间。</p>
      </details>}
    </Card>

      <Modal open={secret !== null} title="连接你的 Agent" onClose={() => setSecret(null)}
        footer={<Button className="w-full" onClick={() => setSecret(null)}>已保存密钥</Button>}>
        {secret && <div className="max-h-[55vh] overflow-y-auto">
          <p className="muted text-[13px]">密钥仅显示一次，请保存到可信客户端。</p>
          <div className="card-soft mt-2 flex items-center gap-2 p-3">
            <code className="min-w-0 flex-1 break-all text-[12px]">{secret}</code>
            <CopyButton text={secret} label="复制密钥" />
          </div>
          <ClientSetup url={data.url} secret={secret} />
        </div>}
      </Modal>
      <Modal open={!!revoke} title="撤销密钥？" onClose={() => setRevoke(null)}
        footer={<div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setRevoke(null)}>取消</Button>
          <Button variant="danger" disabled={disabled} onClick={() => void update(async () => {
            if (revoke) await api.revokeMcpKey(revoke.id);
            setRevoke(null);
          })}>确认撤销</Button>
        </div>}>
        <p className="muted break-words text-[13px]">「{revoke?.name}」将无法再使用此密钥访问健康记录。</p>
      </Modal>
    </>
  );
}
