# 模块化采购与白标履约架构指南 (`fulfillment/ARCHITECTURE.md`)

> **文档定位**：本文件是 `virtual_shop` 履约采购体系的架构宪法与标准接入执行手册。所有新增商品接入、新上游采购协议开发、供货商切换与外挂白标服务壳建设，均须严格遵守本文件确立的**四积木彻底解耦边界**。  
> 顶层商业战略见 [`BLUEPRINT.md`](../BLUEPRINT.md)；全局工程红线见 [`AGENTS.md`](../AGENTS.md)；仓库总览与目录依赖见 [`README.md`](../README.md)；上游货源协议实证见 [`supply/UPSTREAM_SOURCES.md`](../supply/UPSTREAM_SOURCES.md)。

---

## 一、第一性原理：为什么必须「四积木彻底解耦」

1. **越简单才越可靠，依赖越少运维越轻**：任何把“前台展示、收款凭证、上游采购、第三方核销动作”串行揉进同一个大引擎的设计，都会让 1 个特殊商品的复杂度拖垮另外 90% 的普通商品。
2. **「买归买，用归用」**：
   - 大多数虚拟商品（成品号、会员兑换码、直充 CDK、代理裸卡密）在**买到交付物并交给买家**那一刻就彻底结束了；
   - 少数两段式商品（先买卡密，再去某个独立核销站提交短链/信息激活）的“使用/核销”环节，本质上是**另一个独立的服务问题**，绝不能污染“买货”与“提货”核心引擎。
3. **模块之间只认极简 I/O 契约，不关心内部实现**：每个模块只负责自己最朴素的一件事——明确输入什么、保证输出什么、隔离哪些故障域；未来增删商品、换供货商、上下线白标壳，全部做到局部变更、零连坐。

---

## 二、四块独立积木全景与职责边界

```mermaid
flowchart TB
    B1["积木 1：商品展示站（独立站 Storefront · gateway/）\n输入：访客流量\n职责：对外包装自有标准商品、建立信任与避坑说明\n输出：点击购买 -> 跳转指定收款平台商品页"]

    B2["积木 2：收款与提货凭证网关（channels/ + fulfillment/redeem.py + /get）\n输入：收款平台发出的高熵一次性提货卡密（RedeemKey）\n职责：按卡密查绑定商品 -> 单码原子锁防并发 -> 调积木3买货 -> 展示交付结果\n输出：1) 向积木3发采购请求  2) 展示卡密/账号 + 统一说明 + 可选跳转链接"]

    B3["积木 3：纯粹多源采购引擎（fulfillment/procurement.py + adapters/）\n输入：候选货源列表（源1/源2/源3）+ 理想上限价 max_cost + 幂等请求号\n职责：按序询价、超价拦截、源1未扣款失败自动切源2->源3、超时反查防双花\n输出：严格三态（成功[货+成本+单号] / 确凿未扣款失败[原因] / 超时待核查）"]

    B4["积木 4：独立白标服务壳（tools/<shell_name>/ · 完全可选外挂）\n输入：卡密（URL参数自动带入或手填）+ 业务参数（如验证短链）\n职责：0数据库、0登录、纯无状态代理转发上游核销API、彻底防上游引流\n输出：自家域名下的白标进度、结果、失败重提与换卡体验"]

    B1 -->|"用户跳往 16688 / 链动 付款"| B2
    B2 -->|"标准同步调用：(product_id, request_id)"| B3
    B3 -->|"返回严格三态采购结果"| B2
    B2 -.->|"零代码依赖！仅靠交付卡片里的跳转链接\n例：https://verify.yourdomain.com/?card={secret}"| B4
```

### 四块积木的精确边界与「绝不该知道的事」

| 积木 | 仓库归属 | 唯一职责 | 绝对不该知道的事（解耦红线） |
| :--- | :--- | :--- | :--- |
| **积木 1 · 展示站** | `gateway/`、`catalog/` | 呈现自有品牌标准商品，把成交意图导流至收款平台 | 不知道货从 A 站还是 B 站买、不知道底价、不知道卡密怎么核销 |
| **积木 2 · 提货网关** | `channels/`、`fulfillment/redeem.py`、`fulfillment/redeem_app.py` | 16688/链动收款发提货密；买家凭密原子锁提货、幂等回显、退款先废码防白嫖；按商品展示模板输出交付文本与可选工具跳转链接 | **不知道货源有几家、不知道上游 API 协议、不维护任何外部核销的异步队列或状态** |
| **积木 3 · 采购引擎** | `fulfillment/procurement.py`、`fulfillment/adapters/*` | 接收 `(product_id, request_id)`，按优先级遍历绑定货源（源 1 → 源 2 → 源 3 / 自有库存），核验币种与 `max_cost`，**买 1 件、先落账再返回**，严格三态防双花 | **不知道谁是买家、不知道提货卡密、不知道收款平台、不知道买回来的字符串拿去干嘛** |
| **积木 4 · 白标服务壳** | `tools/<shell_name>/`（完全独立子包） | 仅针对需要防上游引流或统一白标体验的两段式工具商品，提供纯无状态网页壳，接收卡密与业务信息并转发给上游核销 API | **完全不依赖积木 1/2/3！** 不知道卡密从哪买的（16688 采的、手动发的、A 站或 B 站买的统统可用）；0 数据库、0 用户登录 |

