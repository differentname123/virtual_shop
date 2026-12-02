# 可拔插公用网页工具箱（`tools/web_tools`）架构与规范文档

本目录是 `virtual_shop` 的独立在线公用工具子系统：面向全球及中文用户提供**极简清爽、免登录、无广告、纯浏览器本地运行**的高频实用工具，借鉴了 `it-tools.tech`、`tool.lu` 与 `2fa.live` 的交互与视觉设计标准。

---

## 一、一键启动总台（Unified Launcher）

在仓库根目录执行以下命令即可启动总启动台（默认监听 `8890` 端口）：

```powershell
# 一键启动全量工具总台并自动打开浏览器
python -m tools.web_tools serve --open

# 或直接启动（等价于 python -m tools.web_tools.cli serve）
python -m tools.web_tools

# 按合规域物理隔离分别启动在不同端口/域名
python -m tools.web_tools.cli serve --port 8891 --zone compliant
python -m tools.web_tools.cli serve --port 8892 --zone isolated_grey
```

启动后即可使用：
- **左侧常驻目录 + 顶部快捷搜索 (`Ctrl+K`)**：任意页面随时切换工具（移动端自动收起为抽屉菜单）。
- **总览导航页 (`/`)**：柔和浅灰画布配纯白极简卡片（仅含图标、简短标题与一句概要），支持分板块快速筛选。
- **聚焦工具工作区 (`/t/{slug}`)**：限制在 `720px`（双栏工具为 `960px`）的居中纯白卡片中，保留充分留白，支持中英双语切换并完整保留查询参数。

---

## 二、目录结构与分层隔离边界

```text
tools/web_tools/
├── __init__.py          # 对外门面（导出 ToolRegistry / create_app）
├── __main__.py          # python -m tools.web_tools 默认入口
├── schema.py            # Pydantic 清单契约（slug 正则、href 白名单、layout、ToolManifest）
├── registry.py            # 自动扫描 plugins/、mtime 热重载、分组/协同排序、脚手架与卸载
├── app.py               # 独立 FastAPI Web 服务（与 gateway/、core/ 严格解耦）
├── cli.py               # list / enable / disable / scaffold / uninstall / serve
├── static/              # app.css + common.js（<head> 同步加载 window.WT）
├── templates/           # base.html / index.html / tool.html / error.html
└── plugins/<slug>/      # 单个独立工具插件目录
```

- **单向依赖红线**：`gateway/` 与 `catalog/` 绝不导入 `tools/`；`core/` 不得包含任何工具专用逻辑。
- **双合规域物理隔离**：`compliant`（公开通用工具）与 `isolated_grey`（多账号/防关联高敏工具）通过 `--zone` 进程参数物理隔离部署。

---

## 三、极简主义 UI 准则与插件 3 文件标准（`plugins/<slug>/`）

参考 `tool.lu`、`2fa.live` 与 `it-tools.tech`，所有工具交互设计强制遵守以下原则：
1. **首屏 4 控件原则**：首屏只露核心 80% 高频用到的 3~5 个输入，低频高级选项一律折叠进 `<details class="wt-advanced">` 或切换分段标签（`wt-seg`）。
2. **同行即复制模式**：多个输出项优先使用清爽单行 `.wt-kv-row`（`标签 | 等宽数值 | 复制`），不堆叠花哨的指标卡片墙。
3. **居中窄幅留白**：默认使用 `layout: "compact"`（`max-width: 720px`），除纯双栏预览构建器外严禁拉满全屏宽度。
4. **严格双语与零内部黑话**：`?lang=en` 下严禁出现中文（含 `<option>`、`placeholder`、注释、单位）；禁止任何运维术语外泄至前端。

每个插件目录固定包含 3 个文件（脚手架 `python -m tools.web_tools.cli scaffold <slug>` 自动生成）：
- `plugin.json`：声明清单、短标题、`icon`、`group`、`layout`、SEO 与合规域
- `view.html`：纯前端局部视图与交互 `<script>`
- `SPEC.md`：固定工具定位、用户场景、设计不变量、计算公式、UX 打磨要点与非目标的规范书

---

> 同行网站深度对标调研矩阵与功能取舍论证详见：[PEER_BENCHMARK.md](./PEER_BENCHMARK.md)  
> 全量同行工具清点、按功能合并对比表及未实现项精确归因详见：[PEER_FULL_INVENTORY_REPORT.md](./PEER_FULL_INVENTORY_REPORT.md)

