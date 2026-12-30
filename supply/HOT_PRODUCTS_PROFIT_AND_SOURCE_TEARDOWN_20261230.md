# 全库 71 源虚拟商品「实证级」热销、真实成本边界与独立源头拆解报告（严谨纠偏版）

> **审计日期**：`2026-12-30`  
> **核心原则（宁缺毋滥，零脑补）**：本版彻底清除前版所有拍脑袋的成本与毛利率估算。每一项数字均严格区分为三类口径：
> 1. **`[实测硬数据]`**：MongoDB 全库 71 源实时增量（`M2-M1` / 链动 11–24 天实测 / 16688 去偏增量）、历史失活率、仓内实跑日志（`logs/`）与代码契约、公开只读 API（`5sim` 实时价与成功率）、官方标价 × 实查汇率；
> 2. **`[分销批零差 / 后台自填成本]`**：`16688` 与 `ldxp` 的 `agent_price`（代理拿货价）vs `original_price`（零售价），以及 `16688` 供货商在后台填写的 `supplier_cost_price`（明确标注为**商家自填参考，非独立财务审计**）；
> 3. **`[一手生产成本未实证]`**：凡外部无法通过公开账单、官网价或实跑日志证实的原材料/通道/损耗成本，**一律明写「未实证」并列出构成项与 1 单自测验证法，绝不编造毛利率**。  
> **统一汇率口径（2026-12 实查中间价，与 [`GOOGLE_ECOSYSTEM_UPSTREAM_MAP.md`](file:///w:/project/python_project/virtual_shop/supply/GOOGLE_ECOSYSTEM_UPSTREAM_MAP.md) 一致）**：`1 USD ≈ 6.68 CNY` · `1 PHP ≈ 0.1035 CNY` · `1 CLP ≈ 0.0065 CNY` · `1 EGP ≈ 0.12 CNY`。

---

## 〇、前版报告「6 项系统性失真」逐条纠错表（先立规矩，再看数据）

前版报告为了追求“全面”做出了多处严重违背事实的成本与利润推断，经逐项回查本仓库实跑日志、源码字段定义、各国官方标价与平台抽佣规则，全部纠偏如下：

| 序号 | 前版错误说法 | 实证反证与真实情况 | 证据出处 |
| :---: | :--- | :--- | :--- |
| **1** | 反重力扫码成本 `¥1–3`，卖 `¥18–23` 是“80% 暴利” | **完全错误。** Google 已于 `2026-12-10 ~ 12-11` 封死低价收码降级 RPC（`MypxBd HTTP 400`），廉价收码路已断；当前必须走**真实外发国际短信（MO-SMS 至 `244444` 等）**。你仓内实跑代码明确写死 `TextVerified` 唯一可发信套餐为 `1 Day Google (Send) Enhanced = $2.00`（约 **`¥13.36`**，按 7.25 算达 `¥14.50`），且 `logs/textverified_sms.jsonl` 106 次实跑仅 56 次成功（52.8%）；全库 `16688` 22 家商家后台自填成本中位高达 **`¥17.90`**，实盘同行售价带 `¥13–20`，扣除短信与重租损耗后**根本不是暴利，而是靠降本工程（如香港副端口 `aipax` 级联 + 人脸一验拦截 + 老卡复用）抠毛利**。 | [`ANTIGRAVITY_VERIFY_UPSTREAM_REPORT.md`](file:///w:/project/python_project/virtual_shop/supply/ANTIGRAVITY_VERIFY_UPSTREAM_REPORT.md)<br>[`tools/google_qr_sms/README.md`](file:///w:/project/python_project/virtual_shop/tools/google_qr_sms/README.md)<br>[`textverified_sender.py`](file:///w:/project/python_project/virtual_shop/tools/google_qr_sms/textverified_sender.py)<br>`logs/textverified_sms.jsonl` |
| **2** | ChatGPT Plus 菲区直充成本 `¥88–95`，单笔净利 `¥12–25（12–22%）` | **严重高估毛利。** 查实 OpenAI 菲律宾官方标价为 **`₱999 PHP/月`**，按真实汇率 `0.1035` 折合 **`¥103.4`**（未含跨币种卡费/汇损）；全库 `16688` 240 条 Plus 正充的供货商自填成本中位正是 **`¥106.00`**，代理批发中位 `¥114`，零售中位 `¥120`，分销毛差仅 `¥8`（再扣平台交易费与极少掉单赔付）。**正规官方直充实际是 `3%–8%` 的超薄利大资金走量生意**，绝非 15–22% 高毛利。 | 官方 `₱999 PHP` 定价 × 实查汇率<br>`supply_offers` (`n=678`) |
| **3** | 把 `16688`/`ldxp` 的 `cost_price` 混作“一手生产成本” | **口径错误。** 查实 [`faka_16688.py`](file:///w:/project/python_project/virtual_shop/supply/faka_16688.py) L501–583 与 [`ldxp_square.py`](file:///w:/project/python_project/virtual_shop/supply/ldxp_square.py) L741–853：`price` / `specs.cost_price` 是**代理拿货价**，`original_price` 是**零售价**，两者之差仅代表**分销毛差**；`specs.supplier_cost_price` 是供货商自己在后台填的数字，不可等同于经过独立验真的原材料成本。 | [`supply/faka_16688.py`](file:///w:/project/python_project/virtual_shop/supply/faka_16688.py)<br>[`supply/ldxp_square.py`](file:///w:/project/python_project/virtual_shop/supply/ldxp_square.py) |
| **4** | 用 `1 USD = 7.25 CNY` 换算，且误把 `GeoPriced` 最低国标价当可落地底价 | **双重高估。** ① 2026-12 真实中间价为 **`1 USD ≈ 6.68 CNY`**，按 7.25 算把所有海外售价与 GMV 虚高了 `+8.5%`；② `GeoPriced` 里的阿根廷/尼日利亚/埃及官方标价受当地银行卡外币封锁、P2P 换汇加价（常见 +15%–40%）与渠道损耗限制，**不可直接当作可零损落地的采购价**。 | [`GOOGLE_ECOSYSTEM_UPSTREAM_MAP.md`](file:///w:/project/python_project/virtual_shop/supply/GOOGLE_ECOSYSTEM_UPSTREAM_MAP.md)<br>实查外汇中间价 |
| **5** | 漏扣 Plati.market 抽佣栈，且轻信 `EnmuAi` `$0.09/1M` 是纯官方 Prompt Cache | **算术与风控双漏。** ① Plati/Digiseller 真实扣费栈为：**前端佣金 `10%–15%` + Digiseller 底层费 `1.5%` + 支付/提现汇损 + 卖家自设 `1%–17%` 联盟分佣（`partner_commiss`）**，总扣费可达 **`15%–30%+`** 且冻结 `72h+`；② Anthropic 官方 Sonnet `cache_read` 最低也要 `$0.30/1M`（Opus `$1.50/1M`，且 Output `$15–$75/1M` 不打折），`EnmuAi`（`comm=15%`）标价 `$0.09/1M` **在算术上不可能走纯官方按量付费**，极可能是试吃小包/低阶模型起拍价或非官方/赠金池，**未经实测验真前严禁定性为“100% 合规 40–60% 暴利”**。 | Digiseller / Plati 费率文档<br>`supply_offers` `partner_commiss`<br>Anthropic 官方计费单价 |
| **6** | 对多个未穿透底层的赛道拍脑袋填毛利率（`rebind` 90%、`Kiro` 75%、`Codex 接码` ¥0.15–0.45、`家庭组` 60–75%、`Muse 过验` 65–85%） | **全部无实证依据。** 复核发现：① `rebind.zyyy.online` 登录门户后需 `RB-` 卡密，16688 商家自填成本中位 `¥5.50`（一手真实成本未知）；② `Kiro` 16688 商家自填成本中位 `¥120`、零售 `¥135`（分销毛差仅 `5.4%`）；③ `5sim` 今日实时公开 `openai` 166 条线路中**唯一成功率 ≥ 40% 的线路是 `usa/virtual63`，单次实价 `$0.1765 ≈ ¥1.18`**（`72.96%`），说明 `悦动ai` ¥0.70 必然依赖非公开私域通道或一卡多绑，真实底价外部不可见；④ `pdx0325` 官方 \$20 家庭组按真实汇率 `¥133.6` 拆 4~5 实售席成本即 **`¥26.7–¥33.4/席`**（未含税/手续费/裂变赠送稀释），卖 `¥42` 批发毛利很薄（仅卖 C 端 ¥60–90 才高）。 | 实时 `5sim` Guest API<br>`supply_offers` 实测统计<br>`deep_tech_teardown.json` |

---

## 一、全库 71 源真实销量全景：谁在“真正出单”（仅列可复核的观测增量）

为消除单源盲区，本次覆盖 MongoDB 全库 **71 个入库源（189,560 活跃 SKU / 554,848 历史 SKU）**，采集 3 套独立实测增量（均已去重同源镜像、修正 `ellaixshop` 美元标错币种、剔除 `maihao_ai` `cap=1` 伪跌与 `quanqusou` `万+` 文本跳变）：

### 1.1 四大核心生态「近期真实订单量」硬实测榜单

> **去偏说明**：链动小铺采用 `11.2–23.5 天` 跨度实测（**零昼夜偏差**）；Haocun 集群取 `6.8 小时`（`10:15→17:00`）乘 `×0.55`；国内其余直营站与 `16688` 下午高峰（2.2h）乘实证去偏系数 `×0.34~0.38`；`Plati.market` 莫斯科上午至午间（2.25h）乘 `×0.55`。**以下销量全部来自真实计数器增量或去重后共享库存池实跌，不含历史累计泡沫。**

| 生态与观测实体（已去重） | 观测窗口 | 实测真实增量 | 估算日均单量（去偏） | 主力出单商品（实测 Top） | 观测口径 |
| :--- | :---: | :---: | :---: | :--- | :--- |
| **链动小铺 · `悦动ai`** (`dumgwj8a`) | **11.2 天** | **`+305,005` 单** | **27,306 单/日** | Codex 全球自动切换+自动绑定接码（¥0.70/次，10次 ¥7） | `[11天无偏实测]` |
| **链动小铺 · `小枫铺子`** (`g63oq9le`) | **20.7 天** | **`+121,757` 单** | **5,893 单/日** | Muse 自助邀请助力（¥0.20/次，⚠️12/16 官方已砍上限 30→3） | `[21天无偏实测]` |
| **链动小铺 · `云智仓AI`** (`2XZ9M71J`) | **11.2 天** | **`+35,518` 单** | **3,180 单/日** | Codex 接码（¥0.88–1.50）& 美实卡长效 15–30 天（¥6.60） | `[11天无偏实测]` |
| **链动小铺 · `球音AI`** (`qyqy`) | **11.2 天** | **`+32,092` 单** | **2,873 单/日** | Codex Free 已接码带格式转换成品号（¥0.85） | `[11天无偏实测]` |
| **链动小铺 · `知客AI`** (`esdbye2x`) | **23.5 天** | **`+48,639` 单** | **2,067 单/日** | 25 分钟非分裂 Gmail API（Claude 专用 ¥0.44）& G Free（¥0.85） | `[24天无偏实测]` |
| **链动小铺 · `梦泽AI` / `奥特曼严选` / `鹰鹰小铺` / `怪兽源头` / `幻境MirageAI`** | **23.5 天** | `+16,991 ~ +31,104` 单 | **724 ~ 1,326 单/日** | 邮箱/接码/反代 Plus/菲区 Plus(¥120)&Pro200(¥1,080)（注：`幻境` 为高客单直充大户） | `[24天无偏实测]` |
| **链动小铺 · `我不是号神` / `Oiai` / `佬刘AI`** | **23.5 天** | `+11,151 ~ +15,947` 单 | **475 ~ 678 单/日** | 半价资格号（¥1.0）/ 仅反代 Plus 401 刷新（¥19.9）/ 菲区直充 | `[24天无偏实测]` |
| **独立站 · Haocun 集群**（`zhanghao66`/`ai1hc`/`dalooai`/`onlyai` 合并为 1 家） | **6.8 小时** | **`+1,140` 单** | **~2,226 单/日**<br>（日 GMV ~¥32.6 万） | Plus 官方直充（+539）、已过接码 Plus 成品（+140）、Pro100 直充（+79）、老 Gmail（+77）、Gemini Pro 成品/代开（+93）、Grok·X·Cursor 三合一（+22）、扫码反重力（+21）、自动 KYC（+20） | `[6.8h M2-M1实测]` |
| **独立站 · `ellaixshop`**（已纠偏为 USD×6.68） | **2.2 小时** | **`+62` 单** | **~251 单/日**<br>（日 GMV ~¥7.5 万） | Plus 菲区开通（+33, \$15.83≈¥105.7）、Pro100 智利/瑞典/美区（+10, \$87.5≈¥585）、Pro200（+9, \$145≈¥969）、半价 Plus 成品（+7, \$9.10≈¥60.8，25 天断货补货 42 次） | `[2.2h M2-M1实测]` |
| **流媒体合租 · `nf_video`（银河录像局）** | **2.2 小时** | **`+77` 单** | **~312 单/日**<br>（日 GMV ~¥2.7 万） | GPT 订阅代充 ¥88（+49）、GPT Plus 拼车 ¥29（+13）、Codex API ¥227（+3）、Netflix ¥99（+3）、GeminiPro ¥49（+3） | `[2.2h M2-M1实测]` |
| **流媒体合租 · `goingbus`（环球巴士）** | **2.2 小时** | **`+22` 单** | **~89 单/日**<br>（日 GMV ~¥0.6 万） | ChatGPT 镜像 ¥28.88（+4）、Plus ¥69.88（+3）、谷歌邮箱 ¥39.88（+2）、Disney+/Prime/Spotify/YouTube | `[2.2h M2-M1实测]` |
| **海外集市 · `plati_market`**（仅监测头部 520 品） | **2.25 小时** | **`+1,800` 单**（153 品动销） | **~10,560 单/日** | Steam 充值换区（+752）、ChatGPT（+565）、**Spotify Premium（+283）**、**Claude Pro/API（+62）**、**YouTube Premium（+48）**、Gemini（+25）、Windows/Office 正版 Key（+12） | `[2.25h M2-M1实测]` |
| **全网直营与雷达去重库存池消耗**（无销量计数器站点） | **2.2 小时** | 精确库存净跌落 | — | `王哈哈` 菲区 Plus/Pro100（**-435 单**）；`AI gogo` 反重力 2 验带 RT 老 Gmail（**-425 个**）；`Ai小铺` 仅反代 Plus/Team2X（**-411 个**）；`xinghaopu` 机构谷歌 ¥4.49（**-406 个**）+ 教育谷歌 ¥0.65（**-371 个**）+ Outlook 双令牌（**-793 个**）；`GGBoy` Team 20x（**-335 席**）；`llid_me` 美区独享小火箭 Apple ID ¥37.9（**-239 个**）；`aixuvo`/`kelie`/`fanxiaoqin` TG API 池（**-1,500+ 个**）；`goodyhop` 10 年油管老 Gmail ¥92.4（**-36 个**） | `[2.2h 库存实测]` |

> [!WARNING]
> **链动小铺“伪巨头”打假实锤（11.2–23.5 天零偏差复核）**：只看历史累计销量会被彻底误导——历史第一 `Ai搭档`（93.4 万单）近 23.5 天仅 **73.6 单/日**；`牟利ai`（56.5 万单）接口已返回 **`not_found`（封店/注销）**；`Smartx AI`（21.9 万单）仅 **3.3 单/日**；`TOPSTAR`（6 万单）、`Gemini pro小店`（3.6 万单）、`diyun小铺`（3 万单）均已跌至 **0–1.2 单/日**。

---

## 二、真实成本、平台抽佣、失活率与可验证利润边界总表

下表是本报告最核心的严谨产出：**绝不编造任何无法验证的一手成本！**
- **「全库失活率」**：用 MongoDB 全部 `554,848` 条记录实算 `inactive / (active + inactive)`，直接暴露该赛道有多容易封号/下架/死渠道；
- **「可实证成本 / 批零底线」**：仅填经过官方标价×实查汇率、仓内实跑扣费、`5sim` 实时接口、或 `16688/ldxp` 批零价差证实的数字；其余一律标注 **`一手生产成本未实证`**。

### 2.1 第一组：成本结构相对透明、可量化核算的 6 条赛道

| 赛道 | 近期真实热度 | 全库历史失活率 | 市场典型售价 | 已实证的硬成本底线 & 平台扣费 | 真实毛利/净利边界（严扣损耗） | 适合做什么角色？ |
| :--- | :--- | :---: | :--- | :--- | :--- | :--- |
| **1. ChatGPT Plus / Go / Pro 正规官方直充** | 全库现金流第 1（Haocun ~1,280 单/日、`ellaixshop` ~251 单/日、Plati ~3,300 单/日） | Plus 正充 **`44.5%`**<br>Pro **`53.6%`**<br>Go **`57.7%`**（`16688/ldxp` 现货仅 `0–3%`） | Plus `¥107–125`<br>Go `¥30–35`<br>Pro100 `¥580–655`<br>Pro200 `¥970–1,130` | **官方当地标价 × 实查汇率**：<br>• 菲区 Plus `₱999 × 0.1035 = ¥103.4`<br>• 菲区 Go `₱300 × 0.1035 = ¥31.1`<br>• 菲区 Pro200 `₱9,990 × 0.1035 = ¥1,034`<br>• 16688 供货商自填成本中位：Plus `¥106`（`n=240`）、Go `¥29`（`n=12`）、Pro `¥617.5`（`n=104`） | **极薄利走量生意**：<br>• **分销代理实测毛差**：Plus `¥8`（扣平台手续费后净利约 `¥2–5`）、Pro `¥30`（`3.5%`）、Go `¥4`（`11.6%`）；<br>• **一手持卡直充**：毛差约 `¥6–14`，扣换汇/卡费/少量掉单后净利约 **`3%–8%`** | 不适合小资金硬刚卡池；适合**做白标充值系统卖给发卡商（`cdk.bar` 模式）**，或**对接可靠低价上游当引流基础品** |
| **2. Google AI Pro 官方 \$20 家庭组拆席**（`pdx0325` 模式） | 稳健刚需（16688 单店 `pdx0325` 官方版 77 单、非正价 247 单；`ldxp` 转售至 ¥90） | 远低于协议号（协议 3M 失活 **`95.5%`**！） | 批发 `¥42/席`<br>零售 `¥60–90/席` | • 官方美区月费 **`$20 × 6.68 = ¥133.6/月`**（含卡税/FX 约 `¥134–144`）<br>• 官方确认支持 **5 个家庭成员席**共享 Gemini Pro/Antigravity/存储<br>• **满 5 席摊薄**：`¥26.7–28.8/席`<br>• **80% 满座（4 席）**：`¥33.4–36.0/席`<br>• ⚠️ 未含：裂变送延期天数稀释 + 换绑受月邀上限约束 | • **卖 ¥42 批发**：扣手续费与空置/裂变稀释后，真实净利仅 **`¥3–10/席`**；<br>• **卖 ¥60–90 C 端零售**：扣费后可达 **`¥20–45/席`**（核心赚的是零售运营与自动拉人体验，而非批发低价） | **推荐自营零售**：用队列自动化管理母号拉人/到期踢人 + 裂变延期，切忌只做 ¥42 低价批发 |
| **3. 反重力 / 谷歌登录扫码过验**（你当前正在实跑的赛道） | 强需求（Haocun 6.8h `+21` 单 / `-42` 码；`AI gogo` 过验成品池 2.3h `-425` 个） | 整类 **`75.0%`**（因 12/11 一验降级全死，大量旧品已下架） | 同功能真竞品 `¥13–20`（Haocun `¥18–23`，16688 中位 `¥29`） | **仓内铁证**：<br>• `12/11` 起 `MypxBd` 已死，必须外发 MO-SMS<br>• 美区 `TextVerified` 唯一可发信卡 = **`$2.00 ≈ ¥13.36`（按 7.25 算 `¥14.50`）**<br>• 实跑日志 `textverified_sms.jsonl` 106 次尝试 `56` 成 / `50` 败（`52.8%`）<br>• 若连撞一验+二验，单号需 2 次；拦截人脸一验 + 单卡成功复用 2 次才可能压低单次成本<br>• `16688` 22 家自填成本中位 **`¥17.90`**；香港 `aipax` 通道单卡采购价仓内未落盘（你方自知） | **非暴利，纯拼降本工程与良率**：<br>• 若纯走美区单卡跑 1 单卖 ¥19.9，扣卡费 `¥13.4+` + 失败重租 + 手续费后**基本微利甚至贴本**；<br>• 只有靠**美卡成功复用（≥2 次）+ 香港低成本通道高占比 + 扫脸拦截零损耗**，才能把单笔净利拉正 | **护城河在工程降本**（你已建成 HK `7892` → US `7891` 级联架构）；核心指标应盯紧**每张卡真实摊薄成本 & 综合成功率** |
| **4. 美区独享小火箭（Shadowrocket）Apple ID** | 爆量常青（`llid_me` 2.2h 库存净跌 **`-239` 个**，`kelie_faka` 实销稳定） | `69.5%`（含大量共享号风控下架） | 批发 `¥20.25`（`kelie_faka`）<br>零售 `¥37.9`（`llid_me`）~ `¥65.9`（`tuzifaka`） | • 官方 App Store 买断价 **`$2.99 = ¥19.97`**（@6.68）<br>• 若用约 75–85 折美区礼品卡采购，理论购 App 成本约 `¥15–17` + 美区空 ID 注册/养号成本（未实测）<br>• **可实证批零差**：直接从 `kelie_faka`（¥20.25）拿到 `llid_me` 价位（¥37.9）毛差 = **`¥17.65`** | • **代理/买断转卖零售**：批零毛差约 `¥15–18`（未扣支付手续费、获客成本与被苹果锁号售后率）；<br>• **自己批量生产**：依赖稳定低折美区礼品卡与防锁 Apple ID 养号工艺（具体锁号损耗率未实证） | 若有流量（SEO/小红书/知乎排坑）做零售利润可观；需先买 5 个 `kelie_faka` 样本做 7 天存活实测 |
| **5. 零库存正版软件 / 流媒体大盘 / 云算力 CPS** | 确定性强（`nf_video` 2.2h `+77` 单，`goingbus` `+22` 单） | 几乎为 `0%`（由大平台兜底售后） | 见 [`UPSTREAM_SOURCES.md`](file:///w:/project/python_project/virtual_shop/supply/UPSTREAM_SOURCES.md) | **资金与库存成本 = ¥0**；佣金比例仓内已实证：<br>• 阿里云百炼 `35%–45%`<br>• 银河录像局 / 环球巴士 `5%–20%`<br>• 数码荔枝 `5%–20%`<br>• BandwagonHost `22%` 循环 / RackNerd `15%` 循环 | **100% 纯净佣金**（无卡损、无封号赔付、无垫资）；唯一成本是内容/工具站获客成本 | **高信用主域的最稳压舱石**（配合你仓内现成 `tools/web_tools` 做免费工具导流） |
| **6. 全球正版礼品卡 / SSL / eSIM API 兑码**（`Bitrefill` / `GoGetSSL`） | 长期稳定（Plati `Mega-Keys` Win/Office Key 3.8 万单 0 差评） | Xbox `0%` / PSN `5.6%` / Play `12.5%` | Plati Win/Office `$3–18`（¥20–120） | • 礼品卡官渠毛利极薄（通常 `1%–5%`）；<br>• `Bitrefill v2 Personal API` 个人可用 USDT 秒采；<br>• 若上 Plati 卖须扣 **`15%–25%+` 平台+收款+联盟扣费栈** | 合规、零封号、可跑通全自动 API 闭环；**但礼品卡本身毛利极薄，需靠汇率/冷门区/高附加值组合（如 SSL/eSIM/正版 Key 渠道价）赚差价** | 适合合规主域长期积累，避免与灰产同源 |

---

### 2.2 第二组：销量极大或正在起势，但「一手生产成本未实证」的 7 条赛道（严禁盲目乐观，须先小额实测）

> [!IMPORTANT]
> 下表这 7 条赛道都有**硬实测的高销量/高增长证据**，但外部公开数据**无法证明一手生产者的真实成本与售后损耗率**。下面只列出我们**真正能看到的事实**，凡看不到的全部标为 `未实证`。

| 赛道 | 实测真实销量 / 趋势 | 全库历史失活率 | 实测价格与批零毛差（16688 / ldxp） | 一手生产成本实证边界（已知 vs 未知） | 入场前的最小验证动作（花小钱验真） |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **1. Codex / OpenAI 自动化接码**（`ldxp` 独占主战场） | **`悦动ai` 27,306 单/日**（11.2d）；`云智仓` 3,180 单/日；`奥特曼` 906 单/日；25d 涨价 481 > 降价 208 | `63.8%`（未知区单次雷达 **`98.6%`**；明确国别长效仅 `6–10%`） | 批中位 `¥2.50` / 零 `¥3.00`<br>分销毛差 **`¥0.50 (11.1%)`**<br>（`悦动ai` 压至 ¥0.70） | **已知**：`5sim` 今日公开 `openai` 唯一高率美区线 `usa/virtual63` = **`$0.1765 ≈ ¥1.18`**（`72.96%`），其余几乎全 <30% 失败；1 张实卡常写“最多绑 3 个 Codex”。<br>**未实证**：`悦动ai` ¥0.70 背后的私域猫池/非公开批发接口真实单价与被 OpenAI 拒号损耗率。 | **先测再决定**：用 `5sim`/GrizzlySMS/HeroSMS 跑 20 次真实 Codex 绑定，测出你的真实**单次有效绑定成本（含拒号损耗）**；若跑不到 `< ¥0.5`，切勿去卷 ¥0.70 低价，只做美区实卡长效保号（卖 ¥6.6–16）。 |
| **2. 短效非分裂邮箱 API & OAuth2 双令牌**（`VeloMail` / `知客AI` / `xinghaopu`） | `知客AI` **2,067 单/日**（23.5d）；`xinghaopu` 2.2h 耗 **406 机构谷歌 + 793 Outlook** | Outlook OAuth2 `16688/ldxp` 现货 **`0%`**（全库 `64.5%`） | Outlook 批 `¥0.08` / 零 `¥0.09`（自填 `¥0.04`）；25 分钟 Claude Gmail `¥0.44`；`usapiops` `¥0.35`（自填 `¥0.09`） | **已知**：`xinghaopu` 机构谷歌 ¥4.49 / 教育谷歌 ¥0.65、Outlook 双令牌 ¥0.08–0.12；`知客AI` 25 分钟版靠“收完 Claude 魔链提 SK 即释放”消除长期售后。<br>**未实证**：自建真 Gmail 池的批量注册/养号/防死号维护总成本。 | **做“软件封装”不做“苦力批号”**：先采购上游可验活邮箱源（用仓内 [`SELF_VERIFICATION_LABS.md`](file:///w:/project/python_project/virtual_shop/supply/SELF_VERIFICATION_LABS.md) `LAB-06` Python `XOAUTH2` 脚本 10 秒验活），验证能否封装成 `VeloMail` 式 `CDK → API Key` 自助取码平台赚**工具溢价**。 |
| **3. ChatGPT 免原邮换绑（`rebind.zyyy.online`）** | 12/27 首发新品，16688 仅 3 家供货即冲飙升榜；随临时邮箱半价 Plus 大卖需求持续 | `63.1%`（历史含其他老换绑品） | 批 `¥10.0` / 零 `¥9.9–15`<br>16688 商家自填成本中位 **`¥5.50`**（`n=11`），分销差 `¥2.50` | **已知**：仅穿透到 `/api/portal/` 卡密校验页，承诺“失败/封号不扣次”。<br>**未实证**：登录后内部换绑协议是否需要消耗第三方接口、代理或特定会话权限，**源头一手生产成本完全未知**；且该类协议随时可能被 OpenAI 修补封堵。 | **花 ¥10 买 1 张 `RB-` 卡密实测抓包**：亲眼看清提交界面到底要你交什么凭证（Session JSON / 账密 / 新邮箱）、耗时多久、能否成功换绑再评估是否具备复刻可行性！ |
| **4. ChatGPT Plus 半价成品 & 资格号** | `我不是号神` **678 单/日**（¥1 资格号）；`ellaixshop` 半价成品 **25 天 42 次断货补货**（2.2h `+7` 单，\$9.10≈¥60.8） | `65.8%` | 资格号 `¥1.0–1.9`；半价成品/直充 `¥59–68`；16688 商家自填成本中位 **`¥53.00`**（`n=44`） | **已知**：菲区 Plus 半价理论官价 `₱999 ÷ 2 × 0.1035 ≈ ¥51.7` + 资格号 `¥1.5` = **`¥53.2`**，与 16688 自填成本中位 **`¥53.00` 惊人吻合**！<br>**未实证**：卡池拒付率与批量筛半价资格号的损耗成本。 | 这笔账其实已很接近透明：总成本 `~¥53+`，卖 `¥61–66` 单笔毛差仅 **`¥6–12`（扣除手续费后约 `¥4–9`）**，属于正规直充的衍生薄利走量款。 |
| **5. Grok · X · Cursor 三合一（12 月下旬新品）** | Haocun 6.8h **`+22` 单**（¥49）；`maihao_ai` 12/22+ 断货激增（`2→4→67`） | `59.0%` | Plus(8\$) `¥49` / Prem(30\$) `¥200`；批零分销毛差中位 `¥11.50 (5.8%)` | **已知**：Haocun 详情明确走**墨西哥（Plus）/ 以色列（Premium）卡付通道**。<br>**未实证**：墨西哥/以色列当地银行卡的真实开卡成本、汇损与拒付率。 | 拿 1 张测试账号实测墨西哥/以色列区实付金额与卡通道可用性，算清真实落地价再决定是否自建卡池还是直接代理。 |
| **6. 海外 Plati.market 高销量品（Spotify / Claude Pro / Claude API+Cache）** | Plati 2.25h 实测：Spotify **`+283` 单**（\$3.2–9.7）、Claude **`+62` 单**（Pro \$34.5 / `EnmuAi` +20）、YouTube **`+48` 单** | Spotify `38.7%`；Claude `64.5%` | Plati 标价较国内批发高 1.5×–4.4×（但须先扣除 **`15%–30%+` 平台/收款/联盟总扣费栈**！） | **已知**：① Plati 10–15% + Digiseller 1.5% + 支付提现费 + `partner_commiss`（Spotify 高达 16–17%，`EnmuAi` 15%）；② `EnmuAi` `$0.09/1M` 低于官方 Anthropic `cache_read` `$0.30–1.50/M`，**不可能是纯官方按量 Opus/Sonnet 成本**。<br>**未实证**：俄语区卖家本地卡采购成本、`EnmuAi` 真实上游（是否为 Bedrock/Vertex 赠金、阶梯起拍或逆向池）与实际换汇回款损耗。 | ① 对 `EnmuAi`/`TornSeller` 花 `$1` 买 1 个 Key，用仓内 [`LAB-04`](file:///w:/project/python_project/virtual_shop/supply/SELF_VERIFICATION_LABS.md) 的 `veridrop` + `claude-detector` 验真身；② 测算 Digiseller 个人开店实际收款与提现到国内的综合费率。 |
| **7. CapCut Pro 1M & Kiro（AWS AI IDE）** | `fanxiaoqin` CapCut 25d 30 次断货；`G2G` 2.2h 耗 8 单（\$0.80≈¥5.34）；Kiro 全库 1,162 条（12/20+ 新增 325） | CapCut `64.2%`；Kiro **`65.0%`**（50分版 **`76.7%`**） | CapCut 批/零 `¥16.99`（自填 `¥10.0`，分销差 `¥2.0`）；Kiro 批/零 `¥135`（自填 **`¥120.0`**，分销差仅 `¥5.0 / 5.4%`） | **已知**：CapCut 团队版使用 `generator.email` 批注；Kiro 学生年卡需 AWS Builder ID + 教育认证且需首日轻度预热防封，开源仓库 `Kiro-account-manager` 频报 `202 / token 无效`。<br>**未实证**：`G2G` ¥5.34 CapCut 实测存活率与售后率；Kiro 学生认证一手生产成本与封号率。 | 花 `$0.80` 买 1 个 `G2G` CapCut 实测 7 天存活，确认能否稳定以 ¥5.3 进货卖国内 ¥19.9；Kiro 在 `16688` 分销毛差仅 5.4% 且失活率高，未搞清一手源头前不碰。 |

---

### 2.3 第三组：实证高失活「售后黑洞」与已失效/红线清单（坚决回避）

以下均已由全库 `554,848` 条数据失活率或上游实访**100% 证伪或定性高危**，绝不为表面高流水买单：

| 赛道 / 标的 | 全库实测失活率 / 状态 | 确凿排雷依据 |
| :--- | :---: | :--- |
| **Gemini Pro 3M 协议 / 小米 / Pixel 成品号** | **`95.5%`**（`402` 活 / `8,449` 死） | Google 12/10 起大规模清退 `suspicious activity`，标题多写“只保半小时，关支付资料秒掉”，售后灾难 |
| **ChatGPT Team 5x/10x/20x 过夜车/席位** | **`85.0%`**（雷达高达 `91.7%–96.6%`） | 批量虚拟卡开空间高频炸车，标题直写“炸车只保下单 1h” |
| **反重力老号成品池（含带 RT）** | **`84.6%`**（`2,432` 活 / `13,394` 死） | 叠加谷歌老号封号 + 反重力二次触发风控，16688 分销毛差仅 `¥5.0（5.5%）`，死 1 个号亏光 12 单利润 |
| **ChatGPT Plus 反代专用池（`sub2`/`cpa`）** | **`76.7%`**（`706` 活 / `2,320` 死） | `16688/ldxp` 分销毛差仅 **`¥0.80（6.2%）`**，401 掉授权极高频，无自有低成本号源/自动续期系统时纯粹白打工 |
| **Codex 好友邀请助力（`invite.550717.xyz`）** | **🔴 官方已停发** | 多家上游详情已挂置顶公告：`Codex 好友邀请额度活动已结束，官方目前已停止发放额度` |
| **Gemini SheerID 学生认证（`stuverify.site`）** | **🔴 12/31 截止** | 活动明日 24:00 截止；且同期 `codex.stuverify.site` 实时页面显示 `今日通过：0 单 / 处理中：0 单`，通过率低且不稳定 |
| **Muse AI 纯新号邀请助力** | **🟠 红利已砍 90%** | 12/16 `04:49` 官方将上限从 30 次砍至 3 次，单价卷至 `¥0.06–0.20` |
| **Claude 韩国 KCB 实名 KYC（`kyc.88888888ai.com`）** | **⛔ 法务红线**（失活 `64.8%–83.4%`） | 涉及公民实名身份认证与海外信用机构（KCB）冒用，**严禁任何形式复刻或代理** |

---

## 三、已实访的独立源头技术实现拆解（严格标注「已证实」与「未穿透黑盒」）

以下只保留**经我们亲自 HTTP GET 实访页面/前端 JS/API 或从仓内日志确证**的独立技术架构，明确写清哪部分已经看穿、哪部分仍是黑盒：

### 1. 白标多租户直充中台（`cdk.bar` ≡ `dc.meilinn.xyz` ≡ `redeem.yunpaycard.com` + `vip666ai` + `lovecodex`）
* **已证实部分**：
  * 对三站 `GET /api/v1/public/site` 返回完全一致的 JSON Schema（`brand_name`, `installed: true`, `skin`, `theme_mode`），JS 暴露 `/api/v1/admin/partner-keys` —— 实锤存在一套**面向发卡商授权/卖断的白标多租户直充门户软件**；
  * `vip666ai.com` JS 暴露业务校验细节：`完整 Session JSON 压缩后超过 65535 字节`（证明走 `/api/auth/session` 免账密提交并入库 `TEXT` 字段）与`需要客户确认订阅覆盖风险`；
  * `lovecodex.cn` 采用 v2 换卡状态机（`/api/v2/redemptions/prepare`、`/status/by-order`、`/vouchers/exchange`）；
  * 海外 Plati.market 头部 `BuyForGame`（6.6 万单）与 `fursov.me`（6.3 万单）详情证实采用完全相同的 **`Session ID (JSON)` + 菲区银行卡 / 土区 Apple** 流程。
* **未穿透黑盒**：后端自动结账执行器（Stripe/Apple Pay/iOS 真机集群具体实现）及上游多国低价卡池的真实卡损率、风控拦截率。
* **技术人启发**：**不要轻易重资产碰多国银行卡资金池（毛利仅 3%–8% 且扛拒付风险）**；若要利用这项发现，最有复利的是**做标准化白标核销/分销中台软件（卖铲子）**，或做**面向海外买家的自动发货适配层**。

### 2. 反重力过验队列中台（`ant.yhmoai.com` / `antigravity.88888888ai.com` / 你自己的 `tools/google_qr_sms`）
* **已证实部分**：
  * `ant.yhmoai.com` JS 暴露完整异步任务队列协议：`/api/cdk/verify`、`/api/cdk/transfer`（卡密划转）、`/api/queue`、`/api/task/submit`、`/api/task/retry`、`/api/task/cancel`；并配套 `file.yhmoai.com` / `acc.yhmoai.com` 做 `gcli2api ↔ CPA ↔ sub2api` 格式转换；
  * 结合你仓内 [`tools/google_qr_sms/README.md`](file:///w:/project/python_project/virtual_shop/tools/google_qr_sms/README.md) 2026-12-30 最新实证，当前唯一真正跑通的低成本工程架构正是你刚落地的**双端口级联（美区登录取 RT → 香港 `7892` 走低成本 `aipax` 通道 → 耗尽才回落美区 `7891` `TextVerified` `$2.00` 发信）+ 扫脸一验自动拦截省卡 + 老卡 6h 冷却复用**。
* **真实盈利瓶颈（绝不美化）**：这项业务的核心瓶颈**完全不在写网站，而在单次短信发送成本（美区 `$2.00 ≈ ¥13.4`/卡）与单卡复用次数**。在未把综合单次履约成本稳定压到 `¥8` 以下前，卖 `¥19.9` 只适合控量精做、不适合打价格战。

### 3. 批量反代凭证仓库与格式转换（`plus.keria.cc.cd` / `plus6.xyz` / `redeem.plusproteam.xyz`）
* **已证实部分**：
  * `plus.keria.cc.cd` 暴露 `/api/pickup/at-refresh`、`/api/pickup/mail-code`、`/api/pickup/mail-keys`，支持一次导入 **3,000 个兑换码**并打包 `CPA`/`Sub2API` ZIP；
  * `plus6.xyz` 暴露 `/api/redeem/{check,quota,authorize,authorize/status,download}`；`redeem.plusproteam.xyz` 使用 SSE 批量 200 授权；
  * 配合 `Oiai`（`ldxp` 535 单/日）的「仅反代无账密 + 401 自动刷新」模式，卖给中转站做燃料。
* **未穿透黑盒**：上游批量开号/低价 Plus 账号的真实单号生产成本与 401 掉线补发损耗率（全库该品类失活率高达 `76.7%`）。

### 4. 短效邮箱 / 接码自助 API 化（`mail.segmed.kdns.fr` `VeloMail` / `haha66.space` / `1024sms.com/ai`）
* **已证实部分**：
  * `mail.segmed.kdns.fr/developers` 公开 `VeloMail Cloud OpenAPI v1.0`，用卡密 `VMTOP-` 自助签发 `vm_live_` API Key；其姐妹站 `sg.segmed.kdns.fr` 同步卖多国实卡接码；
  * `haha66.space` 暴露 `/api/redeem/v1/classified-inbox`、`/renew`、`/stock`（把接码/收件箱封装成带库存查询与续费接口的自助产品）；
  * `1024sms.com/ai` 将低客单接码流量直接导流至自家 `1024AI` API 中转站，构成**低价工具获客 → 高 LTV 复购变现**漏斗。
* **未穿透黑盒**：私有号池/邮箱池的实际采购底价与封号折损。

### 5. `pdx0325.com/pro`（Google AI Pro 官方家庭组自动拉人与裂变）
* **已证实部分**：
  * 官网 `$20`（`¥133.6`）正价月付拆 5 席，队列自动发邀请；且详情页自曝核心运维痛点——**母号每月邀请次数有限**，因此对买家自身原因换绑收 `¥10/次` 防止频繁换号耗尽母号配额；
  * 内置“邀请 2 人各送免费延期码”裂变机制。
* **未穿透黑盒**：母号实际满座率、跨区成员触发 Google 同住风控掉组的真实比例、裂变延期码对单席毛利的实际稀释幅度。

### 6. `rebind.zyyy.online` 与 Plati `EnmuAi` / `TornSeller`
* **已证实部分**：`rebind.zyyy.online` 为 `12/27` 首发新品（仅 3 店在卖），提供 `/api/portal/` 卡密换绑入口；`EnmuAi`/`TornSeller` 在 Plati 合计售出 4.47 万单 Claude API（几乎 0 差评），且提供自动发 Key + 客户端配置脚本。
* **未穿透黑盒（严禁想当然！）**：
  * `rebind.zyyy.online` 内部换绑机制与真实单次成本**未穿透**（16688 自填成本中位 `¥5.50`）；
  * `EnmuAi` 的 `$0.09/1M` 标价远低于 Anthropic 官方最低 `cache_read` 价（`$0.30–$1.50/M`），其真实上游计费渠道与大包实际售价**未经买单实测**，切勿直接假设为“官方 API 稳赚 40–60%”。

---

## 四、给技术型卖家的「先实测、再押注」行动清单（拒绝想当然）

基于以上彻底挤干水分后的实证结论，作为懂开发的技术型卖家，最理性、最不交学费的推进顺序不是盲目铺 16 个品，而是**只押注 3 类「成本可验证、技术能形成真壁垒」的方向，且每项先用 ≤ ¥100 做 1 次零信任实测**：

1. **方向 1（立刻可算清账 · 低风险现金流底座）**：
   * **Google AI Pro 官方家庭组自动化 C 端零售 + 裂变**（**关键前提**：直接卖 C 端 `¥60–90/席`，不要去 16688 卷 `¥42` 批发！实测 1 个 `$20` 母号拉满 5 席跑满 30 天的掉组率与邀请上限，算清真实净利后再放大）；
   * **高信用主域 + 零售后 CPS 底座**（阿里云百炼 `35–45%`、银河录像局/环球巴士 `5–20%`、数码荔枝 `5–20%`、VPS `15–22%` 循环），直接用你仓内现成 [`tools/web_tools`](file:///w:/project/python_project/virtual_shop/tools/web_tools) 承接搜索与工具流量，**0 成本、0 赔付**。
2. **方向 2（用 ≤ ¥100 做 3 个高潜力赛道的「真相验单」，谁跑通账本就复刻谁）**：
   * **验单 A（¥10）**：买 1 张 `rebind.zyyy.online` `RB-` 卡密实测 ChatGPT 免原邮换绑——看清底层流程与真实成本，若确为纯低成本协议，趁现在全网只有 3 家供货立刻切入；
   * **验单 B（¥15–25）**：买 1 份 Plati `EnmuAi` / `TornSeller` Claude API 套餐并用仓内 [`SELF_VERIFICATION_LABS.md`](file:///w:/project/python_project/virtual_shop/supply/SELF_VERIFICATION_LABS.md) `LAB-04`（`veridrop` + `claude-detector`）验真身，同时实算 Digiseller 开店收款/提现全链损耗；若真能跑通「合规中转 + 一键客户端配置脚本」出海卖美元，客群复购极佳；
   * **验单 C（¥25）**：分别买 1 个 `G2G` `$0.80（¥5.34）` CapCut Pro 与 1 个 `kelie_faka` `¥20.25` 美区小火箭 Apple ID，实测 7 天存活率——若 7 天存活率 >90%，两者都存在已实证的 `¥12–17` 批零价差空间。
3. **方向 3（你当前已建成的「反重力过验」业务优化，不幻想暴利，死磕单次成本）**：
   * 不要去和低价无售后店铺拼 `¥13` 价格战；你的优势在已经写好的双端口级联（HK `aipax` → US `TextVerified`）+ 扫脸拦截 + 老卡冷却复用。建议在本地后台直接加一张**单单真实损益核算表**（按每笔订单精确记录实际消耗的 `aipax` 次数、新租 `$2.00` 美卡摊薄费与平台手续费），以真实账本为准决定定价与是否开放低价代理。

---

## 附：本次纠偏核验的原始一手依据索引

* 仓内真实成本/风控文档与实跑代码：[`ANTIGRAVITY_VERIFY_UPSTREAM_REPORT.md`](file:///w:/project/python_project/virtual_shop/supply/ANTIGRAVITY_VERIFY_UPSTREAM_REPORT.md)、[`FRAGILE_SERVICES_LIVENESS_MAP.md`](file:///w:/project/python_project/virtual_shop/supply/FRAGILE_SERVICES_LIVENESS_MAP.md)、[`SELF_VERIFICATION_LABS.md`](file:///w:/project/python_project/virtual_shop/supply/SELF_VERIFICATION_LABS.md)、[`GOOGLE_ECOSYSTEM_UPSTREAM_MAP.md`](file:///w:/project/python_project/virtual_shop/supply/GOOGLE_ECOSYSTEM_UPSTREAM_MAP.md)、[`PLATFORM_OPERATIONS_PLAYBOOK.md`](file:///w:/project/python_project/virtual_shop/channels/PLATFORM_OPERATIONS_PLAYBOOK.md)、[`tools/google_qr_sms/README.md`](file:///w:/project/python_project/virtual_shop/tools/google_qr_sms/README.md)、[`tools/google_qr_sms/textverified_sender.py`](file:///w:/project/python_project/virtual_shop/tools/google_qr_sms/textverified_sender.py)、[`supply/faka_16688.py`](file:///w:/project/python_project/virtual_shop/supply/faka_16688.py)、[`supply/ldxp_square.py`](file:///w:/project/python_project/virtual_shop/supply/ldxp_square.py)
* 实测原始日志与本次采集快照：`logs/textverified_sms.jsonl`、`logs/aipax_qr_verify_runs.jsonl`、`logs/auto_verify_audit.jsonl`、`scratch/m2_vs_m1_all_deltas.json`、`scratch/ldxp_top_shops_velocity.json`、`scratch/out_factcheck.txt`、`scratch/non16688_deep_teardown.json`
