# 可拔插公用网页工具箱（`tools/web_tools`）架构与规范文档

本目录是 `virtual_shop` 的独立在线公用工具子系统：面向全球及中文用户提供免登录、零广告、纯浏览器本地计算的高频实用工具，通过独立总启动台入口实现一站式导航、一键跳转与模块化热插拔维护。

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
- **总启动台首页 (`/`)**：按场景板块分组展示全部工具，点击任意场景标签过滤、搜索框实时过滤或直接点击卡片进入具体工具。
- **全局工具快速切换器（`Ctrl+K` / `Cmd+K`）**：任意工具页顶部导航栏均内置下拉跳转面板，支持名称与标签过滤，点击直达另一工具；页面底部配有“搭配使用 · 相关工具”直达卡片。
- **独立工具落地页 (`/t/{slug}`)**：支持 `?lang=zh` / `?lang=en`（切换语种保留现有查询参数）、面包屑返回所属板块、原生结构化 SEO (`SoftwareApplication` + `FAQPage` JSON-LD)。

---

## 二、目录结构与分层隔离边界

```text
tools/web_tools/
├── __init__.py          # 对外门面（导出 ToolRegistry / create_app）
├── __main__.py          # python -m tools.web_tools 默认入口
├── schema.py            # Pydantic 清单契约（slug 正则、href 白名单、ToolManifest）
├── registry.py          # 自动扫描 plugins/、mtime 热重载、分组/协同排序、脚手架与卸载
├── app.py               # 独立 FastAPI Web 服务（与 gateway/、core/ 严格解耦）
├── cli.py               # list / enable / disable / scaffold / uninstall / serve
├── static/              # app.css + common.js（<head> 同步加载 window.WT）
├── templates/           # base.html / index.html / tool.html / error.html
└── plugins/<slug>/      # 单个独立工具插件目录
```

- **单向依赖红线**：`gateway/` 与 `catalog/` 绝不导入 `tools/`；`core/` 不得包含任何工具专用逻辑，仅复用配置加载与原子写文件能力。
- **双合规域物理隔离**：`compliant`（公开高信用工具，如时间戳、灵敏度、显存、压图、文本清洗、Embed）与 `isolated_grey`（2FA 取码、免税州地址、AI 计费比价、代理分流规则）通过 `--zone` 进程参数物理隔离部署。

---

## 三、单工具插件 3 文件标准（`plugins/<slug>/`）

| 文件 | 作用 | 核心约束 |
| --- | --- | --- |
| `plugin.json` | 声明元信息、分组、SEO 与合规域 | `slug` 须与目录名一致；含中英字段与 `compliance_zone` |
| `view.html` | 纯前端交互面板与 `<script>` | 零数据上传服务器；依赖 `window.WT` 适配双语与复制反馈 |
| `SPEC.md` | 固定不变的工具定义书 | 明确工具目的、目标用户、设计不变量、计算口径、UX 打磨要点与非目标 |

使用脚手架创建新工具时会自动生成这 3 个文件：

```powershell
python -m tools.web_tools.cli scaffold my-tool --zone compliant
```

---

## 四、用户体验与对外文案铁律

1. **前台零内部黑话**：严禁在卡片角标、页脚、分类或导购文案中暴露 `P0 蓝海`、`转化利器`、`ROI Core`、`zone=isolated_grey` 等运营/系统内部术语。
2. **严格双语零泄漏**：切换到 `?lang=en` 时，包括 `<select><option>`、`placeholder`、输出代码块注释、单位（`/月` vs `/mo`）与错误提示在内，不得夹杂未翻译的中文。
3. **不打断用户操作**：后台每秒刷新的倒计时组件（如 `2fa-totp` 批量看板、`discord-timestamp` 相对时间）不得整块销毁重建 DOM，避免吞掉用户对“复制”按钮的点击。
4. **移动优先与无外网依赖**：`390px` 手机视口下不允许横向滚动条；核心功能 100% 离线/纯前端可运行。

---

## 五、已上线工具定义索引

| 所属场景板块 | Slug | 工具名称 | 合规域 | 定义文档 |
| --- | --- | --- | --- | --- |
| 社群与游戏工具 | `discord-timestamp` | Discord 动态本地时间戳生成器 | `compliant` | [SPEC.md](./plugins/discord-timestamp/SPEC.md) |
| 社群与游戏工具 | `fps-sensitivity` | 跨 FPS 游戏鼠标灵敏度 / `cm/360°` 转换器 | `compliant` | [SPEC.md](./plugins/fps-sensitivity/SPEC.md) |
| 社群与游戏工具 | `discord-embed` | Discord Embed 富文本卡片构建器 | `compliant` | [SPEC.md](./plugins/discord-embed/SPEC.md) |
| AI 算力与效率 | `llm-vram` | 本地大模型显存 (VRAM) 与显卡适配计算器 | `compliant` | [SPEC.md](./plugins/llm-vram/SPEC.md) |
| AI 算力与效率 | `ai-cost-calculator` | AI 包月会员 vs 按量 API 盈亏平衡计算器 | `isolated_grey` | [SPEC.md](./plugins/ai-cost-calculator/SPEC.md) |
| AI 算力与效率 | `ai-text-cleaner` | AI 文本隐形零宽字符 & 格式清洗器 | `compliant` | [SPEC.md](./plugins/ai-text-cleaner/SPEC.md) |
| 账号配置与安全 | `2fa-totp` | 2FA 双重验证纯本地取码台（单条 + 批量看板） | `isolated_grey` | [SPEC.md](./plugins/2fa-totp/SPEC.md) |
| 账号配置与安全 | `us-address-generator` | 美国免税州账单地址 & 注册资料生成器 | `isolated_grey` | [SPEC.md](./plugins/us-address-generator/SPEC.md) |
| 账号配置与安全 | `ai-proxy-rules` | Clash / 小火箭 AI 防封分流规则生成器 | `isolated_grey` | [SPEC.md](./plugins/ai-proxy-rules/SPEC.md) |
| 图片与文件处理 | `image-compress-kb` | 图片精准压缩至指定 KB 工具 | `compliant` | [SPEC.md](./plugins/image-compress-kb/SPEC.md) |
