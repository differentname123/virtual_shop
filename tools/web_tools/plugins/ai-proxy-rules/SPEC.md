# `ai-proxy-rules` · Clash / 小火箭 AI 防封分流规则生成器

> 合规域：`isolated_grey` | 所属板块：`账号配置与安全` | 代码入口：[view.html](./view.html) | 清单：[plugin.json](./plugin.json)

## 1. 工具定位与核心目的
帮用户一键生成**干净、结构正确、可直接粘贴或下载使用**的 Clash (Mihomo / Clash Verge Rev)、Shadowrocket（小火箭）及 Sing-box 分流规则片段，把 OpenAI / Claude / Gemini / Cursor 等敏感 AI 流量精确锁定在纯净出站策略组，避免混走机场杂乱机房节点触发风控降智或封号。

## 2. 目标用户与使用场景
- **典型用户**：自备原生/住宅节点并同时使用多款 AI 编程/对话客户端的用户。
- **高频场景**：刚买好纯净落地节点但不知如何写进 Clash YAML 或 Shadowrocket `[Rule]`；在无外网访问 GitHub/CDN 条件下需要离线自包含内联域名规则；排查为什么规则写了还是飘 IP。

## 3. 设计理念与不可妥协原则
- **规则顺序安全置顶**：所有生成片段均明确说明须置于 `GEOIP,CN` 与 `MATCH` 之前。
- **双模式兼容真实网络环境**：默认采用纯离线内联域名（`DOMAIN-SUFFIX`）模式，免去 GitHub Raw / CDN 被阻断时配置报加载失败的风险；同时可在折叠选项内按需切换为远程规则集（`RULE-SET`）。
- **出站验真闭环**：提供显式 `curl https://claude.ai/cdn-cgi/trace` 验证方法，让用户亲自验证 `loc=` 国家码。

## 4. 核心功能、算法口径与数据真源
- **支持 3 大客户端协议**：Clash/Mihomo YAML（`rule-providers` + `rules` / 内联 `DOMAIN-SUFFIX`）、Shadowrocket `.conf`、Sing-box JSON (`route.rules`)。
- **内置常用分流包**：OpenAI、Claude、Gemini、Cursor/Copilot、Netflix、TikTok；对用户自定义的策略组名称剥离换行与分隔符防止配置语法注入。

## 5. 用户体验关键打磨要点
- **一键“仅选 AI”与“全选”按钮**，外加勾选标签高亮边框，清晰分辨已启用服务。
- **一键下载配置文件**：除“复制片段”外，支持直接下载 `.yaml` / `.conf` / `.json`。
- **英文模式注释同步翻译**：英文页面不再在代码块注释里夹杂中文提示。

## 6. 合规域归属与业务桥接策略
- 归属 `isolated_grey`（涉及跨境代理客户端规则配置，与主域物理隔离）。
- 当前主站不提供代理 IP / VPS 货源，遵循“无对应支撑不加无用导流”原则保持纯净工具界面（仅当配置显式 `bridge_url` 时透出）。

## 7. 明确非目标与验收清单
- **非目标**：不内置、不分发任何代理服务器订阅节点、账号密码或测速延迟结果；不修改用户本地配置文件。
- **验收要点**：三种格式输出合法（Sing-box 必为合法 JSON）；远程与内联模式切换正确；EN 页面注释全部英文。
