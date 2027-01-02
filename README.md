# Virtual Shop (`virtual_shop`)

围绕第一性原理构建的虚拟商品 AI 选品聚合与轻履约路由系统，配套独立隔离的实用工具区（`tools/`）。

- 最高工程与 AI 协作准则：[`AGENTS.md`](./AGENTS.md)
- 产品本质、商业闭环与四层业务蓝图：[`BLUEPRINT.md`](./BLUEPRINT.md)
- 四积木模块化采购与白标履约架构指南：[`fulfillment/ARCHITECTURE.md`](./fulfillment/ARCHITECTURE.md)
- 上游货源与承接渠道实证清单：[`supply/UPSTREAM_SOURCES.md`](./supply/UPSTREAM_SOURCES.md)
- 双平台（链动小铺 / 16688）货源排名、审核与运营实证手册：[`channels/PLATFORM_OPERATIONS_PLAYBOOK.md`](./channels/PLATFORM_OPERATIONS_PLAYBOOK.md)
- 高频脆弱服务底层原理与开源验活哨兵手册：[`supply/FRAGILE_SERVICES_LIVENESS_MAP.md`](./supply/FRAGILE_SERVICES_LIVENESS_MAP.md)
- 可稳健代理绿灯选品清单与开源验活指南：[`supply/GREENLIGHT_PROXY_CATALOG.md`](./supply/GREENLIGHT_PROXY_CATALOG.md)
- 高价值虚拟商品零信任动手自验实战手册：[`supply/SELF_VERIFICATION_LABS.md`](./supply/SELF_VERIFICATION_LABS.md)
- 科技羊毛、免费 AI 额度与行业情报站收藏总表：[`supply/INTELLIGENCE_SITES_DIRECTORY.md`](./supply/INTELLIGENCE_SITES_DIRECTORY.md)
- 全球公用引流工具矩阵百科与选品思路库：[`tools/TRAFFIC_TOOLS_CATALOG.md`](./tools/TRAFFIC_TOOLS_CATALOG.md)

---

## 一、仓库目录架构

