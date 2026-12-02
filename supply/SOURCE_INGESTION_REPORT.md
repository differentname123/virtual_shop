# 上游数据源横向对比与监测档案 (`SOURCE_INGESTION_REPORT.md`)

> **自动更新时间（UTC）**：`2026-12-02T23:25:27+00:00`  
> **数据库**：`virtual_shop`（商品集合 `supply_offers` / 状态集合 `supply_sources` / 运行审计 `supply_runs`）  
> **复盘日志**：`logs/supply_sync.log`（可读摘要，自动滚动） · `logs/supply_runs.jsonl`（逐轮逐源结构化明细）

---

## 一、总体快照与最近拉取复盘

- **已入库活跃商品总数（`supply_offers`, `active=True`）**：**13885** 条（累计含下线 15342 条）
- **已纳入运行监控源数**：**37** 个（已配置 `ENABLED_SOURCES`：**37** 个 | 全库已注册适配器 **241** 个）
- **在库原始类目分布**：`sms_verify`: 4500 / `ai_subscription`: 3257 / `ai_api`: 2245 / `domain_ssl`: 956 / `account_goods`: 810 / `game_giftcard`: 547 / `software`: 425 / `plr_assets`: 413 / `digital_goods`: 269 / `vps_cloud`: 151 / `esim_travel`: 118 / `streaming_shared`: 112 / `gpu_compute`: 82

### 最近运行批次对比（`supply_runs`）

| Run ID | 开始时间 (UTC) | 源数 | 抓取总数 | 写入数 | 耗时 | 状态统计 | 异常告警源 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| `6405b118b9fa` | `2026-12-02T23:23:19` | 37 | 13807 | 13807 | 128136ms | `challenge_blocked:1, ok:36` | zhanghaoya |
| `d561a7601fe1` | `2026-12-02T23:12:19` | 36 | 13805 | 13805 | 121372ms | `ok:36` | 无 |
| `99a0d5b8e292` | `2026-12-02T22:43:03` | 18 | 10780 | 10705 | 60025ms | `challenge_blocked:2, ok:16` | zhanghaoya, gamsgo |
| `e4a075b0764b` | `2026-12-02T20:41:56` | 18 | 10779 | 10704 | 66738ms | `challenge_blocked:2, ok:16` | zhanghaoya, gamsgo |
| `75e0aee6b622` | `2026-12-02T18:40:57` | 18 | 10780 | 10705 | 58352ms | `challenge_blocked:2, ok:16` | zhanghaoya, gamsgo |
| `060e700fd956` | `2026-12-02T18:38:14` | 18 | 10779 | 10704 | 69360ms | `challenge_blocked:2, ok:16` | zhanghaoya, gamsgo |
| `69547efbb9f0` | `2026-12-02T18:30:44` | 18 | 10427 | 10352 | 55201ms | `challenge_blocked:2, error:7, ok:9` | ai_iq6, catcard, cccrad, qifeng_ai, zhanghao66, zhanghaoya, gamsgo, nf_video, plati_market |
| `2f30ec339760` | `2026-12-02T18:09:27` | 18 | 10819 | 10744 | 66796ms | `challenge_blocked:1, ok:17` | zhanghaoya |

---

## 二、数据源横向对比总表（便于自己横向比较）