---

## 三、五条不可逾越的架构红线

1. **核心提货与采购主干道（积木 2 + 3）永远保持极简同步**：
   - `RedeemKey` 状态机只保留最朴素的 `UNUSED → LOCKED → DELIVERED / PENDING_MANUAL / VOIDED`。
   - **严禁**把具体商品的二次核销、长耗时异步轮询、或失败残卡自动回收逻辑塞进 `fulfillment/redeem.py` 或 `fulfillment/procurement.py`。
2. **白标服务壳（积木 4）必须物理独立、按需外挂、随时可删**：
   - 积木 4 与前 3 块积木之间**禁止任何代码导入或共享数据库表**，只通过积木 2 交付卡片里的可选链接（如 `action_url_template = "https://verify.yourdomain.com/?card={secret}"`）柔和衔接。
   - **理性准入原则**：新接入的两段式商品默认先走积木 1→2→3 纯直发（直接交付卡密 + 纯净原核销站指引，0 额外运维负担）；仅当单品跑出稳定单量、需防范上游核销站夹带引流、沉淀自家品牌心智，或需跨多个不同核销底座统一体验时，才独立上线积木 4。
3. **采购引擎恒定单笔 `num=1` + 成本红线熔断（Fail-Closed）**：
   - 所有上游采购适配器 `buy()` 固定单次采购 **1 件**（天然贴合按需买单，并从结构上杜绝部分分站 `num >= 5` 批发表倒挂多扣钱的线上陷阱）。
   - 询价缺少单价、币种不匹配、无现货库存或报价 `> max_cost` 时，一律坚决拦截并切下一优先级货源，绝不亏本盲买。
4. **严格三态防双花（`SUCCESS / NOT_CHARGED / AMBIGUOUS`）**：
   - 只有确凿确认未扣款（`NOT_CHARGED`：无货、超价、余额不足、明确拒单）才允许引擎切换下一供货商；
   - 一旦发生超时或状态不明（`AMBIGUOUS`），必须先用同一幂等请求号执行一次查单确认；仍不明则立即中止切源、保留锁定并告警人工核实，**严禁自动换新请求号重试或切源导致双花**；
   - 上游出货成功后必须**先将原始交付物写入本地订单账本**，再返回给上层，确保进程闪退永不丢货。
5. **外部协议怪癖 100% 收敛在单个适配器边界内消化**：
   - 不同上游平台的签名规则、参数大小写、请求号长度限制、分页/分类嵌套、长连接超时等问题，全部只能在对应的 `fulfillment/adapters/<platform>.py` 内部消化，严禁向 `ProcurementEngine` 或 `RedeemService` 泄漏。

---

## 四、标准运维与扩展手册（后续增删改查照此执行）

| 常见场景 | 涉及模块 | 标准操作步骤（极简无返工） |
| :--- | :---: | :--- |
| **1. 上架一个普通直发新商品**（如谷歌会员、成品号、直充 CDK、裸卡密） | **0 行代码**（仅配置） | ① 在商品库（`/manage`）创建自有标准 `Item`（填标题、统一交付说明 `delivery_note`，普通品留空 `action_url_template`）；<br>② 为该商品绑定 1~N 条 `ProductSourceBinding`（按 `priority` 排好源 1/源 2/自有库存，设好 `max_cost` 成本红线）；<br>③ 批量生成高熵 `RedeemKey`（单批 5~10 张小批量熔断）上架至 16688 / 链动并在独立站挂购链。 |
| **2. 同一个商品切换更低价供货商，或增挂热备源** | **0 行代码**（仅配置） | ① 在 `config.local.json` 的 `fulfillment.upstreams` 中登记新上游账号凭据；<br>② 在 `/manage` 调整该商品的 `ProductSourceBinding` 优先级（便宜稳源设为 `priority=1`，次优设为 `priority=2`），立即生效，前端与已发提货密零感知。 |
| **3. 接入一家全新协议的上游采购平台** | 仅 `fulfillment/adapters/` | ① 新增单文件 `fulfillment/adapters/<proto>.py`，继承 [`UpstreamAdapter`](adapters/base.py) 实现 4 个标准方法：`quote()`、`buy()`、`query_order()`、`check_balance()`；<br>② 在 `fulfillment/adapters/__init__.py` 注册 `adapter_type`；<br>③ 补齐离线契约单测 + 零余额实测（必须以真实线上响应为准，破除 Mock 幻觉），并将真实协议避坑事实同步回写至 [`supply/UPSTREAM_SOURCES.md`](../supply/UPSTREAM_SOURCES.md)。 |
| **4. 为某两段式商品外挂白标服务壳（或随时拆除）** | `tools/<shell_name>/` + 1 行配置 | ① **上线**：在 `tools/` 下独立新建无状态转发服务（0 数据库、0 登录、支持 `?card=...` URL 自动填卡、内置 IP 限频与上游域名脱敏），部署至独立子域名后，仅需把积木 2 对应商品的 `action_url_template` 改为该子域名链接；<br>② **拆除**：将商品 `action_url_template` 改回原站或留空，直接删除 `tools/<shell_name>/` 目录，主系统 0 残留。 |
| **5. 下线某个商品或停用某个故障货源** | **0 行代码** | 在 `/manage` 禁用该 `ProductSourceBinding` 或下架商品，通过 `channels/` 急停外部货架；已售出的有效提货密仍可按既有规则回显历史交付记录。 |

