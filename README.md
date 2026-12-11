<p align="center">
  <img src="docs/images/logo.png" alt="Mi Health Pro" width="88" height="88" />
</p>

<h1 align="center">Mi Health Pro</h1>

<p align="center">在电脑上查看小米手环和手表的健康记录</p>

<p align="center">
  <a href="#下载安装">下载 Windows 版</a> ·
  <a href="#首次登录">扫码登录</a> ·
  <a href="#保留和迁移旧数据">迁移旧数据</a> ·
  <a href="#常见问题">常见问题</a>
</p>

Mi Health Pro 面向小米运动健康中国区账号。登录后，应用从小米云端拉取记录，并保存在这台电脑上。你可以在摘要和日历里查看按天整理的步数、卡路里、活动时长、心率、睡眠、血氧和运动等数据。

## 下载安装

Windows x64 提供两种下载，运行所需组件都已随包提供。

| 版本 | 如何打开 |
| --- | --- |
| **[安装版 EXE](https://github.com/oungy/mi-health-pro/releases/download/v0.2.0/Mi-Health-Pro-0.2.0-windows-x64-setup.exe)** | 双击安装包，完成后从开始菜单或桌面启动。 |
| **[绿色版 ZIP](https://github.com/oungy/mi-health-pro/releases/download/v0.2.0/Mi-Health-Pro-0.2.0-windows-x64-portable.zip)** | 解压整个 ZIP，再双击解压目录里的 `Mi Health Pro.exe`。 |

[查看最新发行页与更新记录](https://github.com/oungy/mi-health-pro/releases/latest)。当前发行包未签名，Windows 可能显示未知发布者提示。

## 首次登录

1. 打开桌面窗口。应用会准备本地服务，随后显示摘要页。
2. 点击 **开始连接**，或进入 **设置 → 扫码登录**。
3. 用手机上支持打开网页的扫码工具扫描二维码，在打开的小米账号页面按提示登录并确认。
4. 登录后会自动回填最近 90 天。可以先留在摘要页，数据入库后页面会自动更新。

如果小米运动健康 App 的内置扫一扫提示「不支持该二维码」，请改用手机上能打开网页的通用扫码工具。

## 日常使用

| 你想做什么 | 在哪里操作 |
| --- | --- |
| 查看今天的数据 | 打开 **摘要**，查看步数、活动消耗、活动时长及最后同步时间。 |
| 查看过去某一天 | 打开 **日历** 并选择日期。心率、睡眠、运动等页面也可以单独查看。 |
| 手动同步 | 点击 **摘要 → 立即同步**。在 **同步** 页查看任务进度。 |
| 调整自动同步 | 打开 **设置**，修改同步频率或打开、关闭自动同步。 |
| 退出应用 | 点击窗口右上角关闭按钮，或选择 **应用 → 退出 Mi Health Pro**。退出后后台同步暂停，下次打开继续。 |

![Mi Health Pro 摘要页](docs/images/overview.png)

[查看心率页](docs/images/heart.png) · [查看睡眠页](docs/images/sleep.png) · [观看 60 秒演示](docs/promo/mi-health-pro-promo-1080p.mp4)

## 保留和迁移旧数据

安装版和绿色版共用当前 Windows 用户的数据目录。选择 **应用 → 打开数据目录** 可以直接查看。默认位置如下。

```text
%LOCALAPPDATA%\MiHealthPro\data
```

覆盖安装或解压新版后打开，都会继续读取这个目录。备份时请先退出应用，再把数据库 `mihp.db` 和主密钥 `master.key` 一起保存。

浏览器版、Docker 版和旧备份可以按以下步骤迁移。

1. 停止原部署的网页服务和后台同步进程，把 `mihp.db` 和对应的 `master.key` 放在同一个文件夹。如果有 `mihp.db-wal`，也请保留在一起。Docker 用户可按[数据卷导出步骤](docs/DEPLOY.md#从-docker-导出到-windows-桌面版)准备文件。
2. 在桌面窗口顶部选择 **应用 → 导入旧数据…**，选中该文件夹并确认。
3. 等待应用载入已有数据，再到摘要或日历查看历史。导入会保留旧目录，替换前的桌面数据会备份到 `%LOCALAPPDATA%\MiHealthPro\import-backups`。若旧登录已失效，用同一小米账号重新扫码即可查看该账号的历史。

如果原部署用环境变量 `MIHP_MASTER_KEY` 提供密钥，请把当时使用的原始密钥写到导出文件夹里的 `master.key`。

## 常见问题

### 为什么手机上已经有记录，电脑上还没显示？

电脑从小米云端读取已上传的记录。先让手环和手机上的小米运动健康完成同步，再在桌面版点击 **立即同步**，并查看同步页的状态。日常活动优先采用小米日汇总。某天缺少活动时长时，摘要显示「—」。

### 为什么打开后出现「启动失败」？

窗口会显示具体原因并提供 **重试**。如果使用绿色版，请确认已完整解压，并从解压目录打开程序。

### 丢失主密钥后，怎样继续查看历史？

`master.key` 用于解密已保存的小米登录凭据。密钥丢失后，只要原数据库仍在，重新扫码绑定同一个账号即可继续查看该账号的历史。

## 浏览器、自托管与开发

- [Docker Compose 和浏览器部署](docs/DEPLOY.md)。Docker 数据保存在 `mihp-data` 卷。
- [源码运行、Windows 打包、REST API 和 MCP](docs/DEVELOPMENT.md)。外部 MCP 客户端可使用浏览器或 Docker 部署接入。
- [升级与备份](docs/UPGRADING.md) · [项目架构](docs/ARCHITECTURE.md) · [上游接口调研](docs/RESEARCH.md)

桌面版已在 Windows 11 x64 实测安装、绿色版启动、真机扫码、同账号重绑、同步和退出后的进程回收。旧数据迁移和双账号隔离使用临时数据库验证。没有开发环境的独立 Windows 机器仍待试装。

本项目与小米公司无隶属关系。项目采用 [MIT 许可证](LICENSE)，第三方项目与依赖见[第三方说明](THIRD_PARTY_NOTICES.md)。
