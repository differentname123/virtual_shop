# `discord-embed` · Discord Embed 富文本卡片构建器

> 合规域：`compliant` | 所属板块：`社群与游戏工具` | 代码入口：[view.html](./view.html) | 清单：[plugin.json](./plugin.json)

## 1. 工具定位与核心目的
让不熟悉 JSON 转义规则的 Discord 群主、机器人开发者或内容运营者，在**贴近真实 Discord 暗色主题的实时预览界面**里可视化配置 Embed 公告卡片（作者、边栏色、标题链接、正文、缩略图、Banner 大图、最多 25 组字段、页脚与时间戳），实时生成拿来即用的 JSON、Webhook cURL、`discord.js` 与 `discord.py` 代码。

## 2. 目标用户与使用场景
- **典型用户**：Discord 社区管理员、开源项目维护者、Bot 开发者。
- **高频场景**：编写群规欢迎页、更新日志公告、工单面板说明；生成 `discord.py` / `discord.js` 代码片段直接贴进 Bot 仓库。

## 3. 设计理念与不可妥协原则
- **遵守 Discord 官方硬上限并实时预警**：实时统计总字数（官方限制 `<= 6000` 字符）以及各字段上限，超标立刻变红提示，避免发 Webhook 时报 HTTP 400。
- **不代管真实 Webhook Token**：明确不从前端直接向第三方 Webhook URL 发起跨域请求（CORS 拦截且易泄漏 Token），仅导出可安全粘贴/执行的 JSON 与 cURL 模板。
- **危险链接协议过滤**：仅允许 `http://` 与 `https://` 图片或跳转 URL，不符合时显式提醒。

## 4. 核心功能、算法口径与数据真源
- **4 种导出形态**：标准 Webhook JSON (`{"embeds": [...]}`)、Shell Webhook cURL、`discord.js` (`EmbedBuilder.from(...)`)、`discord.py` (`discord.Embed.from_dict(...)`)。
- **官方字符限制校验**：`title <= 256`、`description <= 4096`、`field.name <= 256`、`field.value <= 1024`、`footer <= 2048`、`total <= 6000`、`fields <= 25`。

## 5. 用户体验关键打磨要点
- **一键常用色板 + 色值显示**：内置 Discord 经典 Blurple (`#5865F2`)、绿、黄、红、青 5 个色块一键点选，并同步展示 HEX 码。
- **缩略图与大图实时排版预览**：填入图片链接即可看到右侧缩略图或底部 Banner 实际比例。
- **动态字段编辑器双语化与清空/重置按钮**：支持快速清空重建全新公告或一键还原示例。

## 6. 合规域归属与业务桥接策略
- 归属 `compliant`（纯社群富文本开发辅助工具）。
- 下方桥接“海外云服务器（托管 Discord Bot）与开发 API 工具”。

## 7. 明确非目标与验收清单
- **非目标**：不托管并在线定时发送 Webhook 消息、不支持读取他人服务器真实频道配置。
- **验收要点**：修改任意表单字段预览实时联动；添加字段同步更新 JSON 与 `6000` 字数计数器；4 种格式切换导出语法完整有效。
