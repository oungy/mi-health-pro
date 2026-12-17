# Mi Health Pro 架构设计

## 1. 系统总览

```mermaid
flowchart LR
    UI["浏览器或 Windows 桌面窗口"] -->|REST| API["FastAPI"]
    Client["MCP 客户端"] -->|Streamable HTTP| MCP["MCP 服务"]
    MCP -->|健康查询| Query
    MCP -->|提交同步任务| DB
    API -->|健康查询| Query["QueryService"]
    Query -->|读取| DB[("SQLite")]
    API <-->|设置、账号与任务| DB
    Worker["同步 worker"] <-->|领取任务、写入记录与更新进度| DB
    Worker <-->|同步记录| Cloud["小米云端"]
    API <-->|扫码登录| Cloud
```

worker 从小米云端拉取记录，API 直接查询本地数据库。二者通过 SQLite 共享进度、设置与登录凭据。Windows 版由 Electron 管理这两个进程，自托管版由 Docker Compose 或启动脚本管理。

---

## 2. 目录结构

```
Mi Health Pro/
├── docker-compose.yml
├── .env.example
├── docs/{RESEARCH,ARCHITECTURE,DEPLOY,DEVELOPMENT,UPGRADING}.md
├── desktop/                  Electron、服务启动与 Windows 打包
├── backend/
│   ├── pyproject.toml · Dockerfile
│   ├── mihp/
│   │   ├── config.py          环境变量 → Settings
│   │   ├── db.py              连接、迁移、表规格、UPSERT 生成
│   │   ├── security.py        Fernet 凭据加密、API Key 哈希
│   │   ├── desktop.py         桌面服务入口
│   │   ├── desktop_import.py  旧数据检查、导入与恢复
│   │   ├── xiaomi/
│   │   │   ├── crypto.py      nonce / 签名 / RC4
│   │   │   ├── auth.py        serviceLogin、扫码、续期、会话缓存
│   │   │   ├── client.py      签名请求、分页、限流、退避
│   │   │   └── mapping.py     原始 JSON → 规范化记录（含 raw 留档）
│   │   ├── services/
│   │   │   ├── query.py       ★ REST + MCP 共享查询层
│   │   │   ├── sync.py        同步引擎
│   │   │   ├── scheduler.py   调度器 + 任务循环
│   │   │   └── diagnostics.py 原始记录诊断与重新解析
│   │   ├── api/
│   │   │   ├── app.py         应用装配、CORS、Host 校验
│   │   │   ├── deps.py        API Key 鉴权
│   │   │   ├── routes_health.py
│   │   │   ├── routes_sync.py
│   │   │   ├── routes_auth.py
│   │   │   ├── routes_diagnostics.py
│   │   │   ├── routes_oauth.py
│   │   │   └── routes_admin.py
│   │   ├── mcp_server.py
│   │   ├── worker.py          同步 worker 入口
│   │   └── main.py            uvicorn 入口
│   └── tests/
└── frontend/
    ├── package.json · vite.config.ts · tailwind.config.js
    └── src/{pages,components,lib,styles}
```

---

## 3. 数据层

### 3.1 规范化表

八张业务表的主键为 `(user_id, id)`，`id` 由上游记录的标识或时间派生。原始记录表 `raw_records` 使用 `(user_id, data_type, source_key)` 作为主键。重复拉取同一条记录时，按主键更新。

| 表 | 时间列 | 幂等键 |
| --- | --- | --- |
| `daily_activity` | `date`(YYYY-MM-DD) | `mi:act:{date}` |
| `heart_rate_samples` | `ts` | `mi:hr:{ts}` / `mi:rhr:{ts}` |
| `sleep_sessions` | `start_at` / `end_at`（归属起床日） | `mi:sleep:{record_id}:{anchor}` |
| `workouts` | `start_at` | `mi:work:{workout_id}` |
| `body_measurements` | `ts` | `mi:body:{ts}` |
| `spo2_samples` | `ts` | `mi:spo2:{ts}` |
| `stress_samples` | `ts` | `mi:stress:{ts}` |
| `abnormal_heart_beat_events` | `start_at` | `mi:ahb:{ts}` |
| `raw_records` | `fetched_at` | `(user_id, data_type, source_key)` |

业务表使用带条件的 UPSERT。内容未变时，保留已有的 `updated_at`。同步结果和最后一次成功的时间单独存放在 `sync_state`。