| `source_id` | 平台名 | 分区 / 定位 | 采数协议 | 代理 | 最新状态 | 本轮(较上轮) | 在库活跃 | 耗时 | 价格与币种范围 | 异常/备注 |
| :--- | :--- | :--- | :--- | :---: | :--- | ---: | ---: | ---: | :--- | :--- |
| ★ `openprice` | OpenPrice (openprice.club) | 分区1 · `radar_reference` | `markdown_feed` | 否 | `ok` | 155 (+0) | 155 | 10040ms | CNY: 0.01 ~ 2930 (155条) | CNY: 0.01 ~ 2930 (155条) |
| ★ `aiapiprice` | 别买贵 (aiapiprice.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 4805 (+0) | 4805 | 29019ms | CNY: 0 ~ 3748.75 (4798条) | CNY: 0 ~ 3748.75 (4798条) |
| ★ `aiguangchang` | AI 广场 (aiguangchang.cn) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 123 (+0) | 123 | 33091ms | CNY: 0.08 ~ 12000 (123条) | CNY: 0.08 ~ 12000 (123条) |
| ★ `apppricelens` | AppPriceLens (apppricelens.com) | 分区1 · `radar_reference` | `html_parse` | 是 | `ok` | 12 (+0) | 12 | 8662ms | USD: 1.1 ~ 108.88 (12条) | USD: 1.1 ~ 108.88 (12条) |
| ★ `cccrad` | CC 卡网 (cccrad.uk) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 7 (+0) | 7 | 12813ms | CNY: 29.99 ~ 3100 (7条) | CNY: 29.99 ~ 3100 (7条) |
| ★ `ai_iq6` | IQ6 AI (ai.iq6.cn) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 10 (+0) | 10 | 12904ms | CNY: 1 ~ 3300 (10条) | CNY: 1 ~ 3300 (10条) |
| ★ `qifeng_ai` | 奇风 AI (shop.qifeng-ai.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 13 (+0) | 13 | 1681ms | CNY: 5 ~ 99999 (13条) | CNY: 5 ~ 99999 (13条) |
| ★ `catcard` | 猫咔 AI (catcard.uk) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 22 (+0) | 22 | 12209ms | CNY: 0.01 ~ 3150 (22条) | CNY: 0.01 ~ 3150 (22条) |
| ★ `zhanghao66` | 张号66 (www.zhanghao66.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 36 (+0) | 36 | 17050ms | CNY: 0.03 ~ 3080 (36条) | CNY: 0.03 ~ 3080 (36条) |
| ★ `onlyai` | OnlyAI (onlyai.pro) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 34 (+0) | 34 | 19414ms | CNY: 4.84 ~ 3199 (34条) | CNY: 4.84 ~ 3199 (34条) |
| ★ `dalooai` | DalooAI (dalooai.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 36 (+0) | 36 | 29171ms | CNY: 0.02 ~ 3200 (36条) | CNY: 0.02 ~ 3200 (36条) |
| ★ `lizhi` | 数码荔枝 (lizhi.shop) | 分区4 · `cps_affiliate` | `html_parse` | 否 | `ok` | 121 (+0) | 121 | 40052ms | CNY: 2 ~ 2409 (121条) | CNY: 2 ~ 2409 (121条) |
| ★ `mairuan` | 麦软网 (mairuan.com) | 分区4 · `cps_affiliate` | `html_parse` | 否 | `ok` | 115 (+0) | 115 | 65407ms | CNY: 19.9 ~ 4999 (115条) | CNY: 19.9 ~ 4999 (115条) |
| ★ `stacksocial` | StackSocial (stacksocial.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 86 (+0) | 86 | 4672ms | USD: 9.97 ~ 1999.99 (86条) | USD: 9.97 ~ 1999.99 (86条) |
| ★ `resellready` | ResellReady PLR (resellready.co) | 分区4 · `buyout_plr` | `json_api` | 是 | `ok` | 213 (+0) | 213 | 5341ms | USD: 0 ~ 499 (213条) | USD: 0 ~ 499 (213条) |
| ★ `systemdigitalstudio` | System Digital Studio (systemdigitalstudio.com) | 分区4 · `buyout_plr` | `json_api` | 是 | `ok` | 200 (+0) | 200 | 6666ms | USD: 6 ~ 386 (200条) | USD: 6 ~ 386 (200条) |
| ★ `driffle` | Driffle (driffle.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 110 (+2) | 142 | 59399ms | USD: 0.29 ~ 578.73 (109条) | USD: 0.29 ~ 578.73 (109条) |
| ★ `plati_market` | Plati.market / Digiseller (plati.io) | 分区7 · `resale_manual` | `json_api` | 是 | `ok` | 233 (+0) | 279 | 9982ms | USD: 0.04 ~ 198.79 (233条) | USD: 0.04 ~ 198.79 (233条) |
| ★ `bitrefill` | Bitrefill (bitrefill.com) | 分区7 · `resale_manual` | `json_api` | 是 | `ok` | 202 (+0) | 202 | 74496ms | AED: 3 ~ 100 (7条) \| ARS: 10 ~ 10 (1条) \| AUD... | AED: 3 ~ 100 (7条) \| ARS: 10 ~ 10 (1条) \| AUD: 1 ~ 20 (6条) \| BRL: 1 ~ 1 (1条) \| C... |
| ★ `eldorado` | Eldorado.gg (eldorado.gg) | 分区7 · `resale_manual` | `json_api` | 是 | `ok` | 100 (+0) | 100 | 5025ms | USD: 0.5 ~ 399.9 (100条) | USD: 0.5 ~ 399.9 (100条) |
| ★ `nf_video` | 银河录像局 (nf.video) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 29 (+0) | 29 | 1816ms | CNY: 1 ~ 7100 (29条) | CNY: 1 ~ 7100 (29条) |
| ★ `goingbus` | 环球巴士 (goingbus.com) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 53 (+0) | 53 | 2174ms | CNY: 8.88 ~ 999.99 (53条) | CNY: 8.88 ~ 999.99 (53条) |
| ★ `gamsgo` | GamsGo (gamsgo.com) | 分区5 · `cps_affiliate` | `html_parse` | 否 | `ok` | 40 (+0) | 40 | 2707ms | KRW: 398 ~ 96833 (40条) | KRW: 398 ~ 96833 (40条) |
| ★ `vultr` | Vultr (vultr.com) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 100 (+0) | 100 | 3091ms | USD: 0 ~ 45696 (100条) | USD: 0 ~ 45696 (100条) |
| ★ `bandwagonhost` | 搬瓦工 BandwagonHost (bwh81.net) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 51 (+0) | 51 | 2183ms | USD: 19.99 ~ 1889.99 (51条) | USD: 19.99 ~ 1889.99 (51条) |
| ★ `porkbun` | Porkbun 域名 (porkbun.com) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 900 (+0) | 900 | 12450ms | USD: 1.03 ~ 516.22 (900条) | USD: 1.03 ~ 516.22 (900条) |
| ★ `gogetssl` | GoGetSSL (gogetssl.com) | 分区6 · `resale_api` | `html_parse` | 是 | `ok` | 56 (+0) | 56 | 5446ms | USD: 1 ~ 982.24 (56条) | USD: 1 ~ 982.24 (56条) |
| ★ `airalo` | Airalo eSIM (airalo.com) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 118 (+0) | 118 | 8675ms | USD: 4 ~ 69 (118条) | USD: 4 ~ 69 (118条) |
| ★ `fivesim` | 5sim 接码 (5sim.net) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 2500 (+0) | 2500 | 4659ms | USD: 0.0081 ~ 8.5 (2500条) | USD: 0.0081 ~ 8.5 (2500条) |
| ★ `grizzlysms` | GrizzlySMS (grizzlysms.com) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 2000 (+0) | 2000 | 3757ms | USD: 0.0056 ~ 22.5 (2000条) | USD: 0.0056 ~ 22.5 (2000条) |
| ★ `zhanghaoya` | 账号鸭 (zhanghaoya.com) | 分区1 · `resale_api` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 0 | 762ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `openrouter` | OpenRouter (openrouter.ai) | 分区5 · `tool_backend` | `json_api` | 是 | `ok` | 444 (+0) | 444 | 1201ms | USD: 0.007 ~ 30 (444条) | USD: 0.007 ~ 30 (444条) |
| ★ `deepinfra` | DeepInfra (deepinfra.com) | 分区5 · `tool_backend` | `json_api` | 是 | `ok` | 407 (+0) | 407 | 2627ms | USD: 0.0002 ~ 120 (407条) | USD: 0.0002 ~ 120 (407条) |
| ★ `happyapi` | Happy API (happyapi.org) | 分区5 · `resale_api` | `json_api` | 否 | `ok` | 343 (+0) | 343 | 1466ms | CNY: 0.005 ~ 15 (343条) | CNY: 0.005 ~ 15 (343条) |
| ★ `siliconflow` | 硅基流动 (siliconflow.cn) | 分区5 · `tool_backend` | `html_parse` | 否 | `ok` | 51 (+0) | 51 | 14169ms | CNY: 0 ~ 12 (51条) | CNY: 0 ~ 12 (51条) |
| ★ `runpod` | RunPod GPU 云 (runpod.io) | 分区5 · `radar_reference` | `json_api` | 是 | `ok` | 47 (+0) | 47 | 1393ms | USD: 0.12 ~ 6.94 (47条) | USD: 0.12 ~ 6.94 (47条) |
| ★ `vast_ai` | Vast.ai GPU 算力市场 (vast.ai) | 分区5 · `cps_affiliate` | `json_api` | 是 | `ok` | 35 (+0) | 35 | 2368ms | USD: 0.0801 ~ 6.9356 (35条) | USD: 0.0801 ~ 6.9356 (35条) |

---

## 三、异常监测与拦截告警详情

- **`zhanghaoya`**（账号鸭 (zhanghaoya.com)）：状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge
  - 处理参考：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。

---

## 四、各已接入源详细档案（字段覆盖率与真实样本对照）

### `openprice` — OpenPrice (openprice.club)

- **官网**：https://openprice.club | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:32+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`markdown_feed` | **耗时**：`10040 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:32+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **155** 条（较上轮 +0），库内活跃 **155** 条
- **价格与币种**：CNY: 0.01 ~ 2930 (155条)
- **类目**：`account_goods`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 12.9%, `summary` 100.0%, `shop_name` 39.4%, `specs` 100.0%
- **采集实况**：解析 /md/index.md（61 个主品种）+ 43 个订阅详情页，共 155 条报价
- **真实样本对照（前 3 条）**：
  - `b5d3be969987e75e` | GPT Plus | `CNY 11.88` | 质保=`-` | https://openprice.club/subscriptions/gpt-plus
  - `b913bf77756b2b16` | GPT Pro 100 | `CNY 369.0` | 质保=`-` | https://openprice.club/subscriptions/gpt-pro-100
  - `4854360063f345f1` | GPT Pro 200 | `CNY 594.0` | 质保=`-` | https://openprice.club/subscriptions/gpt-pro-200
- **源头背景说明**：聚合 1,950+ 家第三方卡网 AI 订阅报价；含低价成品号与代充，须与实名资产隔离使用。

### `aiapiprice` — 别买贵 (aiapiprice.com)

- **官网**：https://aiapiprice.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`29019 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4805** 条（较上轮 +0），库内活跃 **4805** 条
- **价格与币种**：CNY: 0 ~ 3748.75 (4798条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 99.9%, `currency` 99.9%, `url` 100.0%, `in_stock` 99.1%, `warranty` 34.4%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：抓取 59 个干净品类 JSON + 564 家 API 中转站，共 4805 条实时报价（失败 SKU: 0）
- **真实样本对照（前 3 条）**：
  - `sku:antigravity:1209ece98ede6034` | 反重力antigravity 24小时自助代过 不能过谷歌登陆二维码，在拍错直接不退款（只过反重力扫码） | `CNY 5.5` | 质保=`-` | https://pay.ldxp.cn/shop/mmdou
  - `sku:antigravity:92f09d331e8ab1b2` | 反重力antigravity 24小时自助代过 不能过谷歌登陆二维码，在拍错直接不退款（只过反重力扫码） | `CNY 6.0` | 质保=`-` | https://pay.ldxp.cn/shop/Loong
  - `sku:antigravity:7424d0d805059a02` | 反重力antigravity 24小时自助代过 不能过谷歌登陆二维码，在拍错直接不退款（只过反重力扫码） | `CNY 6.0` | 质保=`-` | https://pay.ldxp.cn/shop/YZTO4V0G
- **源头背景说明**：官方提供 /api/index.json、/data/<sku>.json（48 个干净品类）与 /api/relays.json（568 家中转站）。

### `aiguangchang` — AI 广场 (aiguangchang.cn)

- **官网**：https://www.aiguangchang.cn | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`33091 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **123** 条（较上轮 +0），库内活跃 **123** 条
- **价格与币种**：CNY: 0.08 ~ 12000 (123条)
- **类目**：`ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /price-check/query 实测 5 组关键词 + /sites 站点目录，去重入库 123 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）
- **真实样本对照（前 3 条）**：
  - `9dc1bd85ca853c8c` | Chatgpt Free 普号(hotmail 含快捷取件) | `CNY 0.3` | 质保=`-` | https://www.aiguangchang.cn/site/20
  - `f9b9cbbdd17fd79f` | GPT UPI提链 ⚠️ 無掃碼渠道請勿下單！ | `CNY 3.0` | 质保=`-` | https://www.aiguangchang.cn/site/45
  - `1e487d4ea7c8efea` | ChatGPT普号 高质量手工注册老号 | `CNY 10.0` | 质保=`-` | https://www.aiguangchang.cn/site/12
- **源头背景说明**：32 个 AI 代充/账号卡网实时比价 + 收录站点导航。

### `apppricelens` — AppPriceLens (apppricelens.com)

- **官网**：https://apppricelens.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`8662 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **12** 条（较上轮 +0），库内活跃 **12** 条
- **价格与币种**：USD: 1.1 ~ 108.88 (12条)
- **类目**：`ai_subscription`, `digital_goods`, `software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 AppPriceLens 解析 12 款核心 AI/效率工具的全球最低官方区与折合美元价
- **真实样本对照（前 3 条）**：
  - `chatgpt-6448311069` | ChatGPT（全球最低 🇮🇩 Indonesia Asia） | `USD 4.09` | 质保=`-` | https://apppricelens.com/app/chatgpt-6448311069
  - `claude-by-anthropic-6473753684` | Claude by Anthropic（全球最低 🇮🇩 Indonesia Asia） | `USD 108.88` | 质保=`-` | https://apppricelens.com/app/claude-by-anthropic-6473753684
  - `google-gemini-6477489729` | Google Gemini（全球最低 🇰🇷 South Korea Asia） | `USD 1.51` | 质保=`-` | https://apppricelens.com/app/google-gemini-6477489729
- **源头背景说明**：全球 50+ 国家 App Store 订阅真实最低价区对照基准，自动识别 ChatGPT/Claude/Grok/Notion/Shadowrocket 最便宜国家。

### `cccrad` — CC 卡网 (cccrad.uk)

- **官网**：https://cccrad.uk | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12813 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **7** 条（较上轮 +0），库内活跃 **7** 条
- **价格与币种**：CNY: 29.99 ~ 3100 (7条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 7 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `8` | 官方充值/正价代充 Go CDK 埃区 24小时自动充值 质保订阅 | `CNY 29.99` | 质保=`-` | https://cccrad.uk/products/gpt-go-egypt
  - `1` | 官方充值/正价代充 Plus CDK 菲区 24小时自动充值 质保订阅 | `CNY 109.0` | 质保=`-` | https://cccrad.uk/products/gpt-plus
  - `4` | ChatGPT Plus 独享成品号｜账号＋充值卡密｜30天订阅保障 | `CNY 88.0` | 质保=`-` | https://cccrad.uk/products/gptCph
- **源头背景说明**：Dujiao-Next 公开接口直连；ChatGPT Plus 菲区 24h 自动官充 ¥109 / Pro 10x / Pro 25x 智利源头厂。

### `ai_iq6` — IQ6 AI (ai.iq6.cn)

- **官网**：https://ai.iq6.cn | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12904 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **10** 条（较上轮 +0），库内活跃 **10** 条
- **价格与币种**：CNY: 1 ~ 3300 (10条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 10 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `7` | ChatGPT Go 卡充埃及区全自动 | `CNY 28.98` | 质保=`-` | https://ai.iq6.cn/products/gptgo
  - `1` | 【菲区官充】ChatGPT Plus 月卡｜质保30天｜新开/续费均可｜自动发货 | `CNY 110.0` | 质保=`-` | https://ai.iq6.cn/products/chatgpt-plus-monthly
  - `4` | 【智利区官充】ChatGPT Pro100(10x) 月卡｜质保30天｜新开/续费均可｜自动发货 | `CNY 620.0` | 质保=`-` | https://ai.iq6.cn/products/chatgpt-pro5xz-monthly
- **源头背景说明**：Dujiao-Next 公开接口直连；GPT Go 埃及 ¥28.98 / Plus 菲区 ¥110 / Pro100 智利 ¥620 / Codex 接码 ¥1。

### `qifeng_ai` — 奇风 AI (shop.qifeng-ai.com)

- **官网**：https://shop.qifeng-ai.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:32+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1681 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:32+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **13** 条（较上轮 +0），库内活跃 **13** 条
- **价格与币种**：CNY: 5 ~ 99999 (13条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 13 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `11` | AI 订阅商城分销代理资格 | `CNY 20.0` | 质保=`-` | https://shop.qifeng-ai.com/products/reseller-access
  - `34` | Gemini Ultra 20x iOS礼品卡｜仅限Free账号充值！ | `CNY 760.0` | 质保=`-` | https://shop.qifeng-ai.com/products/gemini-ultra-20x-ios
  - `30` | Claude Pro 封号质保澳洲成品号（免KYC·实卡订阅·独享） | `CNY 384.0` | 质保=`-` | https://shop.qifeng-ai.com/products/claude-pro-au-account
- **源头背景说明**：Dujiao-Next 公开接口直连；Claude KYC Persona ¥100 / Portal 门户 ¥200 / 分销代理资格。

### `catcard` — 猫咔 AI (catcard.uk)

- **官网**：https://catcard.uk | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12209 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **22** 条（较上轮 +0），库内活跃 **22** 条
- **价格与币种**：CNY: 0.01 ~ 3150 (22条)
- **类目**：`account_goods`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 27.3%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 catcard.uk /api/products 拉取 22 个现货 AI 商品与代理资格
- **真实样本对照（前 3 条）**：
  - `44` | 【人机邮箱】普号22-24年（需申诉） | `CNY 1.5` | 质保=`-` | https://catcard.uk/products/44
  - `46` | 【GPT】Plus 一个月官方直充（质保订阅） | `CNY 125.0` | 质保=`-` | https://catcard.uk/products/46
  - `60` | 【短效接码】OpenAI Codex 接码 | `CNY 1.5` | 质保=`无售后` | https://catcard.uk/products/60
- **源头背景说明**：Claude 过 KYC 独享普号 ¥90 / 代过 ¥100 / Gemini / GPT 源头厂，站内直接支持代理资格开通。

### `zhanghao66` — 张号66 (www.zhanghao66.com)

- **官网**：https://www.zhanghao66.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:34+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`17050 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:34+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **36** 条（较上轮 +0），库内活跃 **36** 条
- **价格与币种**：CNY: 0.03 ~ 3080 (36条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 15 个分类、去重后 36 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `513` | 🔥Gemini正规充值pro1个月成品账号（ 本店唯一100%可用 Gemini4） | `CNY 45.0` | 质保=`-` | https://www.zhanghao66.com/item/513
  - `515` | CapCut（国际剪映）个人版 pro 账号 1 个月会员 | `CNY 10.0` | 质保=`-` | https://www.zhanghao66.com/item/515
  - `16` | Gemini Pro【成品账号｜基本不可使用反重力/基本能用最新模型/不承诺会员时长，只承诺有 Gemini pro标识】 | `CNY 26.0` | 质保=`-` | https://www.zhanghao66.com/item/16
- **源头背景说明**：ACG-Faka 免登 JSON 接口；主售 Gemini/GPT/Claude/海外订阅，主域须走 www.zhanghao66.com（裸域可能触发连接重置），须物理隔离。

### `onlyai` — OnlyAI (onlyai.pro)

- **官网**：https://onlyai.pro | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:31+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`19414 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:31+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **34** 条（较上轮 +0），库内活跃 **34** 条
- **价格与币种**：CNY: 4.84 ~ 3199 (34条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 12 个分类、去重后 34 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `16` | Gemini Pro【成品账号｜基本不可使用反重力/基本能用最新模型/不承诺会员时长，只承诺有 Gemini pro标识】 | `CNY 35.0` | 质保=`-` | https://onlyai.pro/item/16
  - `46` | Claude pro【官方直充｜月卡｜风控变低，但请看清楚商品介绍】 | `CNY 148.0` | 质保=`-` | https://onlyai.pro/item/46
  - `51` | GPT PLUS【官方直充｜月卡｜质保30天订阅】 | `CNY 119.0` | 质保=`-` | https://onlyai.pro/item/51
- **源头背景说明**：ACG-Faka 免登 JSON 接口；支持 0.01 元开分站代理自动发卡，须物理隔离。

### `dalooai` — DalooAI (dalooai.com)

- **官网**：https://dalooai.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:28+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`29171 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:28+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **36** 条（较上轮 +0），库内活跃 **36** 条
- **价格与币种**：CNY: 0.02 ~ 3200 (36条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 13 个分类、去重后 36 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `16` | Gemini Pro【成品账号｜基本不可使用反重力/基本能用最新模型/不承诺会员时长，只承诺有 Gemini pro标识】 | `CNY 32.0` | 质保=`-` | https://dalooai.com/item/16
  - `46` | Claude pro【官方直充｜月卡｜风控变低，但请看清楚商品介绍】 | `CNY 138.0` | 质保=`-` | https://dalooai.com/item/46
  - `51` | GPT PLUS【官方直充｜月卡｜质保30天订阅】 | `CNY 125.0` | 质保=`-` | https://dalooai.com/item/51
- **源头背景说明**：ACG-Faka 免登 JSON 接口；主售 AI 账号与代充，须物理隔离。

### `lizhi` — 数码荔枝 (lizhi.shop)

- **官网**：https://lizhi.shop | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:43+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`40052 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:43+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **121** 条（较上轮 +0），库内活跃 **121** 条
- **价格与币种**：CNY: 2 ~ 2409 (121条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从数码荔枝首页及 10 个分类分页抓取 121 款软件（其中 121 款已补齐完整详情与规格表）
- **真实样本对照（前 3 条）**：
  - `adguard` | AdGuard | `CNY 30.0` | 质保=`-` | https://lizhi.shop/products/adguard
  - `parallels-desktop` | Parallels Desktop 27 | `CNY 274.0` | 质保=`-` | https://lizhi.shop/products/parallels-desktop
  - `microsoft-365` | Microsoft 365 拼车 | `CNY 99.0` | 质保=`-` | https://lizhi.shop/products/microsoft-365
- **源头背景说明**：国内头部正版软件商城，union.lizhi.shop 联盟支持 5%~20% CPS（严禁自买返利）。

### `mairuan` — 麦软网 (mairuan.com)

- **官网**：https://www.mairuan.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:48+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`65407 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:48+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **115** 条（较上轮 +0），库内活跃 **115** 条
- **价格与币种**：CNY: 19.9 ~ 4999 (115条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从麦软网首页及 6 个栏目页解析 115 款软件报价（其中 115 款已补齐完整参数与介绍）
- **真实样本对照（前 3 条）**：
  - `27b3a584b69ede5e` | Fences 6 桌面图标自动整理 - 单设备永久版 + Win | `CNY 59.0` | 质保=`-` | https://www.mairuan.com/fences/1770186550776.html
  - `6e69fbfc311e4a52` | FSCapture - 专业级截屏工具 支持滚动截图 创建GIF动图 | `CNY 49.0` | 质保=`-` | https://www.mairuan.com/faststonecapture/1656403395111.html
  - `86507dd66ae43a6e` | LaunchOS Pro【Mac 1 设备永久版】 | `CNY 36.0` | 质保=`-` | https://www.mairuan.com/launchos/1788510262570.html
- **源头背景说明**：国内老牌正版软件商城；需标准浏览器 UA。

### `stacksocial` — StackSocial (stacksocial.com)

- **官网**：https://www.stacksocial.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:51+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`4672 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:51+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **86** 条（较上轮 +0），库内活跃 **86** 条
- **价格与币种**：USD: 9.97 ~ 1999.99 (86条)
- **类目**：`account_goods`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 StackSocial 首页及 Software/AI 栏目解析 86 款正版特惠/买断商品
- **真实样本对照（前 3 条）**：
  - `microsoft-windows-11-pro-7` | Microsoft Windows 11 Pro | `USD 9.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-windows-11-pro-7
  - `microsoft-office-2024-professional-plus` | Microsoft Office 2024 Professional Plus for Windows: Lifetime License | `USD 39.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-office-2024-professional-plus
  - `adguard-family-plan-lifetime-subscription` | AdGuard Family Plan: Lifetime Subscription | `USD 14.97` | 质保=`-` | https://www.stacksocial.com/sales/adguard-family-plan-lifetime-subscription
- **源头背景说明**：欧美正版软件/VPN/AI 工具 1~2 折终身买断官方合作平台，信息差大且带 CPS 联盟。

### `resellready` — ResellReady PLR (resellready.co)

- **官网**：https://resellready.co | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:51+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`5341 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:51+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **213** 条（较上轮 +0），库内活跃 **213** 条
- **价格与币种**：USD: 0 ~ 499 (213条)
- **类目**：`plr_assets`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Shopify /products.json 获取 213 件商品
- **真实样本对照（前 3 条）**：
  - `10462458904715` | 12 Editable Resume Templates Bundle with PLR & MRR | Canva Resume Templates to Rebrand & Resell | `USD 18.72` | 质保=`-` | https://resellready.co/products/12-editable-resume-templates-bundle-with-plr-mrr-canva-resume-templates-to-rebrand-resell
  - `10446100988043` | Resell Ready Members Club: Rebrand Studio + Monthly PLR Vault | `USD 19.76` | 质保=`-` | https://resellready.co/products/resell-ready-members-club-rebrand-studio-monthly-plr-vault
  - `10439261192331` | Aesthetic Notion Life Planner 2027 | 365 Daily Pages, Goals, Budget & Bills Tracker | Digital Planner Template | `USD 17.68` | 质保=`-` | https://resellready.co/products/aesthetic-notion-life-planner-2027
- **源头背景说明**：海外 PLR/MRR 数字模板商店，原生支持 Shopify /products.json 全量拉取。

### `systemdigitalstudio` — System Digital Studio (systemdigitalstudio.com)

- **官网**：https://systemdigitalstudio.com | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:52+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`6666 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:52+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **200** 条（较上轮 +0），库内活跃 **200** 条
- **价格与币种**：USD: 6 ~ 386 (200条)
- **类目**：`plr_assets`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 98.5%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Shopify /products.json 获取 200 件商品
- **真实样本对照（前 3 条）**：
  - `15404975554738` | Health & Fitness Planner Bundle – MRR & PLR | `USD 40.0` | 质保=`-` | https://systemdigitalstudio.com/products/health-fitness-planner-bundle-mrr-plr
  - `15404973097138` | Business Notion Planner Bundle Pro | Business, Projects & Client Management | `USD 48.0` | 质保=`-` | https://systemdigitalstudio.com/products/business-notion-planner-bundle
  - `15404971327666` | Marketing Notion Planner Bundle Pro | Content, Instagram & Business Planner | `USD 48.0` | 质保=`-` | https://systemdigitalstudio.com/products/marketing-notion-planner-bundle
- **源头背景说明**：海外 PLR/MRR 模板商店，原生支持 Shopify /products.json 全量拉取。

### `driffle` — Driffle (driffle.com)

- **官网**：https://driffle.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:12+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`59399 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:12+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **110** 条（较上轮 +2），库内活跃 **142** 条
- **价格与币种**：USD: 0.29 ~ 578.73 (109条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 99.1%, `currency` 99.1%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 Driffle __NEXT_DATA__ 抽取 110 个游戏/礼品卡报价（其中 109 个已补齐详情与配置要求）
- **真实样本对照（前 3 条）**：
  - `1330985` | SHINOBI Art of Vengeance (Global) (PC) - Steam - Digital Key | `USD 1.58` | 质保=`-` | https://driffle.com/shinobi-art-of-vengeance-global-pc-steam-digital-key-p9936653
  - `801185` | 1 Random Steam Game - Grand (Global) (PC) - Steam - Digital Key | `USD 0.29` | 质保=`-` | https://driffle.com/1-grand-random-steam-game-pc-steam-digital-key-p9985439
  - `1059984` | Discord Nitro 3 Months Trial Subscription (Global) - Digital Key | `USD 0.49` | 质保=`-` | https://driffle.com/discord-nitro-3-months-trial-subscription-global-digital-key-p9890901
- **源头背景说明**：Next.js SSR 完整输出热销游戏 Key、订阅卡与礼品卡实时价格及返现率。

### `plati_market` — Plati.market / Digiseller (plati.io)

- **官网**：https://plati.market | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`9982 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **233** 条（较上轮 +0），库内活跃 **279** 条
- **价格与币种**：USD: 0.04 ~ 198.79 (233条)
- **类目**：`ai_subscription`, `game_giftcard`, `software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Digiseller search.ashx 检索 8 类核心关键词，入库 233 件商品
- **真实样本对照（前 3 条）**：
  - `3636620` | 24/7 | AUTO | Chat GPT 6 ASTRA | PLUS | PRO | CODEX | PERSONAL ACC | `USD 10.22` | 质保=`-` | https://plati.market/itm/3636620
  - `4306654` | 🚨[AUTO-ISSUE] | ChatGPT 6.2 PLUS | PRO X5 - X20 | GO | 1 MONTH | SUBSCRIPTION | CODE | `USD 5.41` | 质保=`-` | https://plati.market/itm/4306654
  - `4313142` | [AUTO 24/7] ChatGPT 6 PLUS 1M | GO | PRO | CODEX | SUBSCRIPTION 🚀 | `USD 5.04` | 质保=`-` | https://plati.market/itm/4313142
- **源头背景说明**：主站网页有 DDoS-Guard 盾，但官方 Digiseller search.ashx JSON 接口稳定可用；注意防黑卡找回。

### `bitrefill` — Bitrefill (bitrefill.com)

- **官网**：https://www.bitrefill.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:11+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`74496 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:11+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **202** 条（较上轮 +0），库内活跃 **202** 条
- **价格与币种**：AED: 3 ~ 100 (7条) | ARS: 10 ~ 10 (1条) | AUD: 1 ~ 20 (6条) | BRL: 1 ~ 1 (1条) | CAD: 1 ~ 1 (1条) | CHF: 10 ~ 75 (6条) | CLP: 4900 ~ 4900 (1条) | COP: 10000 ~ 25000 (4条) | CZK: 200 ~ 600 (2条) | DKK: 100 ~ 150 (2条) | EGP: 55 ~ 55 (1条) | EUR: 1 ~ 100 (56条) | GBP: 3 ~ 50 (10条) | HKD: 1 ~ 500 (9条) | HUF: 1200 ~ 7500 (2条) | IDR: 1 ~ 150000 (5条) | INR: 50 ~ 950 (5条) | JPY: 500 ~ 2000 (4条) | KRW: 8000 ~ 70000 (2条) | KWD: 5 ~ 5 (1条) | MXN: 100 ~ 1000 (7条) | MYR: 10 ~ 50 (2条) | NOK: 50 ~ 250 (4条) | NZD: 10 ~ 90 (4条) | PEN: 40 ~ 40 (1条) | PHP: 290 ~ 290 (1条) | PLN: 3 ~ 110 (9条) | QAR: 20 ~ 20 (1条) | RON: 30 ~ 50 (2条) | SAR: 1 ~ 100 (6条) | SGD: 5 ~ 30 (3条) | THB: 50 ~ 1000 (3条) | TRY: 25 ~ 500 (3条) | TWD: 30 ~ 30 (1条) | USD: 1 ~ 55 (22条) | UYU: 210 ~ 210 (1条) | VND: 132500 ~ 132500 (1条) | ZAR: 50 ~ 250 (4条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 99.5%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Bitrefill /api/omni 抓取 202 条数字礼品卡（其中 202 条已补齐兑换步骤与使用条款）
- **真实样本对照（前 3 条）**：
  - `steam-india` | Steam India | `INR 130.0` | 质保=`-` | https://www.bitrefill.com/buy/steam-india/
  - `steam-vietnam` | Steam Vietnam | `VND 132500.0` | 质保=`-` | https://www.bitrefill.com/buy/steam-vietnam/
  - `steam-united-arab-emirates` | Steam United Arab Emirates | `AED 20.0` | 质保=`-` | https://www.bitrefill.com/buy/steam-united-arab-emirates/
- **源头背景说明**：全球主流礼品卡与预付卡平台，/api/omni 公开返回结构化商品与面额区间。

### `eldorado` — Eldorado.gg (eldorado.gg)

- **官网**：https://www.eldorado.gg | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:14+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`5025 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:14+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **100** 条（较上轮 +0），库内活跃 **100** 条
- **价格与币种**：USD: 0.5 ~ 399.9 (100条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：通过 Eldorado /api/flexibleOffers 获取 100 条实时游戏/数字交易报价
- **真实样本对照（前 3 条）**：
  - `13650601-4274-49e9-fcf7-08df4c607465` | [Fortnite] 151 Skins Reaper | `USD 79.9` | 质保=`-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/13650601-4274-49e9-fcf7-08df4c607465
  - `a1a105ee-229e-4957-4d17-08df504d1af8` | [Fortnite] 1 Skins + Reaper | `USD 17.99` | 质保=`-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/a1a105ee-229e-4957-4d17-08df504d1af8
  - `fa532cd5-d32e-453b-55d6-08df4c6072a8` | [Fortnite] 142 Skins Reaper | `USD 79.9` | 质保=`-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/fa532cd5-d32e-453b-55d6-08df4c6072a8
- **源头背景说明**：海外数字游戏账号/点卡交易平台，/api/flexibleOffers 免登直接返回实时报价（美元）。

### `nf_video` — 银河录像局 (nf.video)

- **官网**：https://nf.video | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1816 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:59+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **29** 条（较上轮 +0），库内活跃 **29** 条
- **价格与币种**：CNY: 1 ~ 7100 (29条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 nf.video 公开商品 API 获取 29 个虚拟商品 SKU（价格已按分->元折算）
- **真实样本对照（前 3 条）**：
  - `1` | 银河录像局 - Netflix | `CNY 99.0` | 质保=`-` | https://nf.video/product/netflix/
  - `18` | 银河录像局 - GPT Plus | `CNY 29.0` | 质保=`-` | https://nf.video/product/gpt-plus/
  - `26` | 银河录像局 - Midjourney | `CNY 260.0` | 质保=`-` | https://nf.video/product/midjourney/
- **源头背景说明**：流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。

### `goingbus` — 环球巴士 (goingbus.com)

- **官网**：https://cn.goingbus.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:57+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`2174 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:57+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **53** 条（较上轮 +0），库内活跃 **53** 条
- **价格与币种**：CNY: 8.88 ~ 999.99 (53条)
- **类目**：`ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过环球巴士 /best/seller + 7 个分类接口获取 53 条实时合租报价
- **真实样本对照（前 3 条）**：
  - `2` | 环球巴士 - Netflix | `CNY 29.99` | 质保=`-` | https://cn.goingbus.com/
  - `39` | 环球巴士 - ChatGPT Plus充值 | `CNY 218.88` | 质保=`-` | https://cn.goingbus.com/
  - `35` | 环球巴士 - Apple ID | `CNY 15.88` | 质保=`-` | https://cn.goingbus.com/
- **源头背景说明**：海外流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。

### `gamsgo` — GamsGo (gamsgo.com)

- **官网**：https://www.gamsgo.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:56+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2707 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:56+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **40** 条（较上轮 +0），库内活跃 **40** 条
- **价格与币种**：KRW: 398 ~ 96833 (40条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 GamsGo SSR __NUXT_DATA__ 解码 40 个高性价比 AI/流媒体合租方案
- **真实样本对照（前 3 条）**：
  - `youtube` | GamsGo - YouTube | `KRW 5532.0` | 质保=`-` | https://www.gamsgo.com/sid/youtube
  - `chatgpt` | GamsGo - ChatGPT | `KRW 6407.0` | 质保=`-` | https://www.gamsgo.com/sid/chatgpt
  - `disneyplus` | GamsGo - Disney+ | `KRW 4590.0` | 质保=`-` | https://www.gamsgo.com/sid/disneyplus
- **源头背景说明**：全球头部 AI 与流媒体合租平台（直连可正常返回 Nuxt SSR，代理节点易触发 Cloudflare 403）。

### `vultr` — Vultr (vultr.com)

- **官网**：https://www.vultr.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:09+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3091 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:09+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **100** 条（较上轮 +0），库内活跃 **100** 条
- **价格与币种**：USD: 0 ~ 45696 (100条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Vultr 官方 /v2/plans API 获取 100 个 VPS 规格
- **真实样本对照（前 3 条）**：
  - `vc2-1c-0.5gb-free` | Vultr vc2-1c-0.5gb-free (1 vCPU / 512MB RAM / 10GB SSD) | `USD 0.0` | 质保=`-` | https://www.vultr.com/pricing/
  - `vc2-1c-0.5gb-v6` | Vultr vc2-1c-0.5gb-v6 (1 vCPU / 512MB RAM / 10GB SSD) | `USD 2.5` | 质保=`-` | https://www.vultr.com/pricing/
  - `vc2-1c-0.5gb` | Vultr vc2-1c-0.5gb (1 vCPU / 512MB RAM / 10GB SSD) | `USD 3.5` | 质保=`-` | https://www.vultr.com/pricing/
- **源头背景说明**：官方公开 /v2/plans 无需密钥即可读取全部 VPS 套餐配置与价格。

### `bandwagonhost` — 搬瓦工 BandwagonHost (bwh81.net)

- **官网**：https://bwh81.net/cart.php | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:01+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2183 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:01+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **51** 条（较上轮 +0），库内活跃 **51** 条
- **价格与币种**：USD: 19.99 ~ 1889.99 (51条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 51 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `2836ef7ce40bdc04` | 40G KVM - PROMO VPS | `USD 52.99` | 质保=`-` | https://bwh81.net/cart.php
  - `1151ae1357a7edf6` | 80G KVM - PROMO VPS | `USD 19.99` | 质保=`-` | https://bwh81.net/cart.php
  - `4c0b2145d0de5ab0` | 160G KVM - PROMO VPS | `USD 39.99` | 质保=`-` | https://bwh81.net/cart.php
- **源头背景说明**：22% 循环佣金，$0.01 起提，个人免网站免 KYC 直开。

### `porkbun` — Porkbun 域名 (porkbun.com)

- **官网**：https://porkbun.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:08+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12450 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:08+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **900** 条（较上轮 +0），库内活跃 **900** 条
- **价格与币种**：USD: 1.03 ~ 516.22 (900条)
- **类目**：`domain_ssl`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Porkbun 公开 JSON API 拉取 900 个域名后缀价格
- **真实样本对照（前 3 条）**：
  - `ws` | .ws 域名注册/续费 (Porkbun) | `USD 22.97` | 质保=`-` | https://porkbun.com/tld/ws
  - `mx` | .mx 域名注册/续费 (Porkbun) | `USD 35.57` | 质保=`-` | https://porkbun.com/tld/mx
  - `com.mx` | .com.mx 域名注册/续费 (Porkbun) | `USD 11.33` | 质保=`-` | https://porkbun.com/tld/com.mx
- **源头背景说明**：免认证公开 JSON 接口返回全部 TLD 的首年注册、续费、转入与优惠价格。

### `gogetssl` — GoGetSSL (gogetssl.com)

- **官网**：https://www.gogetssl.com/ssl-certificates/ | **定位**：`resale_api` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:03+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`5446 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:03+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **56** 条（较上轮 +0），库内活跃 **56** 条
- **价格与币种**：USD: 1 ~ 982.24 (56条)
- **类目**：`domain_ssl`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 56 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `4cb4e48fbf6b90a8` | Sectigo ACME Certificate-as-a-Service | `USD 25.0` | 质保=`-` | https://www.gogetssl.com/dv-ssl/acme-caas/
  - `36e1916bfe6c9278` | GoGetSSL Domain SSL | `USD 24.0` | 质保=`-` | https://www.gogetssl.com/dv-ssl/domain-ssl/
  - `42c3ddda2773e972` | GeoTrust DV Plan + Automate | `USD 89.98` | 质保=`-` | https://www.gogetssl.com/dv-ssl/geotrust-automate/
- **源头背景说明**：完整 RESTful API + WHMCS 插件支持自动下单签发证书；抓 /dv-ssl/ /ov-ssl/ /ev-ssl/ /wildcard-ssl/ 价格表。

### `airalo` — Airalo eSIM (airalo.com)

- **官网**：https://www.airalo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:01+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`8675 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:01+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **118** 条（较上轮 +0），库内活跃 **118** 条
- **价格与币种**：USD: 4 ~ 69 (118条)
- **类目**：`esim_travel`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Airalo /api/v2/countries 抓取 15 个热门国家/地区共 118 个 eSIM 套餐
- **真实样本对照（前 3 条）**：
  - `22940` | Airalo 韩国 eSIM - 2 GB - 15 天 | `USD 7.0` | 质保=`-` | https://www.airalo.com/south-korea-esim
  - `22942` | Airalo 韩国 eSIM - 1 GB - 7 天 | `USD 4.0` | 质保=`-` | https://www.airalo.com/south-korea-esim
  - `22944` | Airalo 韩国 eSIM - 3 GB - 30 天 | `USD 9.0` | 质保=`-` | https://www.airalo.com/south-korea-esim
- **源头背景说明**：全球主流旅游 eSIM（10% CPS）；官方 /api/v2/countries 免鉴权直接返回各地套餐价与流量。

### `fivesim` — 5sim 接码 (5sim.net)

- **官网**：https://5sim.net | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:02+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`4659 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:02+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2500** 条（较上轮 +0），库内活跃 **2500** 条
- **价格与币种**：USD: 0.0081 ~ 8.5 (2500条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 5sim 全量接口聚合出 33932 条有货通道（币种已核准为 USD），入库前 2500 条
- **真实样本对照（前 3 条）**：
  - `google:canada` | 5sim [google] @ canada | `USD 0.115` | 质保=`-` | https://5sim.net/free
  - `discord:canada` | 5sim [discord] @ canada | `USD 0.06` | 质保=`-` | https://5sim.net/free
  - `twitter:canada` | 5sim [twitter] @ canada | `USD 0.0192` | 质保=`-` | https://5sim.net/free
- **源头背景说明**：支持全自动买号与收码 API；/v1/guest/prices 返回的 cost 实测单位为 USD（美元）。

### `grizzlysms` — GrizzlySMS (grizzlysms.com)

- **官网**：https://grizzlysms.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:07+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3757 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:07+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2000** 条（较上轮 +0），库内活跃 **2000** 条
- **价格与币种**：USD: 0.0056 ~ 22.5 (2000条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：GrizzlySMS getPrices 共 85587 条有货通道（币种已核准为 USD），保留高可用前 2000 条
- **真实样本对照（前 3 条）**：
  - `ds:87` | GrizzlySMS [ds] country=87 | `USD 0.03` | 质保=`-` | https://grizzlysms.com/prices
  - `go:28` | GrizzlySMS [go] country=28 | `USD 0.11` | 质保=`-` | https://grizzlysms.com/prices
  - `go:42` | GrizzlySMS [go] country=42 | `USD 0.11` | 质保=`-` | https://grizzlysms.com/prices
- **源头背景说明**：SMS-Activate 停运后主力替代；公开 getPrices 价格经对照官网实测单位为 USD（美元）。

### `zhanghaoya` — 账号鸭 (zhanghaoya.com)

- **官网**：https://www.zhanghaoya.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:43+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`762 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `1` 次 | 上次成功 `-` | 最近失败 `2026-12-02T23:23:43+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：主售海外社媒/邮箱/Google/Apple ID，属高敏灰区；有卡密提取 API (/store/ga/account)。

### `openrouter` — OpenRouter (openrouter.ai)

- **官网**：https://openrouter.ai/models | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1201 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:59+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **444** 条（较上轮 +0），库内活跃 **444** 条
- **价格与币种**：USD: 0.007 ~ 30 (444条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 OpenRouter /api/v1/models 完整拉取全部 444 个付费模型官方单价
- **真实样本对照（前 3 条）**：
  - `anthropic/claude-fable-5` | Anthropic: Claude Fable 5 | `USD 10.0` | 质保=`-` | https://openrouter.ai/anthropic/claude-fable-5
  - `anthropic/claude-fable-5.1` | Anthropic: Claude Fable 5.1 | `USD 10.0` | 质保=`-` | https://openrouter.ai/anthropic/claude-fable-5.1
  - `anthropic/claude-fable-5.1:batch` | Anthropic: Claude Fable 5.1 (batch) | `USD 5.0` | 质保=`-` | https://openrouter.ai/anthropic/claude-fable-5.1:batch
- **源头背景说明**：全球最大 LLM 路由聚合，/api/v1/models 公开全量模型按百万 Token 美元官方计价基准，兼容 OpenAI API。

### `deepinfra` — DeepInfra (deepinfra.com)

- **官网**：https://deepinfra.com/models | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:55+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`2627 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:55+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **407** 条（较上轮 +0），库内活跃 **407** 条
- **价格与币种**：USD: 0.0002 ~ 120 (407条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 DeepInfra /models/list 完整拉取 407 个付费模型多模态单价
- **真实样本对照（前 3 条）**：
  - `Lightricks/LTX-Reframe` | Lightricks/LTX-Reframe (DeepInfra) | `USD 0.1` | 质保=`-` | https://deepinfra.com/Lightricks/LTX-Reframe
  - `allenai/Olmo-3.1-32B-Instruct` | allenai/Olmo-3.1-32B-Instruct (DeepInfra) | `USD 0.2` | 质保=`-` | https://deepinfra.com/allenai/Olmo-3.1-32B-Instruct
  - `meta-llama/Llama-Guard-4-12B` | meta-llama/Llama-Guard-4-12B (DeepInfra) | `USD 0.18` | 质保=`-` | https://deepinfra.com/meta-llama/Llama-Guard-4-12B
- **源头背景说明**：全球低价开源大模型（Qwen/DeepSeek/Llama/FLUX/Whisper）推理 API，/models/list 公开全量单价与规格。

### `happyapi` — Happy API (happyapi.org)

- **官网**：https://happyapi.org | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1466 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **343** 条（较上轮 +0），库内活跃 **343** 条
- **价格与币种**：CNY: 0.005 ~ 15 (343条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已结合充值系数 ¥0.2/$1 拉取 HappyAPI 343 个模型真实人民币调用价
- **真实样本对照（前 3 条）**：
  - `claude-opus-5-5` | claude-opus-5-5 (HappyAPI) | `CNY 0.8` | 质保=`-` | https://happyapi.org/pricing
  - `claude-sonnet-5` | claude-sonnet-5 (HappyAPI) | `CNY 0.4` | 质保=`-` | https://happyapi.org/pricing
  - `gpt-5.3-codex-medium` | gpt-5.3-codex-medium (HappyAPI) | `CNY 0.35` | 质保=`-` | https://happyapi.org/pricing
- **源头背景说明**：站龄 817 天老牌 AI API 中转站，兼容 OpenAI 接口；须小额充测稳定性后再规模调用。

### `siliconflow` — 硅基流动 (siliconflow.cn)

- **官网**：https://siliconflow.cn/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:00+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`14169 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:00+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **51** 条（较上轮 +0），库内活跃 **51** 条
- **价格与币种**：CNY: 0 ~ 12 (51条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从硅基流动公开定价页解析 51 个模型单价
- **真实样本对照（前 3 条）**：
  - `e61242e2341d4403` | DeepSeek-V4.1-Flash | `CNY 2.0` | 质保=`-` | https://cloud.siliconflow.cn/models?target=deepseek-ai%2FDeepSeek-V4.1-Flash
  - `3153b2df7e7f9dfa` | DeepSeek-V4-Flash | `CNY 1.5` | 质保=`-` | https://cloud.siliconflow.cn/models?target=deepseek-ai%2FDeepSeek-V4-Flash
  - `ceb49c61fe86cc98` | DeepSeek-V4-Pro | `CNY 12.0` | 质保=`-` | https://cloud.siliconflow.cn/models?target=deepseek-ai%2FDeepSeek-V4-Pro
- **源头背景说明**：官网 /pricing 公开大模型每百万 Tokens 人民币定价；普通个人返佣主要抵扣站内额度。

### `runpod` — RunPod GPU 云 (runpod.io)

- **官网**：https://www.runpod.io | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:23:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1393 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:23:59+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **47** 条（较上轮 +0），库内活跃 **47** 条
- **价格与币种**：USD: 0.12 ~ 6.94 (47条)
- **类目**：`gpu_compute`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 RunPod GraphQL 获取 47 款有效 GPU 型号实时小时价
- **真实样本对照（前 3 条）**：
  - `bea0b3e3e9a93ffe` | RunPod MI300X (192GB) | `USD 0.5` | 质保=`-` | https://www.runpod.io/pricing
  - `8f6f0c39bd3dbe9c` | RunPod MI350X (294GB) | `USD 0.5` | 质保=`-` | https://www.runpod.io/pricing
  - `d23b32c4deb9a4f8` | RunPod A100 PCIe (80GB) | `USD 1.19` | 质保=`-` | https://www.runpod.io/pricing
- **源头背景说明**：普通推荐仅返平台 Credits（不可提现），但官方 GraphQL 实时公开全量 GPU 小时价适合做算力比价表。

### `vast_ai` — Vast.ai GPU 算力市场 (vast.ai)

- **官网**：https://vast.ai | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-02T23:24:00+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`2368 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-02T23:24:00+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **35** 条（较上轮 +0），库内活跃 **35** 条
- **价格与币种**：USD: 0.0801 ~ 6.9356 (35条)
- **类目**：`gpu_compute`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 64 条实时算力节点聚合为 35 种 GPU 规格报价
- **真实样本对照（前 3 条）**：
  - `ffda75e7a6a42544` | Vast.ai 1x GB10 | `USD 0.3496` | 质保=`-` | https://cloud.vast.ai/
  - `538d9b45948fa08f` | Vast.ai 1x H100 NVL | `USD 2.4741` | 质保=`-` | https://cloud.vast.ai/
  - `df1b70ca5c2da746` | Vast.ai 1x L40S | `USD 0.4689` | 质保=`-` | https://cloud.vast.ai/
- **源头背景说明**：被推荐人消费 3% 现金返佣；公开 /api/v0/bundles/ 实时返回 GPU 型号、显存、每小时美元价格。

---

## 五、未启用的其余备选/历史探测适配器索引（共 204 个）

| 分区 | `source_id` | 平台名 | 分级 | 说明 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `accsmarket` | AccsMarket (accsmarket.com) | `core_high_value` | 全球老牌社媒/邮箱/AI 账号批量采购市场，公开价格目录（实测 HTTP 200 882KB），须物理隔离。 |
| 1 | `aisou_pro` | Aisou 智充 (aisou.pro) | `core_high_value` | Grok+X+Cursor 三合一 Plus 月卡 ¥52；当前通过 aiapiprice 间接监控。 |
| 1 | `aixuvo` | 云际小铺 (aixuvo.top) | `core_high_value` | Grok Plus 月卡 ¥38；当前通过 openprice 间接监控。 |
| 1 | `burstpro` | BurstPro 智选商城 (burstpro.ai.online) | `core_high_value` | Claude Pro/Max 高库存自助直充 CDK ¥140；当前通过 openprice 间接监控。 |
| 1 | `ccdawang` | 大王 AI (ccdawang.win) | `core_high_value` | GPT Plus 菲区半价官充 ¥55 / 正价 ¥112 / Pro 5x 智利 ¥625（前端有 Cloudflare 盾，通过 aiapiprice... |
| 1 | `darkstore` | DarkStore (dark.shopping) | `core_high_value` | 俄区自动化批量账号发卡大市，支持 API 对接（实测 HTTP 200 743KB），须物理隔离。 |
| 1 | `firstmail` | FirstMail (firstmail.ltd) | `core_high_value` | 全球极低价 IMAP/OAuth 批发邮箱 API（$0.001~$0.01/个，实测 HTTP 200 42KB），须物理隔离。 |
| 1 | `geopriced` | GeoPriced (geopriced.com) | `core_high_value` | 全球订阅制服务（AI/流媒体/SaaS）跨国定价套利对比雷达（实测 HTTP 200 347KB）。 |
| 1 | `kaquanjishi` | 卡券集市 (kaquanjishi.com) | `commodity_excluded` | 主营肯德基/麦当劳/咖啡餐饮代下单等日常高频消费品（非高信息差稀缺虚拟品） |
| 1 | `kaquanwang` | 卡券网 (kaquanwang.cn) | `commodity_excluded` | 主营瓶盖发卡、常规视频会员与餐饮券等日常大路货，且含大量 0.01 元引流教程 |
| 1 | `kelie_faka` | 可列卡网 (123456787kelie.top) | `core_high_value` | Grok Plus 月卡 ¥30.73 / 超低价 Gmail 与普号；当前通过 aiapiprice 间接监控。 |
| 1 | `ldxp` | 链动小铺货源广场 (ldxp.cn) | `core_high_value` | 前端受阿里云 WAF 保护且货源广场需商户登录，但后台支持免对接码一键对接进己方店铺。 |
| 1 | `tehuio` | 特惠 AI (tehuio.com) | `core_high_value` | 0 刀虚拟卡 BIN 451311 ¥6 / 100 刀 Codex 纯 Pro 号池 ¥100 / Gemini Ultra 20x ¥690；当前通过... |
| 1 | `tuzifaka` | 兔子发卡 (tuzifaka.net) | `core_high_value` | Claude Max 5X 官方充值月卡 ¥720；当前通过 openprice 间接监控。 |
| 1 | `xxxyan` | 乄杂货小店 (xxxyan.cc) | `core_high_value` | Midjourney 会员代充 ¥80；当前通过 openprice 间接监控。 |
| 2 | `ali1688` | 1688 虚拟类目 (1688.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `bfsup` | 半方数卡 (b2b.bfsup.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `catfk` | 云猫寄售 (catfk.com) | `core_high_value` | 不建议重仓压款，适合轻量发卡或对照查价。 |
| 2 | `chengquan` | 橙券 (chengquan.cn) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `faka5188` | 数卡5188 (faka.com.cn) | `core_high_value` | 前端为 Vite SPA（仅返回极简壳）。 |
| 2 | `feedov` | 蜜蜂汇云 (feedov.cn) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `fulu` | 福禄开放平台 (fulu.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `kashangyun` | 卡商云 (kashangyun.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `kuaifaka` | 快发卡 (kuaifaka.com) | `core_high_value` | 主打帮卖家收款发卡的 SaaS 平台。 |
| 2 | `laohugua` | 老虎瓜 (laohugua.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `lcsup` | 乐辰数卡 (shop.lcsup.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `ofcard` | 欧飞数卡 (ofcard.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `onepvf` | 轻舟寄售 (1pvf.com) | `core_high_value` | 定位为 SaaS 寄售收银 + 内嵌部分分销货源。 |
| 2 | `qianxiquan` | 千禧券 (qianxiquan.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `quancangyun` | 券仓云 (quancangyun.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `qxwjs` | 千寻网寄售 (qxwjs.com) | `core_high_value` | 与轻舟同系 SaaS 寄售界面。 |
| 2 | `supcn` | 一卡通 (sup.cn) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `wanmahui` | 万码惠 / 码速达 (wanmahui.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `yikequanyi` | 易客权益 (shop.yikequanyi.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `yiquanyi` | 亿权益 (shop.yiquanyi.com) | `commodity_excluded` | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 3 | `alimama` | 淘宝联盟 (pub.alimama.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `csdn` | CSDN 学院 (edu.csdn.net) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `ctfile` | 诚通网盘 (ctfile.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `dataoke` | 大淘客 (dataoke.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `fengxiaotui` | 蜂小推 (fengxiaotui.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `geektime` | 极客时间 (time.geekbang.org) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `haojingke` | 蚂蚁星球 / 好京客 (haojingke.com) | `commodity_excluded` | 主营美团/饿了么外卖、日常电商返利优惠券（BLUEPRINT.md 明确排除的红海大路货） |
| 3 | `htknow` | 海豚知道 (htknow.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `imooc` | 慕课网 (coding.imooc.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `jd_union` | 京东联盟 (union.jd.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `jutuike` | 聚推客联盟 (jutuike.com) | `commodity_excluded` | 主营美团/饿了么外卖、日常电商返利优惠券（BLUEPRINT.md 明确排除的红海大路货） |
| 3 | `lingyang` | 羚羊推客 (lingyangtuike.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `mbd` | 面包多 (mbd.pub) | `commodity_excluded` | 大众创作者数字作品展示且公开接口无商品价格，非高性价比稀缺源 |
| 3 | `paperyy` | PaperYY 查重 (paperyy.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `pdd_jinbao` | 多多进宝 (jinbao.pinduoduo.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `qingchuang` | 轻创优选 (qingchuangyouxuan.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `rentuibang` | 任推邦 (rentuibang.app) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `tuiquanke` | 推券客 (tuiquanke.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `xiaobot` | 小报童 (xiaobot.net) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `xiaoe` | 小鹅通 (xiaoe-tech.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `xingzi` | 星子助推 (xingziwenhua.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `yzcps` | 云瞻开放平台 (yzcps.cn) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `zsxq` | 知识星球 (zsxq.com) | `commodity_excluded` | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 4 | `adobe` | Adobe Creative Cloud (adobe.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `affiliate_watch` | Affiliate.Watch (affiliate.watch) | `core_high_value` | 前端 SPA 动态加载联盟目录，静态 HTML 无公开报价表。 |
| 4 | `aiviy` | 艾维商城 (aiviy.com) | `core_high_value` | 需联系官网在线客服申请 pid= 后走 CPS；注意强制直连(不走代理)避免切换成美元报价。 |
| 4 | `anderro` | Anderro (anderro.com) | `core_high_value` | 首页仅展示商家入驻费($25/月)，具体联盟产品目录需登录后查看。 |
| 4 | `appsumo` | AppSumo (appsumo.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `apsdai` | 软代 (apsdai.com) | `core_high_value` | 需注册软代分销账号登录查看正版软件代销拿货价。 |
| 4 | `apsgo` | 软购商城 (apsgo.com) | `core_high_value` | 原域名 iruan.cn 已失效；apsgo.com 首页返回 SHA-256 工作量证明 (PoW) 反爬拦截。 |
| 4 | `artlist` | Artlist (artlist.io) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `awin` | Awin (awin.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `boundlessplr` | BoundlessPLR (boundlessplr.com) | `core_high_value` | 实测通过当前出口返回 RemoteProtocolError (服务器主动断开连接)。 |
| 4 | `canva` | Canva (canva.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `cj` | CJ Affiliate (cj.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `clickbank` | ClickBank (clickbank.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `creativemarket` | Creative Market (creativemarket.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `dealmirror` | DealMirror (dealmirror.com) | `core_high_value` | 海外 SaaS 与 AI 工具终身买断特惠站，高佣 CPS（实测 HTTP 200 488KB）。 |
| 4 | `digistore24` | Digistore24 (digistore24.com) | `core_high_value` | 具体商品与 50%~100% 佣金清单须注册进入 Marketplace 后台查看。 |
| 4 | `envato` | Envato Elements (elements.envato.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `epidemic` | Epidemic Sound (epidemicsound.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `fiverr` | Fiverr (fiverr.com) | `commodity_excluded` | 零散外包众包服务平台（非标准化高信息差虚拟品，且首页无报价并强风控） |
| 4 | `freemius` | Freemius (freemius.com) | `commodity_excluded` | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 4 | `gaoding` | 稿定设计 (gaoding.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `gumroad` | Gumroad Discover (gumroad.com) | `core_high_value` | Discover 列表由前端动态脚本加载且无公开 JSON 接口。 |
| 4 | `hellorf` | 站酷海洛 (hellorf.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `idplr` | IDPLR (idplr.com) | `core_high_value` | 12,130+ PLR/MRR 库；公开首页仅展示无价分类导航，完整访问与价格须登录会员区。 |
| 4 | `impact` | Impact.com (impact.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `jvzoo` | JVZoo (jvzoo.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `paddle` | Paddle (paddle.com) | `commodity_excluded` | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 4 | `partnershare` | PartnerShare (partnershare.net) | `core_high_value` | 少有支持支付宝结算的国内+出海 SaaS 联盟（含 302.AI/AdsPower/站酷海洛）；完整列表 API 需 conversion_token。 |
| 4 | `partnerstack` | PartnerStack (partnerstack.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `plr_me` | PLR.me (plr.me) | `core_high_value` | 海外教练/内容营销 PLR 资源库，按点数计费（公开定价需前端交互选择点数）。 |
| 4 | `setapp` | Setapp (setapp.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `shutterstock` | Shutterstock (shutterstock.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `ui8` | UI8 (ui8.net) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `warriorplus` | WarriorPlus (warriorplus.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `whop` | Whop Marketplace (whop.com) | `core_high_value` | Marketplace 列表由客户端 RSC 动态加载，无免登公开价格列表。 |
| 5 | `ai302` | 302.AI (302.ai) | `core_high_value` | 302.AI 走 PartnerShare 支持现金提现；调用 /v1/models 需配置 api_key。 |
| 5 | `aihubmix` | AIHubMix (aihubmix.com) | `core_high_value` | 普通邀请仅抵扣站内额度；配置 api_key 可拉取全量 /v1/models（公开 /api/pricing 已 404）。 |
| 5 | `aliyun_bailian` | 阿里云百炼 (bailian.console.aliyun.com) | `core_high_value` | 国内最稳合规 CPS（云大使最高 35%~45% 现金提现）；官网控制台动态渲染定价。 |
| 5 | `api2d` | API2D (api2d.com) | `core_high_value` | 前端为 SPA 壳；需注册获取 ForwardKey（api_key）调用 /v1/models 或登录查看费率。 |
| 5 | `apify` | Apify (apify.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（20%~30% 终身 CPS）。 |
| 5 | `baidu_cloud` | 百度智能云千帆 (cloud.baidu.com) | `core_high_value` | 百度智能云 CPS 推广返佣 25%~35%；模型计量报价。 |
| 5 | `civitai` | Civitai 模型社区 (civitai.com) | `commodity_excluded` | 公开 REST API 仅返回无价免费开源权重元数据，无直接价差竞争力 |
| 5 | `closeai` | CloseAI (closeai-asia.com) | `core_high_value` | 企业级 AI 中转；完整价目与模型列表需配置 api_key 或登录控制台查看。 |
| 5 | `coze` | 扣子 Coze (coze.cn) | `core_high_value` | 支持封装智能体/插件收费；官网无公开商品采购目录。 |
| 5 | `descript` | Descript (descript.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（音视频剪辑 AI）。 |
| 5 | `dify` | Dify (dify.ai) | `core_high_value` | 开源 LLMOps 平台云版本公开 SaaS 套餐价。 |
| 5 | `dmxapi` | DMXAPI (dmxapi.cn) | `core_high_value` | 实测 /api/pricing 返回 403 pricing is disabled；需配置 api_key 调用 /v1/models 或登录后台查看。 |
| 5 | `elevenlabs` | ElevenLabs (elevenlabs.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（22% 循环 CPS）。 |
| 5 | `framer` | Framer (framer.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（最高 50% CPS）。 |
| 5 | `gamma` | Gamma (gamma.app) | `core_high_value` | 海外高佣 AI SaaS 官网定价（AI PPT 生成）。 |
| 5 | `gpushare` | 恒源云 (gpushare.com) | `core_high_value` | 国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。 |
| 5 | `heygen` | HeyGen (heygen.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（需 5K+ 原创视频号审）。 |
| 5 | `invideo` | InVideo AI (invideo.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（最高 50% CPS）。 |
| 5 | `liblib` | LiblibAI 哩布 (liblib.art) | `core_high_value` | 国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。 |
| 5 | `lovable` | Lovable (lovable.dev) | `core_high_value` | 海外高佣 AI SaaS 官网定价（$100/单 CPA）。 |
| 5 | `monica` | Monica AI (monica.im) | `core_high_value` | 海外高佣 AI SaaS 官网定价（境外访问 AI 助手）。 |
| 5 | `n8n` | n8n (n8n.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（30% 循环 CPS）。 |
| 5 | `naifei` | 奈飞小铺 (naifei.net) | `core_high_value` | 主域 naifei.net 实测为 WordPress 导购博客站点，真实 SKU 价格托管于独立商城跳转页；暂不混入博客文章。 |
| 5 | `opus` | OpusClip (opus.pro) | `core_high_value` | 海外高佣 AI SaaS 官网定价（短视频切片 AI）。 |
| 5 | `runninghub` | RunningHub AI (runninghub.ai) | `core_high_value` | ComfyUI 工作流按次运行，返佣主要为站内 RH 算力币；API 需开发者密钥。 |
| 5 | `runwayml` | Runway (runwayml.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（AI 视频生成）。 |
| 5 | `salad` | SaladCloud (salad.com) | `core_high_value` | 全球分布式消费级 GPU 算力云，低至 $0.015/小时（实测 HTTP 200 40KB）。 |
| 5 | `shadeform` | Shadeform (shadeform.ai) | `core_high_value` | 全球多云 GPU 算力实时比价与一键调度聚合平台（实测 HTTP 200 766KB）。 |
| 5 | `sider` | Sider AI (sider.ai) | `core_high_value` | 海外高佣 AI SaaS 官网定价（浏览器侧边栏 AI）。 |
| 5 | `spliiit` | Spliiit (spliiit.com) | `core_high_value` | 欧洲大型订阅合租拼车平台（覆盖影音/软件/AI 家庭车位，实测 HTTP 200 139KB）。 |
| 5 | `suno` | Suno AI (suno.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（AI 音乐订阅）。 |
| 5 | `synthesia` | Synthesia (synthesia.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（海外数字人视频）。 |
| 5 | `tensorart` | Tensor.Art (tensor.art) | `core_high_value` | 海外模型与在线生图算力平台（受 Cloudflare 拦截）。 |
| 5 | `together_ai` | Together AI (together.ai) | `core_high_value` | 海外主流开源模型推理与微调低价 API（实测 HTTP 200 653KB）。 |
| 5 | `vercel` | Vercel (vercel.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（前端部署云）。 |
| 5 | `volcengine` | 火山引擎方舟 (volcengine.com) | `core_high_value` | 豆包大模型与即梦底座；可走 cakegrowth.cn 或官方 BD CPS。 |
| 5 | `webflow` | Webflow (webflow.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（最高 50% CPS）。 |
| 6 | `adspower` | AdsPower (adspower.net) | `core_high_value` | 最高 30% 循环分成。 |
| 6 | `aliyun` | 阿里云 (aliyun.com) | `commodity_excluded` | 常规大厂原价云首页无结构化折扣 SKU，需云大使后台活动页选品 |
| 6 | `bitbrowser` | 比特浏览器 (bitbrowser.cn) | `core_high_value` | 永久分成（价格由前端动态渲染）。 |
| 6 | `brightdata` | Bright Data (brightdata.com) | `core_high_value` | 企业级数据采集代理。 |
| 6 | `bunny_net` | Bunny.net (bunny.net) | `core_high_value` | CDN 与对象存储按量付费。 |
| 6 | `cloudcone` | CloudCone (cloudcone.com) | `core_high_value` | 低价海外 KVM VPS。 |
| 6 | `contabo` | Contabo (contabo.com) | `core_high_value` | 高性价比大盘鸡（实测受 Cloudflare 拦截）。 |
| 6 | `decodo` | Decodo 原Smartproxy (decodo.com) | `core_high_value` | 最高 50% 代理分润。 |
| 6 | `dmit` | DMIT (dmit.io) | `core_high_value` | 高端 CN2 GIA VPS（实测受 Cloudflare 拦截）。 |
| 6 | `dolphin_anty` | Dolphin{anty} (dolphin-anty.com) | `core_high_value` | 海外指纹浏览器。 |
| 6 | `herosms` | HeroSMS (hero-sms.com) | `core_high_value` | 接码平台，须选 Non-VoIP 通道并与主资产隔离。 |
| 6 | `holafly` | Holafly eSIM (esim.holafly.com) | `core_high_value` | 不限流量旅游 eSIM。 |
| 6 | `hongshouzhi` | 红手指 (gc.com.cn) | `core_high_value` | 云手机套餐。 |
| 6 | `hostinger` | Hostinger (hostinger.com) | `core_high_value` | 高转化虚拟主机与 VPS。 |
| 6 | `iproyal` | IPRoyal (iproyal.com) | `core_high_value` | 实测易遇 Cloudflare 403。 |
| 6 | `juicysms` | JuicySMS (juicysms.com) | `core_high_value` | 欧美低价临时实卡接码 API，收不到码不扣费（实测 HTTP 200 218KB）。 |
| 6 | `ldcloud` | 雷电云手机 (ldcloud.net) | `core_high_value` | 云手机套餐。 |
| 6 | `lunaproxy` | LunaProxy (lunaproxy.com) | `core_high_value` | 海外住宅代理。 |
| 6 | `morelogin` | MoreLogin (morelogin.com) | `core_high_value` | 跨境指纹浏览器。 |
| 6 | `namecheap` | Namecheap (namecheap.com) | `core_high_value` | 实测受 Cloudflare 拦截。 |
| 6 | `namesilo` | NameSilo (namesilo.com) | `core_high_value` | 实测受 Cloudflare 拦截。 |
| 6 | `onlinesim` | OnlineSim (onlinesim.io) | `core_high_value` | 老牌全球多国接码与长租号码 API 平台（实测 HTTP 200 314KB）。 |
| 6 | `oxylabs` | Oxylabs (oxylabs.io) | `core_high_value` | 企业级住宅代理。 |
| 6 | `payoneer` | Payoneer (payoneer.com) | `commodity_excluded` | 跨境收款工具推广（非虚拟商品报价源） |
| 6 | `proxy_seller` | Proxy-Seller (proxy-seller.com) | `core_high_value` | 有算价与自动下单购买代理 IP 的 API。 |
| 6 | `qiniu` | 七牛云 (qiniu.com) | `commodity_excluded` | 云存储官方按量计费大路服务，非低价稀缺货源 |
| 6 | `racknerd` | RackNerd (racknerd.com) | `core_high_value` | 15% 循环佣金免审核直开（实测受 Cloudflare 拦截）。 |
| 6 | `rainyun` | 雨云 (rainyun.com) | `core_high_value` | api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。 |
| 6 | `saily` | Saily eSIM (saily.com) | `core_high_value` | 实测受 Cloudflare 拦截。 |
| 6 | `shopify` | Shopify (shopify.com) | `core_high_value` | 独立站建站平台高 CPA。 |
| 6 | `sms_man` | SMS-Man (sms-man.com) | `core_high_value` | 接码平台，须选 Non-VoIP 通道并与主资产隔离。 |
| 6 | `smspva` | SMSPVA (smspva.com) | `core_high_value` | 接码平台，须选 Non-VoIP 通道并与主资产隔离。 |
| 6 | `sunlogin` | 向日葵 (sunlogin.oray.com) | `core_high_value` | 远程控制软件。 |
| 6 | `tencent_cloud` | 腾讯云 (cloud.tencent.com) | `commodity_excluded` | 常规大厂云产品首页无结构化折扣价 |
| 6 | `textverified` | TextVerified (textverified.com) | `core_high_value` | 美国纯物理 SIM 非 VoIP 接码王（DaisySMS 停运后过 OpenAI/Claude 严风控首选，$0.25+/次，实测 HTTP 200 1... |
| 6 | `todesk` | ToDesk (todesk.com) | `core_high_value` | 远程控制专业版。 |
| 6 | `tradingview` | TradingView (tradingview.com) | `core_high_value` | $10~$400 CPA。 |
| 6 | `webshare` | Webshare (webshare.io) | `core_high_value` | 首月 50% + 10% 循环周结（提现需 ID KYC）。 |
| 6 | `west_cn` | 西部数码 (west.cn) | `core_high_value` | 域名注册表在前端由动态脚本加载（已移除早先错误匹配 1000 元的正则）；真实代理价需调 V2/V3 API。 |
| 6 | `wise` | Wise (wise.com) | `commodity_excluded` | 跨境汇款金融工具推广（非虚拟商品报价源） |
| 6 | `ziniao` | 紫鸟浏览器 (ziniao.com) | `core_high_value` | 跨境电商浏览器，首单 ¥30。 |
| 7 | `aliyun_market` | 阿里云云市场 (market.aliyun.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `allkeyshop` | AllKeyShop (allkeyshop.com) | `core_high_value` | 全球数字 Key 全网比价聚合雷达（实测 HTTP 200 468KB）。 |
| 7 | `codashop` | Codashop (codashop.com) | `core_high_value` | 官方直充渠道。 |
| 7 | `codeswholesale` | CodesWholesale (codeswholesale.com) | `core_high_value` | CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。 |
| 7 | `coinsbee` | Coinsbee (coinsbee.com) | `core_high_value` | 全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（实测 HTTP 200 112KB）。 |
| 7 | `eneba` | Eneba (eneba.com) | `core_high_value` | 个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。 |
| 7 | `eshop_prices` | eShop-Prices (eshop-prices.com) | `core_high_value` | 全球 50+ 国家 Nintendo Switch eShop 跨区低价套利雷达（实测 HTTP 200 116KB）。 |
| 7 | `ezpin` | EZPin (ezpin.com) | `core_high_value` | 强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。 |
| 7 | `fanatical` | Fanatical (fanatical.com) | `core_high_value` | 实测受 Cloudflare 403 拦截。 |
| 7 | `funpay` | FunPay (funpay.com) | `core_high_value` | 俄罗斯最大 C2C 游戏/AI/订阅交易集市，价格极度内卷（实测 HTTP 200 621KB）。 |
| 7 | `g2a` | G2A (g2a.com) | `core_high_value` | 个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。 |
| 7 | `g2g` | G2G (g2g.com) | `core_high_value` | 全球最大英文游戏/AI 账号/订阅/礼品卡托管交易市场（实测 HTTP 200 364KB）。 |
| 7 | `gamivo` | Gamivo (gamivo.com) | `core_high_value` | 实测受 Cloudflare 拦截。 |
| 7 | `ggsel` | GGsel (ggsel.net) | `core_high_value` | 俄区/东欧大型数字商品与 AI 会员自动发卡集市（与 plati_market 同梯队，常见超低价 ChatGPT/Midjourney/Cursor/N... |
| 7 | `gmg` | Green Man Gaming (greenmangaming.com) | `core_high_value` | 正版 PC 游戏 Key，商业联盟提供 Catalog API。 |
| 7 | `humble` | Humble Bundle (humblebundle.com) | `core_high_value` | 实测受 Cloudflare 403 拦截。 |
| 7 | `instant_gaming` | Instant Gaming (instant-gaming.com) | `core_high_value` | 全球高折扣正版游戏与充值卡平台，支持联盟返佣（实测 HTTP 200 472KB）。 |
| 7 | `isthereanydeal` | IsThereAnyDeal (isthereanydeal.com) | `core_high_value` | 全球正版数字商店历史最低价与全网打折雷达，提供公开 API（实测 HTTP 200 319KB）。 |
| 7 | `jisuapi` | 极速数据 (jisuapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `juhe` | 聚合数据 (juhe.cn) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `k4g` | K4G (k4g.com) | `core_high_value` | 全球低价软件 Key、订阅码与游戏激活码集市（实测 HTTP 200 526KB）。 |
| 7 | `kinguin` | Kinguin (kinguin.net) | `core_high_value` | 个人可做 Affiliate，API 采购需企业 KYB/AML。 |
| 7 | `mtcgame` | MTCGame (mtcgame.com) | `core_high_value` | 土耳其/中东及全球折扣礼品卡直采源（实测 HTTP 200 467KB）。 |
| 7 | `offgamers` | OffGamers (offgamers.com) | `core_high_value` | API 采购需企业 KYB/AML。 |
| 7 | `qiyou_dms` | 奇游 DMS 加速器 (dms.qiyou.cn) | `core_high_value` | 个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。 |
| 7 | `rapidapi` | RapidAPI Hub (rapidapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `reloadly` | Reloadly (reloadly.com) | `core_high_value` | 纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。 |
| 7 | `royalcdkeys` | RoyalCDKeys (royalcdkeys.com) | `core_high_value` | 全球超低价 Windows/Office/工具软件激活码与试用订阅源（实测 HTTP 200 716KB）。 |
| 7 | `seagm` | SEAGM (seagm.com) | `core_high_value` | 官网分类列表可见具体卡品链接，实时面额价格在二级商品页动态加载。 |
| 7 | `tianapi` | 天聚数行 TianAPI (tianapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `turgame` | Turgame (turgame.com) | `core_high_value` | 官网公开浏览目录，JSON API 须通过 Reseller 独立站审核。 |
| 7 | `wmcentre` | WMCentre (wmcentre.net) | `core_high_value` | 东欧 Digiseller 生态老牌数字商品与 AI/流媒体自动发卡集市（实测 HTTP 200 62KB）。 |
| 7 | `z2u` | Z2U (z2u.com) | `core_high_value` | 海外 C2C/B2C 游戏账号与数字商品集市，支持个人注册采购。 |
