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
- **总览导航页 (`/` 与 `/en`)**：柔和浅灰画布配纯白极简 4 列卡片（仅含图标、简短标题与一句概要），支持分板块快速筛选。
- **聚焦工具工作区 (`/t/{slug}` 与 `/en/t/{slug}`)**：限制在 `720px`（双栏工具为 `960px`）的居中纯白卡片中，保留充分留白，支持独立中/英 SEO 路径及 `?lang=en` 切换（并完整保留查询参数），底部附带精简结构化 FAQ 与同域相关工具推荐。
- **公网域名与搜索引擎验证（可选环境变量）**：支持通过 `VIRTUAL_SHOP_TOOLS_BASE_URL`（或反代 `X-Forwarded-*`）生成绝对 `canonical` / `sitemap.xml` / `llms.txt` 链接，并通过 `VIRTUAL_SHOP_GOOGLE_VERIFY`、`VIRTUAL_SHOP_BING_VERIFY`、`VIRTUAL_SHOP_BAIDU_VERIFY`（或 `config.local.json` 中 `web_tools.site_verification`）输出站长验证 Meta。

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

## 三、全局默认规矩与防踩坑约定（新增/调整工具必读）

> **致开发者与维护者**：凡新增工具（含 `scaffold`）或改写现有工具，必须遵守下列默认约定；系统底层（`schema.py` / `registry.py` / `app.py` / `base.html`）的对应默认行为也一并列明如下，避免后来人误改或重复造轮子。

### 3.1 界面精简、去噪与无虚构原则
1. **首屏 3~5 控件原则**：首屏只暴露 80% 高频用到的 3~5 个输入与主动作；低频高级选项一律收进 `<details class="wt-advanced">` 或用 `.wt-seg` 分段标签切换。
2. **同行即复制与窄幅居中**：默认使用 `layout: "compact"`（`max-width: 720px`）；仅分栏实时预览对比类工具（如 `discord-embed`、`text-diff`）允许 `"wide"`（`960px`）。多输出项优先采用 `.wt-kv-row`（`标签 | 等宽数值 | 复制`）。
3. **禁止无支撑引流与空装饰**：
   - 未在 `settings.py` / 独立商品库具备真实货源的工具，**严禁**配置 `bridge` 商城导流卡片（宁缺毋滥，防止空头跳转损失信任）；
   - 页面不展示 `badge` / `badge_en` 等无用小角标；未加载文件/数据时隐藏或明确禁用无响应按钮（如无图时不展示「重新压缩」）；
   - 工具页页脚面向访客只展示可信任隐私提示（不暴露 `sitemap.xml` 给普通用户）；禁用任何内部运营黑话。
4. **防用户误操作约定**：点击预设/模板按钮时，若用户输入区已有自定义文本（非空且非初始示例），**不得**粗暴清空覆盖用户内容；清空按钮与主要错误提示应清晰可控。

### 3.2 CSS、响应式与前端脚本约定
1. **CSS 变量红线**：样式表已定义 `--border`、`--accent`、`--surface`、`--muted` 等主题变量；**严禁**在插件内写未定义的 `--line`（请用 `var(--border)`）或 `--font-sans`（请用 `inherit`）。
2. **响应式网格与溢出防护**：
   - 长串编码/哈希/公式输出务必加 `.wt-wrap` 或 `min-width: 0; overflow-wrap: anywhere;`；行级代码对比用 `white-space: pre-wrap`；
   - `名称 = 值 + 删除` 四元素键值对请用 `.wt-param-row`（不要把 4 个元素塞进 3 列的 `.wt-kv-row`）；5 段/紧凑指标卡优先用 `.wt-cron-pills` / `.stat-grid`。
3. **双语零混杂与全局脚本 helpers（`static/common.js`）**：
   - 使用 `<head>` 同步挂载的 `window.WT`：`WT.t(zh, en)`、`WT.copyText(text, btn)`、`WT.toast(msg)`、`WT.escapeHtml(s)`、`WT.refreshI18n()`；动态创建 DOM 后需调用 `WT.refreshI18n()`。
   - **英文纯度铁律**：在 `/en`、`/en/t/{slug}` 与 `?lang=en` 下，所有可见文本、`<select><option>`、`placeholder`、货币符号（勿将中文示例换算 `¥` 硬编码到英文界面）、`seo.keywords_en`、站内搜索索引 `data-search` 均**严禁出现任何中文**（全页仅顶部语言切换按钮本身保留 `中文` 字样）。

