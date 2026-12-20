# 从源码运行与接口参考

Windows 安装程序和免安装版均内置 MCP，使用方法见[桌面版指南](../README.md#mcp-接入)。Docker Compose、反向代理、备份和故障排查见[部署指南](DEPLOY.md)。

## 从源码运行

需要 Python 3.11 或以上，建议使用 Node.js 22。API、同步 worker 和前端各使用一个终端，每个终端从源码根目录开始。API 与 worker 必须指向同一份数据目录，默认使用仓库下的 `data/`。测试时请使用独立目录和模拟数据。

**Windows PowerShell**

```powershell
# 终端 1：后端 API
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e "backend[dev]"
.\.venv\Scripts\python.exe -m uvicorn mihp.main:app --reload

# 终端 2：后台同步
.\.venv\Scripts\python.exe -m mihp.worker

# 终端 3：前端
Set-Location frontend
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

## 构建 Windows x64 安装程序与免安装版

构建机使用 Windows x64、Python 3.12 和 64 位 Node.js 22.12 或以上。从仓库根目录运行以下命令。

```powershell
py -3.12 -m venv .run\desktop-build\venv
.\.run\desktop-build\venv\Scripts\python.exe -m pip install -e 'backend[dev]' 'pyinstaller==6.22.3'
npm.cmd ci --prefix frontend
npm.cmd ci --prefix desktop
npm.cmd run build:win --prefix desktop
```

构建会在 `dist/desktop/` 生成安装程序 `mi-health-pro-windows-x64.exe` 和免安装版 `mi-health-pro-portable.zip`。文件名不含版本号，GitHub Releases 使用标签区分版本。发布时保留原文件名，附件的显示名称留空。

构建使用 Electron、NSIS 和 PyInstaller，首次构建会下载对应的构建依赖。当前本地构建产物未签名，Windows 可能显示未知发布者提示。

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

- 每种类型独立记录游标。任务全部分块成功后更新游标，已完成分块可以在重试时跳过。
- 未指定起始日期时，`incremental` 按游标回看，`backfill` 和 `full` 都查询配置的历史窗口。默认窗口为截至当天的 90 天，含首尾两日。显式起始日期优先。
- 日常活动优先使用小米日汇总的步数、距离、活动卡路里和活动时长。步数、距离和卡路里缺少日汇总时，使用按分钟去重的明细作为补充。活动时长缺失时，摘要显示「—」。
- 分块与任务进度写入 `sync_chunks`，worker 重启后从第一个未完成的块继续。
- 自动同步失败后会按 1、2、4 分钟递增退避，最长 60 分钟，随后续跑原任务的未完成分块。
- 客户端令牌桶默认每分钟补充 30 个令牌，遇到限流后，同一客户端内的请求共同等待冷却。
- 同步由独立 worker 执行，查询读取本地 SQLite。在线服务入队后即可返回任务编号。

页面的「最后同步」表示最近成功的同步时间，实际测量时间可能更早。网页可见时每 20 秒刷新同步状态，页面隐藏期间暂停轮询，恢复可见后重新检查。定时同步由 worker 控制，独立于页面轮询。

## MCP 接入

客户端使用 Streamable HTTP。桌面版和自托管版共用工具实现，各自管理数据库与授权，密钥不可互换。

| 服务 | 默认地址 | 授权与生命周期 |
| --- | --- | --- |
| Windows 桌面端 v0.3.0 起 | `http://127.0.0.1:18765/mcp` | 在「设置 → MCP 接入」启用，仅供本机使用。每次请求都要携带桌面端密钥，退出应用即停。 |
| Docker 或源码部署 | `http://127.0.0.1:8000/mcp` | 由 API 进程提供。启用 `MIHP_REQUIRE_AUTH=1` 后使用网页创建的 API Key 或 OAuth 令牌。 |

### Windows 客户端密钥

在设置页为每个 Agent 创建独立密钥。下面的 PowerShell 命令会提示输入密钥，并将其设置为当前终端会话的环境变量。输入时不会回显密钥。在同一终端中启动 `codex` 或 `claude`，并使用[对应的配置示例](../README.md#mcp-接入)。

```powershell
$secret = Read-Host 'Mi Health Pro MCP 密钥' -AsSecureString
$env:MIHP_API_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
$secret.Dispose()
```

该变量只对当前终端及从它启动的子进程生效。关闭终端后再次使用时需重新设置。图形客户端请使用其私有密钥设置或配置启动环境。密钥只在创建时完整显示一次，如果丢失，请先撤销旧密钥再创建新密钥。

桌面端每个密钥默认只有读取权限。创建时可以额外允许触发同步。切换账号、重新扫码绑定或导入数据库后，需重新授权。更换端口时先关闭服务，修改端口再开启，同时更新客户端的地址。

### HTTP 请求头

支持 `X-API-Key` 或 `Authorization: Bearer <密钥>`。下面以自托管服务为例，将占位符替换为对应服务的密钥，仅保存在客户端私有配置中。

```json
{
  "mcpServers": {
    "mi-health-pro": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": { "X-API-Key": "<在设置页创建>" }
    }
  }
}
```

### 工具与返回值

`health_overview` · `daily_steps` · `heart_rate` · `sleep` · `spo2` · `stress` ·
`workouts` · `body_measurements` · `trends` · `sync_status` · `trigger_sync` · `data_coverage`

`trigger_sync` 提交任务后立即返回。使用 `sync_status` 查询进度。
健康查询的 `meta` 提供 `data_as_of`、`last_synced_at` 与 `stale`。状态和入队接口有各自的元数据。

### 只支持 OAuth 的客户端

只有自托管部署提供 OAuth，支持 PKCE 与动态客户端注册。桌面端使用独立的本地密钥，未开放 OAuth 端点。

| 端点 | 作用 |
| --- | --- |
| `GET /.well-known/oauth-protected-resource` | 受保护资源元数据（RFC 9728） |
| `GET /.well-known/oauth-authorization-server` | 授权服务器元数据 |
| `POST /oauth/register` | 动态客户端注册（RFC 7591，公共客户端） |
| `GET/POST /oauth/authorize` | 浏览器同意页，需要管理密码 |
| `POST /oauth/token` | 授权码 / 刷新令牌换取访问令牌 |

在 Docker 部署的 `.env` 中启用鉴权，将域名替换为实际地址。管理密码留空时由服务生成。请同时参考[反向代理配置](DEPLOY.md#3-反向代理)。

```dotenv
MIHP_REQUIRE_AUTH=1
MIHP_ADMIN_PASSWORD=
MIHP_PUBLIC_URL=https://health.example.com
```

客户端访问 `/mcp` 时会收到 `401` 与
`WWW-Authenticate: Bearer resource_metadata="…"`，据此自动发现授权服务器并拉起授权页。
批准后客户端获得 1 小时有效的访问令牌与会自动轮换的刷新令牌。

access token / refresh token / 授权码在数据库里都只保存 SHA-256 哈希，权限仍是 `read` / `sync`。

## REST API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status?include_counts=` | 账号、各类型同步状态、任务队列。默认含记录数，传 `false` 时跳过历史计数，`types[].rows` 为 `null`。 |
| GET | `/api/coverage` | 各类记录总数、首末时间 |
| GET | `/api/overview?date=` | 某日健康概览（活动圆环、心率、睡眠、血氧、压力） |
| GET | `/api/daily?start=&end=` | 每日活动 |
| GET | `/api/heart-rate?start=&end=&sample_type=&limit=&sampling=` | 心率样本与完整区间汇总 |
| GET | `/api/sleep?start=&end=` | 睡眠会话与阶段 |
| GET | `/api/spo2?start=&end=&limit=` · `/api/stress?start=&end=&limit=` | 血氧、压力样本及完整区间统计 |
| GET | `/api/workouts` · `/api/workouts/{id}` | 运动记录 |
| GET | `/api/body` | 体重与体成分 |
| GET | `/api/calendar?month=YYYY-MM` | 日历聚合 |
| GET | `/api/trends?metric=&start=&end=&granularity=` | 趋势序列 |
| POST | `/api/sync` | 入队同步（`incremental` / `backfill` / `full`） |
| GET | `/api/sync/jobs` | 任务列表 |
| POST | `/api/sync/jobs/{id}/retry` | 重试单个任务 |
| POST | `/api/auth/qr/start` | 创建扫码登录请求 |
| GET | `/api/auth/qr/poll?token=` | 查询扫码结果 |
| GET/PUT | `/api/settings` | 同步频率、自动同步开关 |
| GET/POST/DELETE | `/api/keys` | API Key 管理 |

心率、血氧、压力可用 `limit` 限制返回的样本数（1 至 20000），省略时返回整个区间的样本。限制样本数时，默认选取最近的 N 条并按时间正序返回，统计仍覆盖完整区间。血氧页只请求 20 条，压力页只请求 1 条。心率曲线可使用 `sampling=range` 在完整区间抽样。

摘要的 `activity.available` 表示当天有日活动记录，`activity.active_minutes_available` 单独标识活动时间是否可用。两者都应先判断再显示数值。

趋势中的 `distance_km` 以公里返回。步数、距离、活动与运动热量、睡眠与运动时长按周或月累计。

`/api/sleep` 和 MCP 的 `sleep` 返回去重后的 `sessions` 明细，`include_naps` 控制是否包含已标记的小睡。`nightly` 和 `summary` 按起床日期汇总非小睡记录。同日分段睡眠合计时长，间隔不计入，评分取最长睡眠段。无法识别的睡眠阶段标为 `unknown`。

同一账号、相同小睡标记的两条记录，时间重叠超过较长记录的一半时视作重复。优先选取已识别阶段种类较多、监测指标更完整的记录，再按有无评分、睡眠时长和记录 ID 排序。每次写入变化后重新判断，保留各来源记录以支持后续更正。

健康查询成功时采用以下结构。

```json
{ "status": "ok", "data": { }, "meta": { "data_as_of": "...", "last_synced_at": "...", "stale": false } }
```

交互式文档：<http://localhost:8000/docs>

## 访问控制

Docker Compose 默认把端口绑定到 `127.0.0.1`（`MIHP_BIND_HOST`），可以在本机或通过 SSH 隧道访问。默认关闭网页密码鉴权。

如需远程访问，请先阅读[部署指南](DEPLOY.md#3-反向代理)。设为 `MIHP_REQUIRE_AUTH=1` 后，浏览器会先出现登录页。

- 密码取自 `MIHP_ADMIN_PASSWORD`。**留空时首次启动自动生成**，写入数据目录的
  `admin-password.txt`（权限 0600），容器里用
  `docker compose exec api cat /data/admin-password.txt` 查看。
- 登录成功后写入 `HttpOnly` + `SameSite=Lax` 的签名会话 Cookie，14 天有效。修改管理密码并重启服务后，旧会话失效。
- 连续 5 次输错后 10 分钟内拒绝继续尝试。
- MCP 客户端不走 Cookie，仍然使用 API Key 或 OAuth 访问令牌。

## 运行回归测试

从仓库根目录运行后端测试和静态检查，使用前面创建的虚拟环境。

```powershell
.\.venv\Scripts\python.exe -m pytest -q backend
.\.venv\Scripts\python.exe -m ruff check backend
```

```bash
.venv/bin/python -m pytest -q backend
.venv/bin/python -m ruff check backend
```

测试覆盖：签名与 RC4（RFC 6229 向量）、登录与扫码轮询、字段映射容错、UPSERT 幂等、
游标只进不退、分块断点续传、任务恢复、SQLite 去重、API 鉴权与参数校验。

前端测试覆盖同步完成后的刷新、切页时的请求顺序和隐藏页面暂停轮询。Windows 用户可使用 `npm.cmd`。

```bash
cd frontend
npm test
npm run build     # tsc -b + vite build
```

## 浏览器部署历史验证记录

2026-12-10 在 Windows 上用 Firefox、真实的小米运动健康中国区账号和小米手环联调。联调使用独立 SQLite，首次回填范围设为最近 7 天。

| 验证方式 | 结果 |
| --- | --- |
| 真机扫码、同步与网页刷新 | 首轮 8 类同步任务均完成。摘要页保持打开，步数和心率在同步后自动更新，并与本地 API 一致。真实数据也用于核对距离单位、周步数累计，以及心率曲线抽样前后的区间统计。 |
| 同一真实账号退出与重新绑定 | 退出后，摘要页自动回到连接提示，步数、心率和同步任务接口均返回空。重新扫码后恢复显示原有记录，原 worker 随后完成步数和心率的增量同步。 |
| 模拟双账号回归验证 | 使用模拟小米上游和临时 SQLite，验证任务按账号领取、换绑时会话刷新、记录按账号写入、同步历史及重试入口按账号隔离。两个不同真实账号之间的换绑尚未实测。 |

本轮有日常活动、心率、睡眠、血氧、压力和身体测量记录入库。所选日期范围内的运动与异常心跳任务成功完成，入库记录数均为零。仓库此前的端到端验证曾取得运动和异常心跳记录。