### 3.2 同步状态

```sql
sync_state(user_id, data_type, cursor_at, last_success_at, last_attempt_at,
           last_error, consecutive_failures, updated_at, PRIMARY KEY(user_id, data_type))
sync_jobs(id, user_id, data_type, mode, start_date, end_date, priority,
          status, attempts, error, created_at, started_at, finished_at)
sync_chunks(job_id, seq, start_date, end_date, status, records, error, updated_at,
            PRIMARY KEY(job_id, seq))
```

- 每类指标的游标在任务的全部分块成功后更新，旧时间不会覆盖较新的值。
- worker 启动时把中断的任务和分块从 `running` 改回 `pending`。重试时复用已有分块，跳过已完成的部分。
- `incremental` 按游标回看。未指定起始日期时，`backfill` 和 `full` 都重新查询配置的历史窗口。显式起始日期优先。

---

## 4. 小米适配层（唯一入口）

`mihp/xiaomi/*` 是整个项目**唯一**允许发请求到小米的地方。

### 4.1 会话生命周期

扫码后，后端将加密的登录凭据和新的 `binding_id` 写入数据库。进程内的会话与绑定标识关联。重新扫码或退出后，worker 会检查账号与绑定状态。登录过程使用 `_login_lock` 和 `epoch` 合并并发刷新，凭据轮换时比对旧密文后再更新。

### 4.2 签名

```
nonce        = 8B random || BE32(epoch_ms // 60000)
signed_nonce = SHA256(ssecurity_bytes || nonce)
数据签名      = B64(SHA1("POST&" + path + "&data=" + data [+ "&rc4_hash__=" + h] + "&" + B64(signed_nonce)))
密文          = RC4(signed_nonce, 明文, drop=1024) → B64
提交          = data, rc4_hash__(加密), signature, _nonce
响应          = B64 → RC4 解密 → JSON
```

### 4.3 限流预算

- 令牌桶：`MIHP_RATE_PER_MINUTE`（默认 30），桶容量 5。
- 每次同步的实际请求量随分页、指标、历史范围与重试次数变化。
- 遇到限流时按 `Retry-After` 或从 2 秒开始的指数退避加入随机延迟。每次冷却最多 30 秒，同一个客户端内的请求共享冷却时间。

---

## 5. 同步引擎

### 5.1 调度策略

| 数据类型 | 默认间隔 | 回看重叠 | 说明 |
| --- | --- | --- | --- |
| daily_activity | 5 min | 2 天 | 当天数据可能多次变化 |
| heart_rate | 5 min | 1 天 | 采样频率高 |
| spo2 | 10 min | 2 天 | |
| stress | 10 min | 2 天 | |
| sleep | 30 min | 7 天 | 睡眠结算可能延迟 |
| workouts | 30 min | 30 天 | 运动后上报有延迟 |
| body_measurements | 6 h | 30 天 | 体重秤事件稀疏 |
| abnormal_heart_beat | 60 min | 7 天 | |

设置页的间隔适用于活动、心率、血氧和压力，生效值取各自下限与配置值中的较大者。其他指标沿用固定周期。

### 5.2 单类型增量流程

1. 在配置的时区确定截止日。在没有显式起始日时，历史窗口从截止日向前数 `backfill_days - 1` 天，包含两端。
2. 增量任务已有游标时，从游标日期向前回看 `overlap_days - 1` 天，且不早于历史窗口的起始日。
3. 默认每 7 天切一块。按顺序处理未完成的分块，从小米接口分页获取数据，再进行字段映射。
4. 保存原始记录、写入标准化记录、标记分块完成分别提交。中途退出时，重跑未完成分块依靠 UPSERT 去重。
5. 所有分块成功后记录最近成功时间并更新游标。任务结果写回 `sync_jobs`。

### 5.3 失败与重试

- 普通云端错误默认每块最多尝试 3 次。调度器按失败次数退避，最长等待 60 分钟。
- 遇到认证错误时尝试刷新会话。再次失败后任务进入 `blocked`，UI 提示重新登录。
- 遇到限流时客户端进入冷却，持续失败时分块会标记为失败。
- worker 意外停止后，重启时会将正在运行的任务和分块重置为待处理。

---

## 6. 查询层（REST 与 MCP 共用）