### 3.3 系统默认行为与 SEO 内置机制（勿轻易破坏）
| 机制项 | 当前系统默认实现（代码真源） | 维护注意事项 |
| :--- | :--- | :--- |
| **双语规范路由** | `/`、`/t/{slug}` 为中文规范路径；`/en`、`/en/t/{slug}` 为英文规范路径；`?lang=en` 仅作兼容切换 | **严禁**再根据 `Accept-Language` 请求头自动切换 `/` 或 `/t/{slug}` 的语种，以免搜索引擎爬虫抓取错语言 |
| **过滤页防重复索引** | 首页无检索筛选参数时 `robots = index, follow`；带 `q` / `category` / `group` 过滤参数时自动输出 `noindex, follow` | 防止站内检索组合产生大量低质量稀疏收录页，集中整站权重给首页与 24 个工具正文页 |
| **Title 后缀截断保护** | `base.html` 中若 `page_title|length > 34`，`<title>` 直接输出 `page_title` 不再拼接 ` · {site_title}` | 编写 `seo.title` / `seo.title_en` 时请精简准确，避免在搜索结果摘要中被截断 |
| **两层 FAQ 与长尾速查** | 第一层 `seo.faq` 直接以可见 `<section class="tool-faq">` 渲染并生成 `FAQPage` JSON-LD；第二层 `seo.guides` 默认折叠于最底部 `<details class="tool-ref-drawer">` | **所见即所得铁律**：高频 2~3 条进可见 `faq`，丰富场景/支持规格/报错排查放底部折叠 `guides`（用户随时点开可查，不撑乱界面）；**严禁**对访客彻底隐藏塞词（防 Cloaking 惩罚），每语种 `keywords` 上限 12 个（推荐 6~10 个精准长尾词） |
| **关联推荐与合规隔离** | `list_related_plugins()` 上限 4 个，只取同板块/显式关联，且 **`compliant` 页绝不推荐 `isolated_grey` 工具**（哪怕 `zone="all"`） | 不得用无关工具硬凑满 4 个推荐位；新增偏高敏（账号/代理/风控相关）工具务必显式设 `compliance_zone: "isolated_grey"` |
| **商城与公网域安全门** | `store_base_url` 为空时顶部「精选商城」与页底 `bridge` **全部自动隐藏**；`public_base_url` 优先级：`VIRTUAL_SHOP_TOOLS_BASE_URL` > `config.local.json` > `X-Forwarded-*` | 仅允许 `http://`、`https://` 或 `/` 开头链接，严禁引入相对协议 `//` 或脚本协议 |
| **本地运行资源保护** | 哈希/压缩/二维码生成纯浏览器运行，如大文件哈希内置 200MB 防护、二维码下载后及时销毁临时 DOM 节点 | 涉及客户端大文件或 Blob URL 的工具，必须做体积上限保护与清理 |

### 3.4 插件 3 文件标准与改动前自检清单（`plugins/<slug>/`）
每个插件目录固定包含 3 个文件（脚手架 `python -m tools.web_tools.cli scaffold <slug>` 会自动预填完整默认 SEO 与合规模板）：
- `plugin.json`：声明清单（含 `slug`、短标题、`icon`、`group`、`layout`、`compliance_zone`、中英 `seo` 含纯英文 `keywords_en`、2~3 条高频 `faq` 与页底折叠 `guides` 速查，有真实货源支撑时才加 `bridge`）
- `view.html`：纯前端局部视图与交互 `<script>`
- `SPEC.md`：固定工具定位、用户场景、设计不变量、计算公式、UX 打磨要点与非目标的规范书

**上线/合入前自检 5 条**：
1. 运行 `$env:VIRTUAL_SHOP_LOG_DIR="-"; python -m pytest tests/test_web_tools.py -q` 全绿通过（无跳过）；
2. 用真实无头浏览器（Chrome/Playwright）同时在桌面 `1440×900` 与移动 `390×844` 下检查中文 `/t/<slug>` 与英文 `/en/t/<slug>` 零 JS 报错、零横向溢出；
3. 检查英文路径可见文字、下拉 `<option>`、`placeholder`、货币/单位与 `<meta keywords>` 无任何中文混入；
4. 检查预设/重置/清空/复制反馈按钮全部真实可用（若支持 URL 参数直达，同步写入 `SPEC.md` 与 FAQ）；
5. 若涉及正式上线或流量运维配置，对照执行 [**《工具箱上线、收录与流量获取实操手册》**](./LAUNCH_AND_GROWTH.md)。

---

> 决策者与运营向完整上线绑域名及获客实操文档见：[**`LAUNCH_AND_GROWTH.md`**](./LAUNCH_AND_GROWTH.md)  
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