```text
virtual_shop/
├── AGENTS.md                   # 全局最高工程约束与变更自检清单
├── BLUEPRINT.md                # 产品第一性原理与四层业务架构蓝图
├── README.md                   # 本文件：目录边界、依赖方向、配置与切换指引
├── settings.py                 # 纯代码总配置（改后重启对应脚本即生效：货源清单/货源广场定时参数/前台独立发布策略）
├── run_sync.py                 # 脚本 1：上游货源 + 16688/链动小铺货源广场多轨定时拉取、异常感知、日志复盘与对比文档生成
├── run_ldxp.py                 # 脚本 3：链动小铺专用交互登录与手动单次拉取（定时同步已纳入 run_sync.py）
├── run_16688.py                # 脚本 4：16688 卡网专用交互登录、检活与手动单次拉取（定时同步已纳入 run_sync.py）
├── run_web.py                  # 脚本 2：启动公开普通展示前台 (8888) 与本机工作台/源监控 (8889)
├── config.example.json         # 可选本地密钥模板（如数据库账密 config.local.json，不入 git）
├── pytest.ini                  # 测试配置（pythonpath = .）
├── requirements.txt            # 运行与测试依赖
│
├── core/                       # 零业务偏好的共享基础设施底座
│   ├── paths.py                # 路径单一真源与跨平台路径解析
│   ├── runtime_io.py           # 原子写盘、有界 JSONL、提示词热缓存、无盘测试保护
│   ├── process_context.py      # 进程角色标识（用于多进程统计/日志物理隔离）
│   ├── logging_utils.py        # Windows 安全滚动日志、异常脱敏、VIRTUAL_SHOP_LOG_DIR='-' 禁盘
│   ├── config_loader.py        # 配置与按平台独立代理地址加载器（合并 settings.py 与可选本地密钥）
│   ├── http_contract.py        # 纯 HTTP 响应/挑战契约与解码工具（零网络、零重依赖，全仓 SSOT）
│   ├── human_http.py           # 统一对外拟人化 HTTP 底座（HTTP/2 长连接池、单真源 Cookie、按域+出口跨进程冷却、只读缓存）
│   └── ai/                     # 通用 AI 能力底座
│       ├── __init__.py         # 轻量懒加载门面（generate_content / call_llm_json 等）
│       ├── model_api.py        # 多模型权重路由、单 Key 429/连续失败熔断、图片压缩编码
│       ├── json_parser.py      # 强容错结构化 JSON 提取（剥离思考标签/围栏/注释）
│       ├── llm_gateway.py      # 提示词渲染 + Schema 校验自愈重试网关
│       ├── usage_tracker.py    # 按进程角色无锁分片统计
│       └── antigravity_client.py
│
├── supply/                     # Layer 1: 供给采集、异动追踪与事实归一化层
│   └── UPSTREAM_SOURCES.md     # 上游货源与售卖承接渠道全景清单（实证知识库）
├── catalog/                    # Layer 2: 标准选品、加价防超卖与双闭环发布层
├── gateway/                    # Layer 3: 公开意图承接与转化网关层（前端展示 + SEO/JSON-LD + 外跳统计）
├── telemetry/                  # Layer 4: 按日浏览与外跳转化统计层（MongoDB telemetry_daily）
├── workbench/                  # 本地内部运营工作台（仅限本机 127.0.0.1:8889：比价/代码生成/毛利巡检/告警）
├── fulfillment/                # 积木 2 & 3：高熵提货凭证网关（/get、/manage）与纯粹多源聚合采购引擎（adapters/）
│   └── ARCHITECTURE.md         # 四积木彻底解耦架构规范、接入/退场执行手册与标杆协议验收清单
├── channels/                   # 双平台（16688 / 链动小铺）统一货架运维底座（建品/改价/急停下架/自动补码/代理开关）
│   └── PLATFORM_OPERATIONS_PLAYBOOK.md # 双平台搜索排序底层公式（含链动 sort 顶格技巧）、审核红线与运营实证手册
├── prompts/                    # 全仓 LLM 提示词模板单一真源（严禁硬编码在业务代码里）
│
├── tools/                      # 独立实用工具区（与主商店进程及重依赖物理隔离）
│   ├── TRAFFIC_TOOLS_CATALOG.md # 全球+中文 150 个公用引流工具全景百科与落地路线图
│   ├── _browser_lock.py        # 跨线程/跨进程可重入 user_data_dir 文件锁
│   ├── web_tools/              # 可拔插公用在线工具箱（支持目录热插拔、配置启停、双合规域隔离）
│   │   ├── app.py / cli.py / registry.py / schema.py
│   │   └── plugins/<slug>/     # 单个工具独立目录（plugin.json + view.html + 可选 assets/）
│   ├── google_login/           # Google 账号安全验证工具（独立运行，ai.easyeverything.cn）
│   │   ├── static/index.html   # 前端验证页（保持原样）
│   │   ├── tunnel/frpc.example.toml
│   │   └── web_server.py / login.py / key_store.py / proxy_manager.py / ops_stats.py / totp.py
│   └── google_qr_sms/          # Google 账号登录登记、进度查询与后台短链/短信处理模块（独立运行，gemini.easyeverything.cn）
│       ├── static/index.html   # 双 Tab 页面（账号登记[含选填联系 QQ] + 查询进度）
│       ├── tunnel/frpc.example.toml
│       └── web_server.py / key_store.py / parser.py / extractor.py / profile_sms.py / textverified_sender.py / run.py
│
└── tests/
    ├── test_ai_foundation.py   # 通用 AI 底座与基础设施单测
    └── test_google_login.py    # tools/google_login 离线回归单测
```

---

## 二、依赖方向与“后续加新东西放哪”铁律