---

## 五、现有模块对齐清单与首期标杆验收标准

为了把第一次真实接入打造成后续可反复复制的标准模板，按以下 **3 步独立验收** 顺序推进（互不耦合，每步独立生效）：

### 第 1 步：夯实积木 3 标杆协议适配器（[`fulfillment/adapters/acg_faka.py`](adapters/acg_faka.py)）
所有 ACG-Faka 系站点（小跳蛙 AI、502AI、阿博批发等 26+ 同源分站及好存系母站）统一复用此适配器，上线前必须确保适配器边界内完整消化以下经 `2026-12-30` 线上实测确认的契约细节：
- **询价与目录**：公开详情参数为 `?commodityId=<id>`（非 `id`）；目录 `/shared/commodity/items` 遍历 `data[].children[]`；隐藏库存优先解析 `stock_raw` 且校验 `> 0`；已配密钥时优先通过 `POST /shared/commodity/valuation`（`num=1`）读取账号真实会员/代理实价。
- **签名算法**：严格复刻官网 PHP 逻辑（移除 `sign` → 顶层 `ksort` → 仅移除 `""`/`None`、保留 `0` → 兼容嵌套 `sku[k]=v` → 拼接 `&key=<app_key>` 后 `unquote_plus` → 小写 MD5；绝不发送 `app_key`）。
- **下单与防坑**：恒定 `num=1`（杜绝分站 `num >= 5` 批发表倒挂）；必传 `device=0`、`card_id=0`；严禁传 `reservation_confirm=1`；将上层任意长度 `request_id` 在边界层确定性映射为 **18 位纯数字 `request_no`**（满足 `<= 19` 字符限制，保证 `buy` 与 `queryByRequest` 幂等一致）。
- **查单字段大小写**：`trade` 响应读取 `data.tradeNo`（兼容 `trade_no`）；`query` 传驼峰 `tradeNo`；`queryByRequest` 传下划线 `request_no`，并严格按 `found=true && status==1 && delivery_status==1` 判定有效出卡。
- **查余额与 7 天保活**：`check_balance()` 调用官方 `POST /shared/authentication/connect` 返回真实 `balance` 与 `shopName`；接入每日低频定时巡检（防连续 7 天无成功调用自动关闭 API，同时兼作低余额预警）。
- **传输稳态**：请求显式携带 `Connection: close` 防连续分块读超时。

### 第 2 步：积木 2 纯展示增强（[`catalog/schema.py`](../catalog/schema.py) + [`fulfillment/redeem.py`](redeem.py) + [`redeem.html`](../gateway/templates/redeem.html)）
- 保持同步状态机完全不变，仅在 `Item` 上新增 2 个向后兼容的可选展示字段：`delivery_note`（统一品牌使用与质保说明）和 `action_url_template`（可选工具跳转模板，如 `https://verify.yourdomain.com/?card={secret}`，普通直发商品留空）。
- 提货页 `/get` 严格遵守 [`BLUEPRINT.md`](../BLUEPRINT.md) 第八节第 6 条纯洁红线：仅展示卡密、使用说明与该商品必需的工具激活按钮，严禁放置商城入口或引流联系方式。

### 第 3 步：按需独立上线积木 4 白标服务壳（如 `tools/antigravity_shell/`）
- 完全独立子包（单文件极薄 FastAPI 代理 + 单文件静态 HTML），0 数据库、0 登录、0 导入 `fulfillment/`；
- 支持 `?card=...` 自动填卡查询，透传上游 5 个纯 JSON 接口（`GET /api/site`、`POST /api/card`、`POST /api/submit`、`POST /api/cancel`、`POST /api/swap`），内置 IP 限频与上游域名脱敏；
- 未来如需在同一白标页聚合多个不同核销底座（如同时承接 `88888888ai` 与 `86ai.one`），仅需在壳内按卡密特征或参数做路由分发，积木 1/2/3 零改动。

### 第 4 步：管理台「上游供货 ↔ 下游收款」平行脚手架
- **上游供货（`fulfillment/adapters/*`）**与**下游收款（`channels/`：16688 卡网、链动小铺）**在 `/manage` 中完全对称、独立隔离：
  - 上游负责查余额、拉取对方在售目录/精准库存与自动采购；
  - 下游脚手架复用既有 `channels/` 只读底座，提供商户会话在线检测、拉取自营货架在售商品与库存、一键绑定收款链接以及全店收款链接存活性校验，并为后续订单同步与经营分析预留扩展位（不做过度提前抽象）。
