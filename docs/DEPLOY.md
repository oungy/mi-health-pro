# 部署指南

## 1. Docker Compose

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

两者共享 `mihp-data` 卷。API 只读数据库，worker 负责写入，通过 SQLite WAL 与任务队列解耦。

### 首次启动检查

```bash
curl -s localhost:8000/api/health
# {"status":"ok"}

curl -s localhost:8000/api/status | head -c 400
```

`data.account.configured` 为 `false` 表示还没有登录。

## 2. 登录

打开 `http://<host>:8000` → 设置 → 扫码登录。用支持打开网页的手机扫码工具扫描二维码，在小米账号页面登录并确认。扫码成功后 worker 会自动回填历史数据；
在「同步」页面可以看到每种数据的游标与任务队列。

## 3. 反向代理

必须把 `/api` 与 `/mcp` 一起转发，并保留 `Host` 头。

### Caddy

```
health.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

### Nginx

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
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

暴露到公网时：

1. `.env` 中设置 `MIHP_REQUIRE_AUTH=1`；
2. 在设置页创建 API Key，前端会把它保存在浏览器 localStorage；
3. `MIHP_ALLOWED_HOSTS=health.example.com`（可逗号分隔多个）。

> 若开启 `MIHP_REQUIRE_AUTH=1`，网页本身也需要 API Key：先通过数据库或临时把开关设回 0 创建一把，
> 再在浏览器开发者工具里执行 `localStorage.setItem('mihp-api-key', '<key>')` 后刷新。

## 4. 备份与恢复

数据库与主密钥都在同一个卷里：

```bash
docker run --rm -v mihp-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/mihp-backup-$(date +%F).tar.gz -C /data .

# 恢复
docker compose down
docker run --rm -v mihp-data:/data -v "$PWD":/backup alpine \
  sh -c "rm -rf /data/* && tar xzf /backup/mihp-backup-YYYY-MM-DD.tar.gz -C /data"
docker compose up -d
```

备份内容包含加密后的凭据；没有 `master.key` 时凭据无法解密，所以**必须连主密钥一起备份**。

### 从 Docker 导出到 Windows 桌面版

在原项目目录打开 PowerShell，将数据导出到一个新的空文件夹。

```powershell
New-Item -ItemType Directory -Path .\mihp-export
docker compose stop api worker
docker compose cp api:/data/. .\mihp-export\
```

把 `mihp-export` 文件夹交给桌面版的 **应用 → 导入旧数据…**。如果原部署通过 `MIHP_MASTER_KEY` 传入密钥，请将当时使用的原始密钥写入导出文件夹的 `master.key`。

## 5. 资源与限流

- 默认节奏（5 分钟）下，高优先级类型合计约 6~10 次/分钟，远低于会触发风控的量级。
- 令牌桶上限由 `MIHP_RATE_PER_MINUTE` 控制（默认 30）。修改前请确认不会与网页/API 共用同一账号的其他客户端冲突。
- 单次回填 90 天会产生约 13 个分块 × 8 种类型；首次同步通常需要数分钟到十几分钟。

## 6. 升级

见 [UPGRADING.md](UPGRADING.md)。

## 7. 故障排查

| 现象 | 排查 |
| --- | --- |
| 登录后一直没有数据 | `docker compose logs worker`；确认 `MIHP_TZ=Asia/Shanghai` |
| 状态页显示需要登录 | `passToken` 被上游轮换后刷新失败，重新扫码 |
| 任务一直 pending | worker 未启动，或 `auto_sync_enabled` 被关闭 |
| 数据明显滞后 | 检查 `MIHP_SYNC_INTERVAL_MINUTES` 是否被调大；查看 429 冷却日志 |
| 容器重启后登录丢失 | 挂载卷被重建，或 `MIHP_MASTER_KEY` 变化导致无法解密 |

## 8. 只支持 OAuth 的 MCP 客户端

开启强制鉴权后，不支持自定义 Header 的客户端可以走标准 OAuth 流程：

```bash
MIHP_REQUIRE_AUTH=1
MIHP_ADMIN_PASSWORD=$(python -c "import secrets; print(secrets.token_urlsafe(24))")
MIHP_PUBLIC_URL=https://health.example.com
```

要点：

- `MIHP_PUBLIC_URL` 必须与浏览器实际访问的地址一致（含协议），否则元数据里的端点会指向错误主机。
- 反向代理需要把 `/.well-known/*`、`/oauth/*` 与 `/mcp` 一起转发，并保留 `Host` 与 `X-Forwarded-Proto`。
- 授权页需要输入 `MIHP_ADMIN_PASSWORD`；连续 8 次失败会在 10 分钟内拒绝继续尝试。
- 客户端在 `/mcp` 收到 401 后读取 `WWW-Authenticate` 中的 `resource_metadata` 自行完成发现。
- 令牌只存哈希，访问令牌 1 小时过期，刷新令牌 30 天且每次使用都会轮换。