1. **`core/` 保持绝对中立，禁止反向依赖**：
   - `core/`（含 `core/ai/`）**严禁**导入 `supply/`、`catalog/`、`gateway/`、`telemetry/`、`workbench/` 或 `tools/`。
2. **主业务四层与履约层保持单向依赖，严禁混入 `tools/` 或 `workbench/`**：
   - 依赖方向严格单向：`supply` $\rightarrow$ `catalog` $\rightarrow$ `gateway`（`gateway` 可写 `telemetry`；下层可调用 `core/`，绝不逆向污染上层）；
   - `fulfillment/` 作为纯粹的提货凭证与多源聚合采购底座（详见 [`fulfillment/ARCHITECTURE.md`](./fulfillment/ARCHITECTURE.md)），可单向依赖 `core/` 与 `catalog/`，**严禁反向导入 `tools/`、`workbench/` 或塞入具体商品的外部核销逻辑**；
   - `channels/` 作为渠道卖货货架运维外设层，可单向依赖 `core/` 并只读复用 `supply/` 的登录凭证与传输 helper，严禁逆向污染 `supply/`；
   - `supply`/`catalog`/`gateway`/`telemetry` **严禁**反向导入 `workbench/`、`channels/` 或 `tools/`；`workbench/` 仅在本地 `127.0.0.1` 启动，用于运营查价、看告警与生成配置。
3. **新增独立小工具与白标服务壳统一放 `tools/<tool_name>/`**：
   - 以后每新增一个独立工具（如 2FA 取码器、IP 纯净度检测、某平台核验工具）或**独立无状态白标服务壳（积木 4）**，均在 `tools/` 下建独立子包与独立启动入口，必要时复用 `core/` 或 `tools/_browser_lock.py`；白标服务壳与 `fulfillment/` 零代码依赖（仅靠交付卡片带参链接串联），可随时独立启停与删除。
4. **LLM 提示词统一放 `prompts/`**：
   - 所有提示词模板集中放入 `prompts/*.md`，通过 `core.ai.render_prompt_template` 与 `core.ai.call_llm_json` 调用。

---

## 三、本地配置与测试运行

1. **准备配置**：复制 `config.example.json` 为 `config.local.json`（已被 `.gitignore` 忽略），填入实际 `local_api_key` 或 `cloud_ai` 配置。
2. **安装依赖**：
   ```bash
   pip install -r requirements.txt
   ```
3. **运行全量测试（建议无盘模式，零日志落盘副作用）**：
   ```bash
   # PowerShell
   $env:VIRTUAL_SHOP_LOG_DIR="-"; python -m pytest -q
   ```

---

## 四、外网工具服务共享架构与隔离框架（`google_login` / `google_qr_sms`）

这类基于本机真实浏览器与内网穿透对外提供服务的小工具采用**统一三段式架构**（代码复用同一套登录、代理与 WebSocket 交互底座，运行期全链路物理隔离）：

```text
本机独立 Python 服务 (127.0.0.1:<localPort>)
        │
        ▼  独立 frpc 进程（TLS + Token 连云端 Debian frps:7000）
云端回环映射端口 (127.0.0.1:<remotePort>)
        │
        ▼  云端 Debian Nginx（/etc/nginx/sites-available/<域名>.conf 软链至 sites-enabled/ + Certbot 自动签发 HTTPS）
公网 HTTPS 访问入口（WebSocket 升级与真实 IP 头透传）
```

| 服务模块 | 公网域名 | 端口映射 | 独立台账与前缀 | 独立日志 | 独立浏览器目录 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `tools/google_login` | `ai.easyeverything.cn` | `8088 -> 18088` | `logs/google_verify_audit.db` (`GV-`) | `google_login*.log` | `W:\temp\google_accounts` |
| `tools/google_qr_sms` | `gemini.easyeverything.cn` | `8089 -> 18089` | `logs/google_checkin_audit.db` (`GM-`) | `google_checkin*.log` | `W:\temp\google_checkin_accounts` |

