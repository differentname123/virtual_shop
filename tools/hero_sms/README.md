# Hero-SMS 一次性短信验证码自助服务模块 (`tools/hero_sms`)

从第一性原理出发的极简自助接码模块：**买家只关心“能不能顺利收到验证码”，不需要懂国家；选哪条高成功率线路是站长的核心价值。**

全链路只保留 **3 个动作**（领号、查码、换号），用最朴素、最可靠的机制代替复杂边界判断：
- 退号冷却直接设 **125 秒**（Hero-SMS 官方硬限制 120 秒 + 5 秒安全缓冲），自然避开时钟偏差；
- 一切状态裁决（是否来码、是否超时关闭、退号被拒怎么办）全部统一问一次上游查码接口，绝不自己猜；
- 按站长排定的高成功率国家清单自动择优出号，缺号/超封顶价自动顺延下一条，换号自动切到下一条独立国家。

独立部署在 `tools/hero_sms/` 下，默认监听 `127.0.0.1:8090`（数据落盘 `logs/hero_sms.db`）。

---

## 一、极简分层架构（低耦合、高内聚）

```text
static/index.html  (纯买家单页，零 CDN / 零外链，自动展示匹配的归属国家与纯号码)
        │
        ▼  3 个 HTTP 接口：acquire / poll / swap
  web_server.py    (薄 FastAPI 壳：托管页面 + 转发 3 个接口 + 退出释放连接)
        │
        ▼
   service.py      (唯一业务编排：择优路由、串行防重、125 秒缓冲、统一查码裁决)
     ├──▶ client.py (纯 Hero-SMS 协议边界：不碰卡密、数据库与业务策略)
     ├──▶ store.py  (纯 SQLite 状态库：卡密与激活记录原子持久化)
     └──▶ config.py (纯配置与优选线路列表：不碰网络与数据库)

     cli.py        (站长运维入口：一键看实时成功率/价格榜、查余额、批量发卡、查账、启服务)
```

---

## 二、三步快速上手

### 第 1 步：填写本地配置文件
复制 [config.example.json](./config.example.json) 为 `tools/hero_sms/config.local.json`（已全局 `.gitignore`），填入 Hero-SMS 的 `api_key`（或通过环境变量 `HERO_SMS_API_KEY` 注入），按你的判断调整 `routes` 的国家顺序和每条线路的 `max_price`。

### 第 2 步：看实时行情 & 批量发卡
```powershell
# 查看当前服务及自动优选线路顺序
python -m tools.hero_sms.cli plans

# 一键拉取 Hero-SMS 实时送达率 + 最低价 + 参考库存排行（帮站长决定把哪国排第一）
python -m tools.hero_sms.cli rank --service go

# 查询 Hero-SMS 账户余额
python -m tools.hero_sms.cli balance

# 生成 10 张 Google 一次性验证码卡密（默认就是 google 服务，可直接粘贴进自动发卡平台）
python -m tools.hero_sms.cli gen --count 10 --note "第一批"

# 查看卡密状态与成功收码总成本
python -m tools.hero_sms.cli list
```

> 无需 API Key 即可查询官方国家 ID：`python -m tools.hero_sms.cli countries --query poland`

### 第 3 步：启动买家接码网站
```powershell
python -m tools.hero_sms.cli serve
```
启动后本地访问 `http://127.0.0.1:8090`（支持 `?code=HS-XXXX-XXXX-XXXX` 直达链接）。公网映射参考 [tunnel/frpc.example.toml](./tunnel/frpc.example.toml)。

---

## 三、相关文档
- [HERO_SMS_API.md](./HERO_SMS_API.md)：Hero-SMS 官方 OpenAPI 3.2.0 实证协议速查与已核验国家 ID 表。