REST 与 MCP 的健康查询使用同一个 `QueryService`，下面是响应结构示例。

```json
{
  "status": "ok",
  "data": {},
  "meta": {
    "source": "mi_fitness_cloud",
    "data_as_of": "2026-12-06T08:12:00+08:00",
    "last_synced_at": "2026-12-06T09:05:00+08:00",
    "stale": false,
    "timezone": "Asia/Shanghai"
  }
}
```

- `data_as_of` 表示所查询数据对应的时间。
- `last_synced_at` 取涉及指标中最近一次成功同步的时间。
- `stale` 在没有有效成功时间或距上次成功超过 `MIHP_STALE_MINUTES` 时为真，默认阈值是 30 分钟。多指标摘要中的这个值无法代表每一项的更新情况。

页面可见时每 20 秒检查同步状态。只有同步页需要完整的记录数，其他页面传 `include_counts=false`。任务列表按账号和创建时间检索，队列计数按账号和状态分组。两条查询分别使用对应的复合索引。

血氧和压力页的每日汇总、分布与最新样本使用同一个 SQLite 读事务。区间均值用全部样本的总和除以样本数。明细通过 SQL 的 `LIMIT` 截取最近的记录，再恢复成时间正序。

---

## 7. MCP

桌面端和自托管服务在 `mcp_server.py` 中注册相同的 12 个工具，复用 `QueryService` 和同步队列。

### Windows 桌面端

Electron 窗口的私有 API 仍使用动态端口和本次运行专用的令牌。开启 MCP 后，API 进程额外在 `127.0.0.1:18765` 监听，端口可配置。独立监听器仅处理 `/mcp`，校验 Host、Origin、桌面密钥及登录绑定。每次工具调用都独立验证授权，避免共享长连接会话中的权限。

桌面端只保存密钥的哈希、前缀、名称、授权范围和关联信息。授权绑定到本次扫码登录，凭据正常续期仍可使用。重新绑定账号后旧密钥失效。导入旧数据时移除导入副本中的桌面 MCP 设置。端口冲突仅影响 MCP，桌面窗口仍可用于修改端口或关闭服务。

### 自托管服务

- 传输：**Streamable HTTP**，挂载在 `/mcp`。
- 工具：`health_overview`、`daily_steps`、`heart_rate`、`sleep`、`spo2`、`stress`、`workouts`、`body_measurements`、`trends`、`sync_status`、`trigger_sync`、`data_coverage`。
- 启用鉴权时可用 `X-API-Key` 或 `Authorization: Bearer`。`trigger_sync` 需要 `sync` 权限。
- `trigger_sync` 将任务入队，通过 `data.enqueued` 返回任务编号列表。任务由 worker 异步执行。

---

## 8. 安全

| 面 | 措施 |
| --- | --- |
| 凭据 | 使用 Fernet 加密登录凭据。主密钥来自环境变量或 `master.key`。SQLite 中的健康记录未整体加密。 |
| API | API Key 只保存哈希和前缀，可授予 `read`、`sync` 和 `admin` 权限。 |
| 浏览器 | 可启用管理密码和会话 Cookie。默认允许两个本地开发来源，Host 白名单需单独配置。 |
| 上游 | 检查登录回调和轮询地址域名。 |
| 容器 | 进程使用非 root 用户运行，默认仅向本机回环地址发布端口。 |

---

## 9. 前端

- React 18 + TypeScript + Vite + Tailwind。
- 设计语言：Apple 健康 —— 大标题、圆角卡片、细描边、系统字体栈、系统级色彩（红/橙/绿/蓝/紫/青）。
- 图表自绘 SVG（面积图、柱状图、环形进度、睡眠阶段条），不引入通用图表库，保证视觉一致与体积可控。
- 深浅色跟随系统并可手动切换。移动端使用底部导航栏，桌面端使用侧边栏。
- 页面展示最近成功同步时间和过期提示。摘要会通过 `activity.available` 区分缺少活动记录和记录值为零。

---

## 10. 部署

Docker Compose 启动 `api` 和 `worker` 两个容器，共用挂载在 `/data` 的 `mihp-data` 卷。FastAPI 提供构建好的网页，另配反向代理可用于 HTTPS。

Windows 桌面版的 API 使用回环地址、动态端口与本次启动的访问令牌。退出窗口后服务停止。旧数据导入和中断恢复由 `desktop_import.py` 处理。