## 四、已上线工具定义索引（共 24 款，分 6 大场景板块）

| 所属场景板块 | Slug | 工具名称 | 合规域 | 定义文档 |
| --- | --- | --- | --- | --- |
| 时间、正则与运维 | `discord-timestamp` | 时间戳与时区转换 | `compliant` | [SPEC.md](./plugins/discord-timestamp/SPEC.md) |
| 时间、正则与运维 | `crontab-tool` | Crontab 解析与调度 | `compliant` | [SPEC.md](./plugins/crontab-tool/SPEC.md) |
| 时间、正则与运维 | `regex-tester` | 正则表达式测试与替换 | `compliant` | [SPEC.md](./plugins/regex-tester/SPEC.md) |
| 时间、正则与运维 | `base-converter` | 高精度进制转换 | `compliant` | [SPEC.md](./plugins/base-converter/SPEC.md) |
| 账号配置与安全 | `2fa-totp` | 2FA 双重验证取码 | `isolated_grey` | [SPEC.md](./plugins/2fa-totp/SPEC.md) |
| 账号配置与安全 | `password-generator` | 强密码与随机密钥 | `compliant` | [SPEC.md](./plugins/password-generator/SPEC.md) |
| 账号配置与安全 | `us-address-generator` | 美国免税州地址 | `isolated_grey` | [SPEC.md](./plugins/us-address-generator/SPEC.md) |
| 账号配置与安全 | `ai-proxy-rules` | AI 代理分流规则 | `isolated_grey` | [SPEC.md](./plugins/ai-proxy-rules/SPEC.md) |
| 开发与编码 | `json-formatter` | JSON 格式化与校验 | `compliant` | [SPEC.md](./plugins/json-formatter/SPEC.md) |
| 开发与编码 | `base64-url-codec` | Base64 / URL 编解码 | `compliant` | [SPEC.md](./plugins/base64-url-codec/SPEC.md) |
| 开发与编码 | `hash-text` | 文本哈希计算 | `compliant` | [SPEC.md](./plugins/hash-text/SPEC.md) |
| 开发与编码 | `uuid-generator` | UUID v4 / v7 批量生成 | `compliant` | [SPEC.md](./plugins/uuid-generator/SPEC.md) |
| 开发与编码 | `jwt-decoder` | JWT 令牌解码 | `compliant` | [SPEC.md](./plugins/jwt-decoder/SPEC.md) |
| 文本、链接与对比 | `url-parser` | URL 拆解与参数编辑 | `compliant` | [SPEC.md](./plugins/url-parser/SPEC.md) |
| 文本、链接与对比 | `text-diff` | 文本与 JSON 差异对比 | `compliant` | [SPEC.md](./plugins/text-diff/SPEC.md) |
| 文本、链接与对比 | `text-case-stats` | 字数统计与命名转换 | `compliant` | [SPEC.md](./plugins/text-case-stats/SPEC.md) |
| 图片与色彩 | `image-compress-kb` | 图片压缩到指定 KB | `compliant` | [SPEC.md](./plugins/image-compress-kb/SPEC.md) |
| 图片与色彩 | `qr-code` | 二维码与 WiFi 生成 | `compliant` | [SPEC.md](./plugins/qr-code/SPEC.md) |
| 图片与色彩 | `color-converter` | 颜色互转与对比度 | `compliant` | [SPEC.md](./plugins/color-converter/SPEC.md) |
| AI 与社群工具 | `llm-vram` | 大模型显存估算 | `compliant` | [SPEC.md](./plugins/llm-vram/SPEC.md) |
| AI 与社群工具 | `ai-cost-calculator` | AI 费用对比计算器 | `isolated_grey` | [SPEC.md](./plugins/ai-cost-calculator/SPEC.md) |
| AI 与社群工具 | `ai-text-cleaner` | AI 文本隐形字符清洗 | `compliant` | [SPEC.md](./plugins/ai-text-cleaner/SPEC.md) |
| AI 与社群工具 | `fps-sensitivity` | FPS 灵敏度换算 | `compliant` | [SPEC.md](./plugins/fps-sensitivity/SPEC.md) |
| AI 与社群工具 | `discord-embed` | Discord 卡片构建器 | `compliant` | [SPEC.md](./plugins/discord-embed/SPEC.md) |
