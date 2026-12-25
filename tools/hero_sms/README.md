# Hero-SMS 一次性短信验证码自助服务模块 (`tools/hero_sms`)

面向发卡/代收验证码场景的独立极简模块：**站长发卡密 → 买家输卡密自动取号 → 自动轮询收码 → 没收到满 2 分钟一键免费换号（上游原路退款）**。

遵循第一性原理与物理隔离原则，独立部署在 `tools/hero_sms/` 下，不侵入仓库其余模块，默认监听本地 `127.0.0.1:8090`（数据落盘 `logs/hero_sms.db`）。

---

## 一、极简分层架构（低耦合、高内聚）

每个文件只负责一件事，不替其他层操心：

```text
static/index.html  (纯买家单页，零 CDN / 零外链)
        │
        ▼  HTTP JSON
  web_server.py    (薄 FastAPI 壳：路由、单 IP 限流、退出释放连接)
        │
        ▼  4 个用例：acquire / poll / swap / release
   service.py      (唯一业务编排：单卡并发锁、价格封顶、先退后买、压哨来码抢救)
     ├──▶ client.py (纯 Hero-SMS 协议边界：不碰卡密、数据库与业务策略)
     ├──▶ store.py  (纯 SQLite 状态库：卡密与激活记录原子持久化)
     └──▶ config.py (纯配置与套餐模型：不碰网络与数据库)

     cli.py        (站长运维入口：查余额/送达率/报价、批量发卡、查账、启服务)
```

### 核心防亏本与可靠性不变量
1. **单卡单飞锁**：同一卡密连点或并发请求严格串行，且 `acquire` 幂等，绝不会连点买出两个号。
2. **硬价格上限（Fail-Closed）**：每个套餐强制配置 `max_price`（USD），上游临时涨价超限时直接拦截不下单。
3. **先确认退款再换新号**：换号前必须收到 Hero-SMS 的 `ACCESS_CANCEL` 确认才买下一个号；若取消瞬间恰好来码（`409 OTP_RECEIVED` / `NEW_OTP_RECEIVED`），自动抢救验证码并直接展示给买家。
4. **区号与本地号强制分离**：前端明确拆分 `国家区号`（如 `+48`、`+1`）与 `不含区号的纯号码` 并提供一键复制，杜绝把 `+1 1416...` 区号粘重导致 Google 拒收。
5. **瞬态故障隔离**：遇到上游网络超时、429 限流或 5xx 抖动只返回 503 提示重试，绝不误把活跃号码标为已取消。

---

## 二、三步快速上手

### 第 1 步：填写本地配置文件
复制 [config.example.json](./config.example.json) 为 `tools/hero_sms/config.local.json`（已全局 `.gitignore`，不会误提交），填入你在 Hero-SMS 后台获取的 `api_key`（也可通过环境变量 `HERO_SMS_API_KEY` 注入），按需增减 `plans` 里的国家与 `max_price`。

### 第 2 步：验证余额与批量发卡
在仓库根目录执行（使用包含 `fastapi` / `httpx` 的 Python 环境）：

```powershell
# 查看套餐配置
python -m tools.hero_sms.cli plans

# 查询 Hero-SMS 账户余额
python -m tools.hero_sms.cli balance

# 查询 Google(go) 实时送达率排行与分档库存报价
python -m tools.hero_sms.cli stats --service go
python -m tools.hero_sms.cli offers --service go --countries 15,117,39,36

# 生成 10 张「波兰 Google 接码」卡密（可直接粘贴进自动发卡平台上架）
python -m tools.hero_sms.cli gen --plan google_poland --count 10 --note "第一批测试"

# 查看卡密状态与实际已收码成本汇总
python -m tools.hero_sms.cli list
```

> 无需 API Key 即可查询官方国家 ID：`python -m tools.hero_sms.cli countries --query poland`

### 第 3 步：启动买家接码网站
```powershell
python -m tools.hero_sms.cli serve
```
启动后本地访问 `http://127.0.0.1:8090`（支持 `?code=HS-XXXX-XXXX-XXXX` 直达链接，买家发卡后点开即用）。

如需公网访问，可参考 [tunnel/frpc.example.toml](./tunnel/frpc.example.toml) 复制为 `frpc.toml`（已 `.gitignore`），将本地 `8090` 映射至公网反向代理即可。

---

## 三、相关文档
- [HERO_SMS_API.md](./HERO_SMS_API.md)：Hero-SMS 官方 OpenAPI 3.2.0 实证协议速查与已核验国家 ID 表。
