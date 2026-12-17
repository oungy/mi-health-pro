# 部署指南

## 1. Docker Compose

在 Windows 上查看记录或连接同一台电脑中的 Agent，可以直接使用[桌面版](../README.md#下载安装)。需要常驻运行、跨设备访问或使用 OAuth 时，可以按以下步骤部署网页和 MCP 服务。

在项目根目录运行。已有 `.env` 时请保留原文件，跳过复制步骤。PowerShell 的复制命令为 `Copy-Item .env.example .env`。

```bash
cp .env.example .env
# 按需修改端口、时区、鉴权
docker compose up -d --build
docker compose logs -f worker
```

服务组成：

| 容器 | 作用 | 是否对外 |
| --- | --- | --- |
| `mihp-api` | REST API、Web UI、`/mcp` | 是（默认 8000） |
| `mihp-worker` | 定时调度与同步 | 否 |

两者共享 `mihp-data` 卷。API 读取健康数据，也会写入账号、设置和同步任务。worker 消费队列并同步记录。请在一个数据卷上只运行一个 worker。

### 首次启动检查

```bash
curl -s localhost:8000/api/health
# {"status":"ok"}

docker compose ps
```

确认 API 健康且 worker 正在运行，再打开 <http://127.0.0.1:8000>。默认端口仅绑定本机，默认不需要网页密码。

## 2. 登录

若启用了 `MIHP_REQUIRE_AUTH=1`，先输入网页管理密码。密码来自 `MIHP_ADMIN_PASSWORD`，留空时首次启动自动生成。可在本机终端执行 `docker compose exec api cat /data/admin-password.txt` 查看自动生成的密码。

进入 **设置 → 扫码登录**，按[小米账号扫码说明](../README.md#首次登录)操作。首次登录后，默认开启的自动同步会开始回填历史。可以在 **同步** 页查看记录数和任务状态。

## 3. 反向代理

如需远程访问，优先使用本机回环绑定和 SSH 隧道。通过反向代理提供服务时，请先在 `.env` 中启用鉴权，并将示例域名换成实际地址。以下配置假定代理运行在同一宿主机。容器健康检查使用 `127.0.0.1`，请在允许列表中保留它。

```dotenv
MIHP_BIND_HOST=127.0.0.1
MIHP_REQUIRE_AUTH=1
MIHP_ALLOWED_HOSTS=health.example.com,127.0.0.1,localhost
MIHP_PUBLIC_URL=https://health.example.com
```

执行 `docker compose up -d` 使配置生效。在打开外部访问之前，先在未登录的浏览器窗口确认网页要求输入管理密码。代理应使用 HTTPS，转发整个站点并保留 `Host` 头。

### Caddy

```
health.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

### Nginx

以下片段需配合你已有的 TLS 证书配置。

```nginx
server {
    listen 443 ssl http2;
    server_name health.example.com;

    # MCP 的 Streamable HTTP 需要关闭缓冲
    proxy_buffering off;
    proxy_read_timeout 3600s;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

浏览器通过密码登录，之后使用会话 Cookie。仅在需要接入外部客户端时创建 API Key 或配置 OAuth。管理密码、API Key、小米账号凭据应分开保管。

## 4. 备份与恢复

以下命令供 Bash 使用。先停止两个服务，再从只读数据卷制作快照。请把快照放在仓库之外。检查备份中包含 `mihp.db` 和配套密钥。使用 `MIHP_MASTER_KEY` 的部署需要单独备份原始密钥。

```bash
backup_dir="$HOME/mihp-backups"
mkdir -p "$backup_dir"
archive="mihp-$(date +%Y%m%d-%H%M%S).tar.gz"
docker compose stop worker api
docker run --rm -v mihp-data:/data:ro -v "$backup_dir:/backup" alpine \
  tar czf "/backup/$archive" -C /data .
tar tzf "$backup_dir/$archive"
# 仅做日常备份时，确认归档成功后恢复运行
docker compose start api worker
```

恢复时只使用自己可信的快照。建议先把快照解入一个**新卷**，保留旧卷直到验证完毕。下例在同一终端中使用上面的 `backup_dir` 和 `archive`，从其他备份恢复时请先改为对应的目录与文件名。

```bash
restore_volume="mihp-restore-$(date +%Y%m%d-%H%M%S)"
docker volume create "$restore_volume"
docker run --rm -v "$restore_volume:/data" -v "$backup_dir:/backup:ro" alpine \
  tar xzf "/backup/$archive" -C /data
echo "$restore_volume"
```

确认解包成功后，停止原服务。将 `docker-compose.yml` 底部 `volumes.mihp-data.name` 的值改为输出的新卷名，保留两个服务中的挂载配置。执行 `docker compose up -d --force-recreate`，核对历史记录和登录状态。后续备份、升级时请使用当前实际卷名。

### 从 Docker 导出到 Windows 桌面版

在原项目目录打开 PowerShell，将数据导出到一个新的空文件夹。

```powershell
$export = New-Item -ItemType Directory -Path (Join-Path $HOME ("mihp-export-" + (Get-Date -Format yyyyMMdd-HHmmss))) -ErrorAction Stop
docker compose stop worker api
if ($LASTEXITCODE -ne 0) { throw "服务停止失败" }
docker compose cp api:/data/. $export.FullName
if ($LASTEXITCODE -ne 0) { throw "数据导出失败" }
$export.FullName
```

将输出的文件夹交给桌面版的 **应用 → 导入旧数据…**。如果原部署通过 `MIHP_MASTER_KEY` 传入密钥，请将当时使用的原始密钥写入导出文件夹的 `master.key`。迁移后请避免两端同时用同一账号自动同步。

## 5. 资源与限流

- 实际请求量随指标、分页和回填范围变化。遇到上游限流时请等待冷却，避免连续重试。
- `MIHP_RATE_PER_MINUTE` 控制每分钟补充的令牌数，默认 30。每个客户端独立计数。
- 默认回填 90 天，每 7 天一个分块，每类指标约有 13 个分块。分块还可能涉及分页，实际请求量与耗时取决于记录数和网络情况。

## 6. 升级

见 [UPGRADING.md](UPGRADING.md)。

## 7. 故障排查

| 现象 | 排查 |
| --- | --- |
| 登录后一直没有数据 | 先确认手机端已同步。在 `docker compose logs worker` 中查看错误并核对时区设置。 |
| 状态页显示需要登录 | 登录凭据可能已失效。请在设置页重新扫码。 |
| 任务一直 pending | 用 `docker compose ps` 检查 worker，再核对登录状态和账号。关闭自动同步只停止定时创建新任务。 |
| 数据明显滞后 | 先核对设置页的自动同步开关与间隔，再检查 worker 日志中是否出现 429 或冷却提示。 |
| 容器重启后登录丢失 | 挂载卷被重建，或 `MIHP_MASTER_KEY` 变化导致无法解密 |

## 8. 只支持 OAuth 的 MCP 客户端

以下内容仅适用于自托管部署。按照[反向代理配置](#3-反向代理)开启强制鉴权后，不支持自定义 Header 的客户端可走 OAuth 流程。

要点：

- `MIHP_PUBLIC_URL` 必须与浏览器实际访问的地址一致（含协议），否则元数据里的端点会指向错误主机。
- 反向代理需要把 `/.well-known/*`、`/oauth/*` 与 `/mcp` 一起转发，并保留 `Host` 与 `X-Forwarded-Proto`。
- 授权页使用同一个网页管理密码。短时间内多次输入错误时，请稍后再试。
- 客户端在 `/mcp` 收到 401 后读取 `WWW-Authenticate` 中的 `resource_metadata` 自行完成发现。
- 令牌只存哈希，访问令牌 1 小时过期，刷新令牌 30 天且每次使用都会轮换。