**后续新增同类独立站点的极简扩展四步**：
1. 在 `tools/` 下新建独立子包，复用登录/代理/WS 底座，单独指定端口、SQLite、密钥前缀、日志与浏览器会话目录；
2. 配独立的 `tunnel/frpc.toml`（唯一 `proxies.name` + 独立本地/远端端口）；
3. 域名解析到云服务器后，在 `/etc/nginx/sites-available/` 新增独立站点配置（不引用其他站点变量，保留 WebSocket 与真实 IP 头）并软链至 `sites-enabled/`，用 Certbot 签发 HTTPS；
4. 各自独立进程启停，互不干扰。

### 附：`tools/google_login` 平滑停机切换指南（准备下线旧仓库副本时再执行）

目前旧仓库 `ai_content_pipeline` 下如仍有在线运行的 `web_server.py`，本仓库迁入代码已完整解耦并保留 `static/index.html` 原样，**未改动也不会中断现有线上服务**。当你准备正式切换到 `virtual_shop` 运行时，按以下 4 步无缝迁移：

1. **同步二进制与本地隧道配置**（这两个文件不进 git）：
   - 将原 `google_login/tunnel/frpc.exe` 与 `google_login/tunnel/frpc.toml` 复制到 `tools/google_login/tunnel/`（或参考 `frpc.example.toml` 填写 token）。
2. **迁移运行期台账与会话状态**（避免丢失已售未用密钥与登录态）：
   - 复制原 `logs/google_verify_audit.db`（及需要保留的 `logs/google_login_audit.log`）到 `virtual_shop/logs/`；
   - 按原 `DEFAULT_PROFILE_BASE_DIR`（`W:\temp\google_accounts`）配置即可直接沿用原账号会话，若存在旧 `browser_sessions/google_accounts` 可一并迁入 `virtual_shop/browser_sessions/`。
3. **停旧启新（选无任务时段操作）**：
   - 确认无活跃核验任务后停止原 `ai_content_pipeline/google_login/web_server.py` 进程；
   - 在 `virtual_shop` 根目录启动新服务：
     ```bash
     python tools/google_login/web_server.py
     ```
4. **验收后再清理旧目录**：
   - 访问公网地址及 `tools/google_login/ops_stats.py` 确认密钥台账、WebSocket 与隧道连通正常后，再归档或清理原 `ai_content_pipeline/google_login`。

---

## 五、可拔插在线工具箱 (`tools/web_tools`) 使用与增删指南

每个网页工具独立存放在 `tools/web_tools/plugins/<slug>/`（含 `plugin.json` + `view.html` + `SPEC.md`），支持**统一总台导航跳转**、**热插拔**与**双合规域物理隔离**。详细架构、插件默认规矩与各工具设计定稿见 [`tools/web_tools/README.md`](./tools/web_tools/README.md)；域名部署、搜索引擎收录提交与冷启动获客实操见 [`tools/web_tools/LAUNCH_AND_GROWTH.md`](./tools/web_tools/LAUNCH_AND_GROWTH.md)。

```powershell
# 一键启动工具总台并自动打开浏览器（http://127.0.0.1:8890）
python -m tools.web_tools serve --open

# 或直接启动（等价于 serve）
python -m tools.web_tools

# 查看全部已发现工具与启停状态
python -m tools.web_tools.cli list

# 按合规域物理隔离分别部署在不同端口/域名
python -m tools.web_tools.cli serve --port 8891 --zone compliant
python -m tools.web_tools.cli serve --port 8892 --zone isolated_grey

# 随时启停（写入 config.local.json，无需重启即时生效）
python -m tools.web_tools.cli disable fps-sensitivity
python -m tools.web_tools.cli enable fps-sensitivity

# 一键生成新工具脚手架（含 plugin.json + view.html + SPEC.md）/ 安全卸载删除
python -m tools.web_tools.cli scaffold my-new-tool --zone compliant
python -m tools.web_tools.cli uninstall my-new-tool --purge
```
