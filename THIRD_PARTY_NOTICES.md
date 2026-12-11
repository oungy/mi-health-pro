# 第三方说明

Mi Health Pro 的协议实现是对小米运动健康私有接口的**独立实现**，实现依据来自以下
开源项目的公开代码（仅作为协议事实来源，未逐行复制）。这些项目不属于本项目，
也不对其提供任何担保。

| 项目 | 版权 | 许可证 | 本项目使用方式 |
| --- | --- | --- | --- |
| [HUAYUE1024/mi-fitness-mcp-cn](https://github.com/HUAYUE1024/mi-fitness-mcp-cn) | © 2026 Aleksej Kubulashvili | MIT | 参考：云端签名、分块同步、游标推进、声明式表结构 |
| [lyizhuo/mi-health-mcp](https://github.com/lyizhuo/mi-health-mcp) | © 2026 Aleksej Kubulashvili | MIT | 参考：扫码登录轮询、任务队列、Fernet 凭据存储、MCP 传输 |
| [batareya16/MiFitnessHass](https://github.com/batareya16/MiFitnessHass) | © 2026 batareya16 | MIT | 参考：serviceLogin 流程、STS Cookie、Dalvik UA 说明 |
| [ilyasaftr/better-mi-fitness-sync](https://github.com/ilyasaftr/better-mi-fitness-sync) | © 2026 Ilyasa Fathur Rahman | MIT | 参考：FDS / GPS 明细协议的可行性（本项目暂未实现明细下载） |
| [shkyyy18/mi_fitness_data_bridge](https://github.com/shkyyy18/mi_fitness_data_bridge) | © 2026 Aleksej Kubulashvili | **AGPL-3.0-only** | **未复用任何代码**。仅阅读以确认字段语义（如 `muscle_rate` 为百分比） |

## 许可证边界

- 上表前四项均为 MIT，允许在保留版权与许可声明的前提下复用。
- `mi_fitness_data_bridge` 的新代码为 AGPL-3.0-only。由于其网络条款会要求通过网络
  提供服务的衍生作品整体以 AGPL 开源，本项目**没有**复制它的代码。若后续需要实现
  运动秒级明细与 GPS 轨迹，应从 MIT 许可的 `better-mi-fitness-sync`（`miclient`）
  派生，而不是从 AGPL 项目派生。

日常活动的日汇总日期和字段也参考了 [mifit 的公开验证记录](https://github.com/Jenwein/mifit)。

## Windows 发行包

Electron 和 Chromium 的许可文本随发行包提供。安装或解压后，`resources/LICENSES-runtime.txt` 汇集了构建时使用的 CPython 和应用依赖的许可文本。

## 商标

小米、Mi Fitness、小米运动健康是小米公司的商标。本项目为非官方项目，与小米公司
无隶属、赞助或背书关系。
