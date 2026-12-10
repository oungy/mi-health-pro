<p align="center">
  <img src="docs/images/logo.png" alt="Mi Health Pro" width="96" height="96" />
</p>

<h1 align="center">Mi Health Pro</h1>

<p align="center">
  直连<strong>小米运动健康（中国区）</strong>的本地健康数据中心<br />
  扫码登录 · 自动增量同步 · Apple 健康风格界面 · MCP Server
</p>

数据不经过 Apple Health / Google Health Connect，直接从小米云端拉取，存进你自己的 SQLite。

> 非官方项目，与小米公司无隶属关系。使用的是小米 App 的非公开接口，接口变更可能导致同步失效。
> 本项目不会生成任何演示数据，也不会伪造"同步成功"状态。

---

## 目录

- [项目形态](#项目形态)
- [功能](#功能)
- [快速开始](#快速开始)
- [首次登录](#首次登录)
- [同步机制](#同步机制)
- [MCP 接入](#mcp-接入)
- [REST API](#rest-api)
- [数据与隐私](#数据与隐私)
- [开发](#开发)
- [验证范围](#验证范围)
- [已知限制](#已知限制)
- [文档](#文档)

---

## 项目形态

Mi Health Pro 是一个可自部署的 Web 应用。启动服务后，在电脑或手机浏览器中访问部署地址。本机默认入口是 `http://127.0.0.1:8000`，日常操作通过网页完成。

- **Web 页面与 API** 由 FastAPI 提供。浏览器通过项目自身的 REST API 读取本地 SQLite 中的数据，其他工具也可以通过 MCP 查询。
- **后台同步 worker** 在独立进程中运行。手环的数据由小米运动健康 App 上传到小米云端，用户在网页上发起扫码并在手机上确认登录，worker 随后通过小米运动健康 App 使用的非公开接口拉取账号中的数据。
- **部署** 支持 Docker Compose 和手动运行。API 与 worker 共用本机或自托管服务器上的 SQLite，打开网页可以查看数据，后台进程负责定期同步。

---

## 功能

| | |
| --- | --- |
| **账号** | 小米运动健康中国区扫码登录；`passToken` 自动轮换并加密持久化 |
| **数据** | 步数 / 距离 / 卡路里 / 心率 / 静息心率 / 睡眠与阶段 / 血氧 / 压力 / 运动 / 体重 / BMI / 体脂率 / 身体成分 / 异常心跳 |
| **同步** | 5 分钟近实时（可配置）、增量游标、7 天分块、断点续传、失败重试、限流退避 |
| **界面** | 10 个页面，深浅色跟随系统，桌面侧边栏 / 手机底部导航，自绘 SVG 图表 |
| **MCP** | Streamable HTTP，12 个工具，与 REST 共用同一查询层 |
| **存储** | SQLite（WAL），原始 JSON 留存，规范化数据幂等 UPSERT |


---

## 界面预览

> ▶ **[60 秒宣传片](docs/promo/mi-health-pro-promo-1080p.mp4)**（1080p · 30fps · 13 MB）

| 摘要 | 数据诊断 |
| --- | --- |
| ![摘要](docs/images/overview.png) | ![数据诊断](docs/images/diagnostics.png) |

| 心率 | 睡眠 |
| --- | --- |
| ![心率](docs/images/heart.png) | ![睡眠](docs/images/sleep.png) |

![运动](docs/images/workouts.png)

> 截图来自真实同步数据，账号已打码。

---

## 快速开始

从 [GitHub Releases](https://github.com/oungy/mi-health-pro/releases) 下载并解压源码，或克隆本仓库。以下命令从源码根目录运行。

### Docker Compose（推荐）

安装并启动 Docker，确认 `docker compose version` 可用。

**Windows PowerShell**

```powershell
Copy-Item -LiteralPath .env.example -Destination .env
docker compose up -d --build
```

**macOS / Linux**

```bash
cp .env.example .env
docker compose up -d --build
```

打开 <http://localhost:8000>。

两个容器：

- `mihp-api`：FastAPI + 前端静态站点 + `/mcp`
- `mihp-worker`：后台同步 worker（独立进程，不阻塞 API）

数据保存在名为 `mihp-data` 的卷中。重启容器后账号、数据库与同步游标都会保留。

### 本地开发

需要 Python 3.11 或以上，以及 Node.js 22。API、同步 worker 和前端各使用一个终端，每个终端从源码根目录开始。

**Windows PowerShell**

```powershell
# 终端 1：后端 API
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e "backend[dev]"
.\.venv\Scripts\python.exe -m uvicorn mihp.main:app --reload

# 终端 2：后台同步
.\.venv\Scripts\python.exe -m mihp.worker

# 终端 3：前端
cd frontend
npm.cmd ci
npm.cmd run dev
```

**macOS / Linux**

```bash
# 终端 1：后端 API
python3 -m venv .venv
.venv/bin/python -m pip install -e 'backend[dev]'
.venv/bin/python -m uvicorn mihp.main:app --reload

# 终端 2：后台同步
.venv/bin/python -m mihp.worker

# 终端 3：前端
cd frontend
npm ci
npm run dev
```

打开 <http://localhost:5173>。开发服务器会把 `/api` 和 `/mcp` 请求转发到本地的 `8000` 端口。

如需让后端直接提供构建好的前端，在 `frontend` 目录执行 `npm run build`（Windows 用 `npm.cmd run build`），然后停止开发 API、回到源码根目录，按系统运行以下命令。打开 <http://localhost:8000>。

**Windows PowerShell**

```powershell
$env:MIHP_FRONTEND_DIST = "frontend/dist"
.\.venv\Scripts\python.exe -m uvicorn mihp.main:app
```

**macOS / Linux**

```bash
MIHP_FRONTEND_DIST=frontend/dist .venv/bin/python -m uvicorn mihp.main:app
```

---

## 首次登录

1. 打开 **设置 → 扫码登录**。
2. 用「小米运动健康」App 扫码并在手机上确认。
3. 后台 worker 会自动开始回填历史数据（默认 90 天）。

凭据以 Fernet 加密存放在 SQLite 中，主密钥来自 `MIHP_MASTER_KEY`；未设置时会在数据目录
自动生成 `master.key`（权限 0600）。**丢失主密钥意味着只能重新扫码登录。**

---

## 同步机制

| 数据类型 | 默认间隔 | 回看重叠 |
| --- | --- | --- |
| 日常活动 | 5 分钟 | 2 天 |
| 心率 | 5 分钟 | 1 天 |
| 血氧 / 压力 | 10 分钟 | 2 天 |
| 睡眠 | 30 分钟 | 7 天 |
| 运动 | 30 分钟 | 30 天 |
| 身体测量 | 6 小时 | 30 天 |
| 异常心跳 | 60 分钟 | 7 天 |

设置页的自动同步间隔适用于日常活动、心率、血氧和压力。活动和心率至少间隔 5 分钟，血氧和压力至少间隔 10 分钟。
其他指标按表中的周期同步。

- 每种类型**独立游标**，只有整块提交成功后才推进。
- 分块与任务进度写入 `sync_chunks`，worker 重启后从第一个未完成的块继续。
- 自动同步失败后会按 1、2、4 分钟递增退避，最长 60 分钟，随后续跑原任务的未完成分块。
- 客户端令牌桶（默认 30 请求/分钟）+ 429/`Retry-After` 全局冷却，避免账号被风控。
- 同步在独立 worker 中进行，API 查询永远不会等待同步。

首页与各页面都会显示 **最后同步时间**、**数据截至时间**与 **是否过期**，历史数据不会被伪装成实时数据。

---

## MCP 接入

MCP 挂在 `http://<host>:8000/mcp`，使用 Streamable HTTP。

```json
{
  "mcpServers": {
    "mi-health-pro": {
      "type": "http",
      "url": "http://localhost:8000/mcp",
      "headers": { "X-API-Key": "<在设置页创建>" }
    }
  }
}
```

工具：

`health_overview` · `daily_steps` · `heart_rate` · `sleep` · `spo2` · `stress` ·
`workouts` · `body_measurements` · `trends` · `sync_status` · `trigger_sync` · `data_coverage`

`trigger_sync` 只入队，立即返回，不会阻塞；`sync_status` 用于查询进度。
每个返回值都带 `meta.data_as_of`、`meta.last_synced_at` 与 `meta.stale`。

### 只支持 OAuth 的客户端

有些 MCP 客户端不允许填写自定义 Header，只实现 OAuth 授权流程。服务端按 MCP 规范
（OAuth 2.1 + PKCE + 动态客户端注册）提供了完整支持：

| 端点 | 作用 |
| --- | --- |
| `GET /.well-known/oauth-protected-resource` | 受保护资源元数据（RFC 9728） |
| `GET /.well-known/oauth-authorization-server` | 授权服务器元数据 |
| `POST /oauth/register` | 动态客户端注册（RFC 7591，公共客户端） |
| `GET/POST /oauth/authorize` | 浏览器同意页，需要管理密码 |
| `POST /oauth/token` | 授权码 / 刷新令牌换取访问令牌 |

启用方式：

```bash
MIHP_REQUIRE_AUTH=1
MIHP_ADMIN_PASSWORD=<足够长的随机串>
MIHP_PUBLIC_URL=https://health.example.com   # 反向代理后必填
```

客户端访问 `/mcp` 时会收到 `401` 与
`WWW-Authenticate: Bearer resource_metadata="…"`，据此自动发现授权服务器并拉起授权页；
批准后拿到 1 小时有效的访问令牌与会自动轮换的刷新令牌，无需在客户端填写任何密钥。

access token / refresh token / 授权码在数据库里都只保存 SHA-256 哈希，权限仍是 `read` / `sync`。


---

## REST API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 账号、各类型同步状态、任务队列 |
| GET | `/api/overview?date=` | 某日健康概览（活动圆环、心率、睡眠、血氧、压力） |
| GET | `/api/daily?start=&end=` | 每日活动 |
| GET | `/api/heart-rate?start=&end=&sample_type=&limit=&sampling=` | 心率样本与完整区间汇总 |
| GET | `/api/sleep?start=&end=` | 睡眠会话与阶段 |
| GET | `/api/spo2` · `/api/stress` | 血氧 / 压力 |
| GET | `/api/workouts` · `/api/workouts/{id}` | 运动记录 |
| GET | `/api/body` | 体重与体成分 |
| GET | `/api/calendar?month=YYYY-MM` | 日历聚合 |
| GET | `/api/trends?metric=&start=&end=&granularity=` | 趋势序列 |
| POST | `/api/sync` | 入队同步（`incremental` / `backfill` / `full`） |
| GET | `/api/sync/jobs` | 任务列表 |
| POST | `/api/sync/jobs/{id}/retry` | 重试单个任务 |
| POST | `/api/auth/qr/start` · `/api/auth/qr/poll` | 扫码登录 |
| GET/PUT | `/api/settings` | 同步频率、自动同步开关 |
| GET/POST/DELETE | `/api/keys` | API Key 管理 |

心率的 `limit` 只限制样本数。默认返回最近的样本，`sampling=range` 会在整个区间内抽样，适合绘图。
趋势中的 `distance_km` 以公里返回。步数、距离、活动与运动热量、睡眠与运动时长按周或月累计。

所有响应统一为：

```json
{ "status": "ok", "data": { }, "meta": { "data_as_of": "...", "last_synced_at": "...", "stale": false } }
```

交互式文档：<http://localhost:8000/docs>

---

## 访问控制

Docker Compose 默认把端口绑定到 `127.0.0.1`（`MIHP_BIND_HOST`），可以在本机或通过 SSH 隧道访问。默认关闭网页密码鉴权。

要暴露到公网，先设 `MIHP_REQUIRE_AUTH=1`，浏览器会先出现登录页：

- 密码取自 `MIHP_ADMIN_PASSWORD`；**留空时首次启动自动生成**，写入数据目录的
  `admin-password.txt`（权限 0600），容器里用
  `docker compose exec api cat /data/admin-password.txt` 查看。
- 登录成功后写入 `HttpOnly` + `SameSite=Lax` 的签名会话 Cookie，14 天有效；
  改密码或删文件后重启，旧会话立即失效。
- 连续 5 次输错后 10 分钟内拒绝继续尝试。
- MCP 客户端不走 Cookie，仍然使用 API Key 或 OAuth 访问令牌。

---

## 数据与隐私

- 健康数据只写入你本机的 SQLite（Docker 卷 `mihp-data`）。
- 凭据使用 Fernet（AES-128-CBC + HMAC）加密，主密钥不写入数据库。
- API Key 只保存 SHA-256 哈希，界面上仅显示前缀。
- 默认不强制鉴权（适合本机/可信内网）。**暴露到局域网或公网前请设置 `MIHP_REQUIRE_AUTH=1` 并创建 API Key。**
- 上游跳转地址只允许 `*.xiaomi.com` 与 `*.io.mi.com`，避免被伪造响应引导到其他主机。

---

## 开发

```bash
cd backend
../.venv/Scripts/python -m pytest -q
../.venv/Scripts/python -m ruff check mihp tests
```

测试覆盖：签名与 RC4（RFC 6229 向量）、登录与扫码轮询、字段映射容错、UPSERT 幂等、
游标只进不退、分块断点续传、任务恢复、SQLite 去重、API 鉴权与参数校验。

前端：

```bash
cd frontend
npm test
npm run build     # tsc -b + vite build
```

---

## 验证范围

2026-12-10 在 Windows 上用 Firefox、真实的小米运动健康中国区账号和小米手环联调。联调使用独立 SQLite，首次回填范围设为最近 7 天。

| 验证方式 | 结果 |
| --- | --- |
| 真机扫码、同步与网页刷新 | 首轮 8 类同步任务均完成。摘要页保持打开，步数和心率在同步后自动更新，并与本地 API 一致。真实数据也用于核对距离单位、周步数累计，以及心率曲线抽样前后的区间统计。 |
| 同一真实账号退出与重新绑定 | 退出后，摘要页自动回到连接提示，步数、心率和同步任务接口均返回空。重新扫码后恢复显示原有记录，原 worker 随后完成步数和心率的增量同步。 |
| 模拟双账号回归验证 | 使用模拟小米上游和临时 SQLite，验证任务按账号领取、换绑时会话刷新、记录按账号写入、同步历史及重试入口按账号隔离。两个不同真实账号之间的换绑尚未实测。 |

本轮有日常活动、心率、睡眠、血氧、压力和身体测量记录入库。所选日期范围内的运动与异常心跳任务成功完成，入库记录数均为零。仓库此前的端到端验证曾取得运动和异常心跳记录。

---

## 已知限制

- **身体测量的设备与字段覆盖仍待验证**。本轮从账号历史同步到身体测量记录，体脂秤现场测量、各项字段对照与不同设备的兼容性尚未专项联调。
- **字段名可能因设备或 App 版本而不同**：解析不了的记录会被跳过，原始 JSON 仍然保留，
  不会写入伪造数据。「数据诊断」页能看到每一类的原始条数、入库条数和解析率。
  运动类型也走映射表，表里没有的活动 ID 会被跳过。
- 运动秒级明细与 GPS 轨迹尚未实现（协议来自 MIT 项目的 FDS 方案，可后续接入）。
- 上游只提供"上报过的数据"：设备未佩戴、未开启监测的时间段本来就没有记录。
- 时区按 `MIHP_TZ` 解析，切换时区不会重算历史记录的归属日。

---

## 文档

- [docs/RESEARCH.md](docs/RESEARCH.md) — 五个参考仓库的源码调研、功能对照表、许可证分析
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — 分层设计、数据模型、同步与查询链路
- [docs/DEPLOY.md](docs/DEPLOY.md) — 部署、反向代理、备份与恢复
- [docs/UPGRADING.md](docs/UPGRADING.md) — 升级步骤与兼容性说明
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) — 参考项目与许可证边界

---

## 许可证

MIT。参考项目均为 MIT；AGPL 项目未被复用，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
