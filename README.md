<p align="center">
  <img src="docs/images/logo.png" width="84" height="84" alt="" />
</p>

<h1 align="center">Mi Health Pro</h1>

<p align="center">
  <strong>让 AI Agent 通过 MCP 直接查询你的小米运动健康数据</strong>
</p>

<p align="center">
  <a href="#下载安装">Windows 下载</a> ·
  <a href="#mcp-接入">MCP 接入</a> ·
  <a href="#工具列表">工具列表</a> ·
  <a href="docs/DEPLOY.md">自托管</a> ·
  <a href="https://github.com/oungy/mi-health-pro/releases/latest">版本说明</a>
</p>

> “对比最近两个完整周的平均睡眠时长和日均步数。哪些日期缺少记录？算平均值时把这些日期排除。”

Mi Health Pro 从**小米运动健康中国区**直接同步记录到本地 SQLite。你可以在电脑上浏览趋势，也可以让 Codex、Claude Code 等 Agent 通过内置的 MCP 服务查询同一份数据。无需手动导出文件，也无需经过 Apple 健康、Health Connect 或第三方 MCP 中转服务。

数据同步与 MCP 工具由 [RYAN-1201 和原项目贡献者](https://github.com/RYAN-1201/mi-health-pro) 开发。本社区分支将这些能力带到 Windows 桌面端，提供安装程序、免安装版和旧数据迁移。

## 下载安装

**Windows x64 · v0.3.1**　[下载安装程序](https://github.com/oungy/mi-health-pro/releases/download/v0.3.1/mi-health-pro-windows-x64.exe)　·　[下载免安装版（Portable）](https://github.com/oungy/mi-health-pro/releases/download/v0.3.1/mi-health-pro-portable.zip)　·　[更新说明与 SHA-256](https://github.com/oungy/mi-health-pro/releases/tag/v0.3.1)

- **安装程序**　按向导完成安装，以后从开始菜单启动。
- **免安装版**　完整解压下载的压缩包，运行文件夹里的 `Mi Health Pro.exe`。

两个版本都内置 MCP，不需要另装 Python、Node.js 或 Docker。它们共用当前 Windows 用户的数据目录，免安装版也会在电脑上保留数据。发行包未签名，Windows 可能显示「未知发布者」。升级前请先[备份数据](#备份与迁移)。

**macOS、Linux 或常驻服务器**可使用 [Docker Compose 部署](docs/DEPLOY.md)。浏览器和 MCP 客户端共用这套服务，关闭浏览器后仍可继续同步。

### 首次登录

1. 在手机上打开「小米运动健康」，确认手环或手表的记录已同步到小米云端。电脑无需蓝牙配对。
2. 在 Mi Health Pro 中选择 **设置 → 扫码登录**。使用小米手机 **设置 → 小米账号** 右上角的扫一扫，或用米家、小米商城扫码，并在手机上确认账号。
3. 保持应用运行，在 **同步** 页查看进度。首次默认回填最近 90 天的可用记录。回到 **摘要** 查看当天数据，或在 **日历** 中选择历史日期。

## MCP 接入

MCP（Model Context Protocol）让 Agent 按需调用工具。比如，回答上面的两周对比问题时，Agent 可以先检查数据是否已同步，再按天读取睡眠和步数。只想查看图表时，可以保持 MCP 关闭。

### 1. 开启服务并创建密钥

**Windows 桌面端**　打开 **设置 → MCP 接入**，开启服务，给每个 Agent 单独创建一枚密钥。默认只读。只有需要 Agent 主动发起同步时，才勾选「允许触发同步」。完整密钥只显示一次。

- 默认地址为 `http://127.0.0.1:18765/mcp`，传输方式为 **Streamable HTTP**。如果更换端口，请使用设置页显示的地址。
- 服务仅接受本机连接。退出应用会停止服务，下次启动会恢复开关状态。关闭开关保留密钥，选择 **撤销** 则使对应密钥失效。

<details>
<summary>查看桌面端 MCP 设置</summary>

![MCP 接入设置，含服务开关、端口、权限及客户端配置示例](docs/images/desktop-mcp.png)

</details>

**自托管服务**　默认地址为 `http://127.0.0.1:8000/mcp`。建议在 `.env` 中设置 `MIHP_REQUIRE_AUTH=1` 并重启服务，再到网页 **设置 → API Key** 创建密钥。网页创建的密钥包含读取和同步权限。跨设备访问请参考[反向代理与 OAuth 配置](docs/DEPLOY.md#3-反向代理)。

### 2. 配置客户端

以下示例使用 Windows 桌面端的默认地址。使用 Codex 或 Claude Code 时，先按照 [Windows 密钥设置指南](docs/DEVELOPMENT.md#windows-客户端密钥)，将刚创建的密钥保存到启动客户端的环境变量 `MIHP_API_KEY` 中。

如果客户端支持导入配置，可以在创建密钥时选择 **通用 JSON**。复制的配置包含完整密钥，请只粘贴到可信客户端的私有设置中。

<details>
<summary><strong>Codex</strong> · config.toml</summary>

将以下内容加入用户配置文件 `~/.codex/config.toml`，然后重新启动客户端。在 Codex CLI 中可用 `codex mcp get mi-health-pro` 检查配置是否已载入。[Codex MCP 配置参考](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

```toml
[mcp_servers.mi-health-pro]
url = "http://127.0.0.1:18765/mcp"
bearer_token_env_var = "MIHP_API_KEY"
```

</details>

<details>
<summary><strong>Claude Code</strong> · .mcp.json</summary>

在可信项目的 `.mcp.json` 中加入以下服务。如果已有 `mcpServers`，只合并其中的 `mi-health-pro` 一项。首次打开项目时，核对地址后允许连接。在项目目录运行 `claude mcp get mi-health-pro` 可查看连接状态。[Claude Code MCP 配置参考](https://code.claude.com/docs/en/mcp#environment-variable-expansion-in-mcp-json)

```json
{
  "mcpServers": {
    "mi-health-pro": {
      "type": "http",
      "url": "http://127.0.0.1:18765/mcp",
      "headers": { "X-API-Key": "${MIHP_API_KEY}" }
    }
  }
}
```

</details>

<details>
<summary><strong>其他 MCP 客户端</strong> · 手动填写连接信息</summary>

选择 Streamable HTTP，填写服务地址。在客户端的请求头设置中添加 `X-API-Key`，值为创建的密钥。也可以使用 `Authorization: Bearer <密钥>`。两种方式任选一种。仅支持云端连接的客户端无法直接访问电脑上的 `127.0.0.1`。

</details>

### 3. 验证连接

在 Agent 中发送下面的问题。即使首次同步尚未完成，也能用它检查连接。

> 请调用 mi-health-pro 的 `sync_status` 和 `data_coverage`，告诉我最近一次成功同步的时间，以及本地步数和睡眠记录各自的起止日期。

如果可以列出工具但没有记录，先检查桌面端的登录状态与同步进度。更多排查方法见[常见问题](#常见问题)。

## 工具列表

| 可以向 Agent 提的问题 | MCP 工具 |
| --- | --- |
| 今天走了多少步，活动消耗是多少？ | `health_overview` · `daily_steps` |
| 过去一周每天的睡眠时长和静息心率如何？ | `sleep` · `heart_rate` |
| 最近 30 天的血氧日均值和压力分布怎样？ | `spo2` · `stress` |
| 上个月累计运动多久，体重有何变化？ | `workouts` · `body_measurements` |
| 按周汇总最近三个月的步数和运动时长。 | `trends` |
| 数据覆盖哪些日期，最后一次同步是什么时候？ | `data_coverage` · `sync_status` |
| 重新同步今天的活动记录，并检查任务是否完成。 | `trigger_sync` · `sync_status` |

`trigger_sync` 需要同步权限，提交任务后立即返回。健康数据来自最近一次同步，测量时间可能更早。建议在做趋势分析时，先确认最新记录时间和缺失日期。

## 界面预览

![使用模拟数据展示活动圆环、七天步数、心率、睡眠、血氧与压力](docs/images/overview-demo.png)

摘要示例使用模拟数据。更多界面可查看[心率](docs/images/heart.png)、[睡眠](docs/images/sleep.png)、[运动记录](docs/images/workouts.png)和[视频演示](docs/promo/mi-health-pro-promo-1080p.mp4)。

## 常见问题

**手机提示二维码不受支持。** 「小米运动健康」内的扫一扫用于绑定设备。请换用[小米账号扫码入口](#首次登录)，二维码过期后重新打开登录窗口。

**手机有数据，电脑上没有。** 确认两端账号一致，先在手机完成同步，再在电脑上选择 **立即同步**。任务入队后到 **同步** 页查看结果。个别日期缺失时可用 **回填历史**，先确认天数。单项指标长期为空时，检查设备监测开关和 **数据诊断**。

**手机和手环把同一晚睡眠记了两次。** 升级到 v0.3.1 后，首次启动会自动检查已有记录。高度重叠的两条记录只统计一次，优先采用睡眠阶段和监测指标更完整的一条。同一晚分段睡眠会保留各段明细，中间的空档不计入睡眠时长。[了解去重规则与升级步骤](docs/UPGRADING.md#多设备睡眠统计)

**找不到 MCP 开关，或客户端连不上。** 桌面端需要 v0.3.0 或更高版本。确认应用正在运行，设置页显示「运行中」，客户端地址与设置页一致。端口被占用时可换一个端口并重试。容器或远程主机中的 `127.0.0.1` 指向它们自身。

**客户端提示 401，或可以查询但不能同步。** 重新扫码绑定或导入旧数据后，请创建新密钥并更新客户端配置。需要主动同步时，请确认密钥具有同步权限。单纯读取已同步记录只需只读密钥。

## 备份与迁移

在 **应用 → 打开数据目录** 查看位置，默认为 `%LOCALAPPDATA%\MiHealthPro\data`。升级或换机前先完全退出应用，再复制整个目录，保留数据库、`master.key` 和配套文件。

同机升级可直接安装新版或把免安装版解压到新文件夹。换机时使用 **应用 → 导入旧数据…**。导入前会备份原数据，随后整份替换当前数据。导入完成后请重新开启 MCP 并创建密钥。[备份与恢复指南](docs/UPGRADING.md#桌面版备份与恢复)

## 数据与隐私

- **同步**　应用直接访问小米云端的非公开接口。扫码和更新数据需要联网，实际可用的指标取决于设备和手机设置。
- **存储**　小米登录凭据经过加密，健康记录与原始数据保存在本地数据库，数据库未整体加密。退出账号后历史记录仍然保留。
- **Agent**　MCP 在本机提供查询接口。使用云端模型时，客户端可能将工具返回的健康数据发送给模型服务商。请只授权可信客户端，不要公开密钥、数据库或登录二维码。

本项目与小米公司无隶属关系，健康记录仅供日常参考。

## 开发与贡献

[源码运行与 API 参考](docs/DEVELOPMENT.md) · [架构设计](docs/ARCHITECTURE.md) · [部署指南](docs/DEPLOY.md) · [版本迁移](docs/UPGRADING.md) · [接口调研](docs/RESEARCH.md)

欢迎通过 [Pull Request](https://github.com/oungy/mi-health-pro/pulls) 改进本分支。反馈问题时请注明应用版本、运行环境和复现步骤，并隐去账号及健康信息。通用问题可先查看[原项目的 Issues](https://github.com/RYAN-1201/mi-health-pro/issues)。

[MIT 许可证](LICENSE) · [第三方项目与依赖](THIRD_PARTY_NOTICES.md)
