# Virtual Shop (`virtual_shop`)

围绕第一性原理构建的虚拟商品 AI 选品聚合与轻履约路由系统，配套独立隔离的实用工具区（`tools/`）。

- 最高工程与 AI 协作准则：[`AGENTS.md`](./AGENTS.md)
- 产品本质、商业闭环与四层业务蓝图：[`BLUEPRINT.md`](./BLUEPRINT.md)
- 上游货源与承接渠道实证清单：[`supply/UPSTREAM_SOURCES.md`](./supply/UPSTREAM_SOURCES.md)
- 全球公用引流工具矩阵百科与选品思路库：[`tools/TRAFFIC_TOOLS_CATALOG.md`](./tools/TRAFFIC_TOOLS_CATALOG.md)

---

## 一、仓库目录架构

```text
virtual_shop/
├── AGENTS.md                   # 全局最高工程约束与变更自检清单
├── BLUEPRINT.md                # 产品第一性原理与四层业务架构蓝图
├── README.md                   # 本文件：目录边界、依赖方向、配置与切换指引
├── config.example.json         # 配置模板（复制为 config.local.json 填真实密钥，不入 git）
├── pytest.ini                  # 测试配置（pythonpath = .）
├── requirements.txt            # 运行与测试依赖
│
├── core/                       # 零业务偏好的共享基础设施底座
│   ├── paths.py                # 路径单一真源与跨平台路径解析
│   ├── runtime_io.py           # 原子写盘、有界 JSONL、提示词热缓存、无盘测试保护
│   ├── process_context.py      # 进程角色标识（用于多进程统计/日志物理隔离）
│   ├── logging_utils.py        # Windows 安全滚动日志、异常脱敏、VIRTUAL_SHOP_LOG_DIR='-' 禁盘
│   ├── config_loader.py        # 配置与代理地址加载器（mtime+size 缓存）
│   └── ai/                     # 通用 AI 能力底座
│       ├── __init__.py         # 轻量懒加载门面（generate_content / call_llm_json 等）
│       ├── model_api.py        # 多模型权重路由、单 Key 429/连续失败熔断、图片压缩编码
│       ├── json_parser.py      # 强容错结构化 JSON 提取（剥离思考标签/围栏/注释）
│       ├── llm_gateway.py      # 提示词渲染 + Schema 校验自愈重试网关
│       ├── usage_tracker.py    # 按进程角色无锁分片统计
│       └── antigravity_client.py
│
├── supply/                     # Layer 1: 供给采集与事实归一化层（上游连接器 + AI 规格抽取）
│   └── UPSTREAM_SOURCES.md     # 上游货源与售卖承接渠道全景清单（实证知识库）
├── catalog/                    # Layer 2: 标准选品与智能路由层（Canonical Product + 全成本归一）
├── gateway/                    # Layer 3: 意图承接与转化网关层（前端展示 + SEO/JSON-LD + 外跳网关）
├── telemetry/                  # Layer 4: 单位经济与实证反馈层（点击/成交/毛利/售后闭环）
├── prompts/                    # 全仓 LLM 提示词模板单一真源（严禁硬编码在业务代码里）
│
├── tools/                      # 独立实用工具区（与主商店进程及重依赖物理隔离）
│   ├── TRAFFIC_TOOLS_CATALOG.md # 全球+中文 150 个公用引流工具全景百科与落地路线图
│   ├── _browser_lock.py        # 跨线程/跨进程可重入 user_data_dir 文件锁
│   └── google_login/           # Google 账号安全验证工具（独立运行）
│       ├── static/index.html   # 前端验证页（保持原样）
│       ├── tunnel/frpc.example.toml
│       └── web_server.py / login.py / key_store.py / proxy_manager.py / ops_stats.py / totp.py
│
└── tests/
    ├── test_ai_foundation.py   # 通用 AI 底座与基础设施单测
    └── test_google_login.py    # tools/google_login 离线回归单测
```

---

## 二、依赖方向与“后续加新东西放哪”铁律

1. **`core/` 保持绝对中立，禁止反向依赖**：
   - `core/`（含 `core/ai/`）**严禁**导入 `supply/`、`catalog/`、`gateway/`、`telemetry/` 或 `tools/`。
2. **主业务四层保持单向依赖，严禁混入 `tools/` 重依赖**：
   - 依赖方向严格单向：`supply` $\rightarrow$ `catalog` $\rightarrow$ `gateway` $\rightarrow$ `telemetry`（下层可调用 `core/`，绝不逆向污染上层）；
   - 主商店进程**严禁**导入 `tools/`（避免把浏览器、代理守护、内网穿透等重依赖带入轻量化主站点）。
3. **新增独立小工具统一放 `tools/<tool_name>/`**：
   - 以后每新增一个独立工具（如 2FA 取码器、IP 纯净度检测、某平台核验工具），均在 `tools/` 下建独立子包与独立启动入口，必要时复用 `core/` 或 `tools/_browser_lock.py`，互不耦合。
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

## 四、`tools/google_login` 平滑停机切换指南（准备下线旧仓库副本时再执行）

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
