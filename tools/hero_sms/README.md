# Hero-SMS 一次性短信验证码自助服务模块 (`tools/hero_sms`)

从第一性原理出发的极简自助接码模块：**买家只关心“能不能顺利收到验证码”，不需要懂国家；服务启动后每小时自动拉取 Hero-SMS 近 12 小时实时送达率与报价库存，按「高成功率分组 + 组内最低价优先」自动择优出号。**

- **自动排名规则**：同时拉取近 12 小时「成功数 <50」与「成功数 >=50」两档国家及实时报价库存 → 过滤无货和高于价格上限（如 `$0.30`）的国家 → 按 **10% 成功率分组**（`90%+` 第 1 组、`80%~90%` 第 2 组、`70%~80%` 第 3 组…）→ **同一组内按最低价从便宜到贵排序**，依次往下试。
- **极简 3 动作**：领号 → 查码 → 换号；2 分钟保护期仅留 2 秒微小缓冲（122 秒），状态一切以上游查码为准。
- **密钥隔离安全**：真实 API Key 只存在你本机的 `tools/hero_sms/config.local.json`（已被 `.gitignore` 屏蔽，绝不会上传 GitHub）或本机环境变量 `HERO_SMS_API_KEY`。

---

## 一、极简分层架构（低耦合、高内聚）

```text
static/index.html  (纯买家单页：3步进度条、实时监听心跳、2分钟安心保护进度条、纯号码一键复制)
        │
        ▼  3 个 HTTP 接口：acquire / poll / swap
  web_server.py    (薄 FastAPI 壳：托管页面 + 启停每小时排名刷新 + 释放连接)
        │
        ▼
   service.py      (唯一业务编排：择优路由、串行防重、2分钟缓冲、统一查码裁决)
     ├──▶ ranker.py (每小时自动刷新近 12h 分组低价优选顺序)
     ├──▶ client.py (纯 Hero-SMS 协议边界)
     ├──▶ store.py  (纯 SQLite 状态库，落盘 logs/hero_sms.db)
     └──▶ config.py (纯配置、价格封顶与静态兜底线路)

     cli.py        (站长运维入口：预览实时购号顺序、查余额、批量发卡、查账、启服务)
```

---

## 二、三步快速上手

### 第 1 步：在本机填入你的 API Key（不上传 GitHub）
复制 [config.example.json](./config.example.json) 为 `tools/hero_sms/config.local.json`（已写入 `.gitignore`），填入 Hero-SMS 后台的 `api_key`，按需修改 `max_price`（最高进货价，默认 `$0.30`）。

### 第 2 步：预览实时购号顺序 & 批量发卡
```powershell
# 查看当前服务配置与兜底线路
python -m tools.hero_sms.cli plans

# 预览当前实时购号顺位（近 12h · 10% 成功率分组 · 组内最低价优先）
python -m tools.hero_sms.cli rank

# 查询 Hero-SMS 账户余额
python -m tools.hero_sms.cli balance

# 生成 10 张 Google 一次性验证码卡密（加 --out auto 可同时导出可下载 .txt 文件）
python -m tools.hero_sms.cli gen --count 10 --note "第一批" --out auto

# 查看卡密状态与成功收码总成本
python -m tools.hero_sms.cli list

# 售后溯源：按卡密或手机号查完整时间线证据（可直接粘贴给 AI 分析）
python -m tools.hero_sms.cli trace HS-XXXX-XXXX-XXXX
```

### 第 3 步：直接运行脚本启动网站（无需记命令行）
在 IDE 中打开 [run.py](./run.py) 直接点击运行（或执行 `python tools/hero_sms/run.py`），会自动同时启动：
1. 买家自助接码网站（`http://127.0.0.1:8090`，支持 `?code=HS-XXXX-XXXX-XXXX` 直达）；
2. 后台每小时自动刷新近 12 小时国家优选分组排名。

公网部署二选一：
- **推荐（海外小云主机直跑，仅 ~17 MB 依赖）**：在独立 `venv` 仅安装 [requirements.txt](./requirements.txt)，配合 [deploy/hero-sms.service](./deploy/hero-sms.service) 与 [deploy/hero-sms.nginx.conf](./deploy/hero-sms.nginx.conf) 单进程常驻运行；
- **备选（本机运行 + 内网穿透）**：参考 [tunnel/frpc.example.toml](./tunnel/frpc.example.toml)。

---

## 三、相关文档
- [HERO_SMS_API.md](./HERO_SMS_API.md)：Hero-SMS 官方 OpenAPI 3.2.0 实证协议速查与已核验国家 ID 表。
