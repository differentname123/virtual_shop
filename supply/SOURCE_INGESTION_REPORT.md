# 上游数据源横向对比与监测档案 (`SOURCE_INGESTION_REPORT.md`)

> **自动更新时间（UTC）**：`2026-12-09T14:38:14+00:00`  
> **数据库**：`virtual_shop`（商品集合 `supply_offers` / 状态集合 `supply_sources` / 运行审计 `supply_runs`）  
> **复盘日志**：`logs/supply_sync.log`（可读摘要，自动滚动） · `logs/supply_runs.jsonl`（逐轮逐源结构化明细）

---

## 一、总体快照与最近拉取复盘

- **已入库活跃商品总数（`supply_offers`, `active=True`）**：**155653** 条（累计含下线 251437 条）
- **已纳入运行监控源数**：**78** 个（已配置 `ENABLED_SOURCES`：**76** 个 | 全库已注册适配器 **298** 个）
- **在库原始类目分布**：`ai_subscription`: 105599 / `account_goods`: 23147 / `ai_api`: 14526 / `digital_goods`: 8658 / `streaming_shared`: 2383 / `software`: 1038 / `game_giftcard`: 296 / `knowledge_course`: 6

### 最近运行批次对比（`supply_runs`）

| Run ID | 开始时间 (UTC) | 源数 | 抓取总数 | 写入数 | 耗时 | 状态统计 | 异常告警源 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| `1e99f594eef6` | `2026-12-09T14:34:36` | 76 | 143037 | 143037 | 217582ms | `auth_required:2, challenge_blocked:3, no_public_catalog:2, ok:63, partial:2, unreachable:4` | aihaotan, aisou_pro, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |
| `0d5877d95412` | `2026-12-09T12:31:00` | 76 | 142823 | 142823 | 214772ms | `auth_required:2, challenge_blocked:4, no_public_catalog:2, ok:64, partial:2, unreachable:2` | aihaotan, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |
| `3eeb954c9d4e` | `2026-12-09T10:27:59` | 76 | 142274 | 142274 | 180175ms | `auth_required:2, challenge_blocked:4, no_public_catalog:2, ok:64, partial:2, unreachable:2` | aihaotan, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |
| `0acf30baff91` | `2026-12-09T08:24:45` | 76 | 142281 | 142281 | 192933ms | `auth_required:2, challenge_blocked:4, no_public_catalog:2, ok:64, partial:2, unreachable:2` | aihaotan, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |
| `b11597134624` | `2026-12-09T06:21:15` | 76 | 141806 | 141806 | 208974ms | `auth_required:2, challenge_blocked:4, no_public_catalog:2, ok:63, partial:2, unreachable:3` | aihaotan, aisou_pro, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |
| `74371d71e404` | `2026-12-09T04:17:59` | 76 | 142034 | 142034 | 195499ms | `auth_required:2, challenge_blocked:4, no_public_catalog:2, ok:63, partial:2, unreachable:3` | aihaotan, dali2897, openprice_cc, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |
| `a2bce271dc38` | `2026-12-09T02:14:56` | 76 | 143387 | 143387 | 182650ms | `auth_required:2, challenge_blocked:4, no_public_catalog:2, ok:64, partial:2, unreachable:2` | aihaotan, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |
| `904d6240942c` | `2026-12-09T00:11:52` | 76 | 141880 | 141880 | 182830ms | `auth_required:2, challenge_blocked:4, no_public_catalog:2, ok:62, partial:3, unreachable:3` | aihaotan, aisou_pro, tcc99, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, bitrefill, coinsbee |

---

## 二、数据源横向对比总表（便于自己横向比较）

| `source_id` | 平台名 | 分区 / 定位 | 采数协议 | 代理 | 最新状态 | 本轮(较上轮) | 在库活跃 | 耗时 | 价格与币种范围 | 异常/备注 |
| :--- | :--- | :--- | :--- | :---: | :--- | ---: | ---: | ---: | :--- | :--- |
| ★ `openprice` | [OpenPrice (openprice.club)](https://openprice.club) | 分区1 · `radar_reference` | `ssr_and_markdown` | 否 | `ok` | 11705 (-7) | 11705 | 15414ms | CNY: 0.02 ~ 150150 (11705条) | CNY: 0.02 ~ 150150 (11705条) |
| ★ `aiprice_club` | [AI价网全库 (aiprice.club)](https://aiprice.club/market) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 76301 (-334) | 76301 | 22972ms | CNY: 0.01 ~ 1e+08 (76301条) | CNY: 0.01 ~ 1e+08 (76301条) |
| ★ `nine_aipay` | [AI圈货源广场 (9aipay.com)](https://9aipay.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 1732 (-2) | 1732 | 9784ms | CNY: 0.01 ~ 99999 (1732条) | CNY: 0.01 ~ 99999 (1732条) |
| ★ `cardnav` | [卡网大全 CardNav (cardnav.xyz)](https://cardnav.xyz) | 分区1 · `radar_reference` | `ssr_html` | 否 | `ok` | 5740 (+54) | 5740 | 41166ms | CNY: 0 ~ 1e+12 (5737条) \| USD: 37 ~ 568.49 (3条) | CNY: 0 ~ 1e+12 (5737条) \| USD: 37 ~ 568.49 (3条) |
| ★ `aiapiprice` | [别买贵 (aiapiprice.com)](https://aiapiprice.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 5241 (+0) | 5241 | 24874ms | CNY: 0 ~ 4320 (5234条) | CNY: 0 ~ 4320 (5234条) |
| ★ `quanqusou` | [全渠搜 (quanqusou.com)](https://quanqusou.com) | 分区1 · `radar_reference` | `ssr_html` | 否 | `ok` | 2006 (-13) | 2006 | 34002ms | CNY: 0.01 ~ 1e+08 (2006条) | CNY: 0.01 ~ 1e+08 (2006条) |
| ★ `aiguangchang` | [AI 广场 (aiguangchang.cn)](https://www.aiguangchang.cn) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 210 (-3) | 275 | 187464ms | CNY: 0.08 ~ 12000 (210条) | CNY: 0.08 ~ 12000 (210条) |
| ★ `apppricelens` | [AppPriceLens (apppricelens.com)](https://apppricelens.com) | 分区1 · `radar_reference` | `html_parse` | 是 | `ok` | 12 (+0) | 13 | 11526ms | USD: 1.52 ~ 108.82 (12条) | USD: 1.52 ~ 108.82 (12条) |
| ★ `pricememo` | [AI Price Memory (ai.pricememo.cn)](https://ai.pricememo.cn) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 7763 (+25) | 7763 | 58705ms | CNY: 0.01 ~ 1e+08 (7755条) \| USD: 0.94 ~ 51.2... | CNY: 0.01 ~ 1e+08 (7755条) \| USD: 0.94 ~ 51.24 (8条) |
| ★ `kawanghub` | [卡网Hub (kawanghub.com)](https://kawanghub.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 16877 (+0) | 16877 | 44727ms | CNY: 0.01 ~ 159998 (16877条) | CNY: 0.01 ~ 159998 (16877条) |
| ★ `biwu_ai` | [BiWu.Ai 比物 (biwu.ai)](https://biwu.ai) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 5362 (+0) | 5362 | 11216ms | CNY: 0.01 ~ 119999 (5362条) | CNY: 0.01 ~ 119999 (5362条) |
| ★ `priceai_cc` | [PriceAI (priceai.cc)](https://priceai.cc/channels) | 分区1 · `radar_reference` | `json_api` | 是 | `partial` | 684 (+30) | 1083 | 48458ms | CNY: 0.01 ~ 1250 (684条) | CNY: 0.01 ~ 1250 (684条) |
| ★ `openprice_cc` | [OpenPrice (openprice.cc)](https://www.openprice.cc/card-products/all) | 分区1 · `radar_reference` | `ssr_rsc` | 否 | `ok` | 50 (+0) | 50 | 21232ms | CNY: 17.6 ~ 79 (50条) | CNY: 17.6 ~ 79 (50条) |
| ★ `aihaotan` | [AI好摊 (aihaotan.com)](https://aihaotan.com) | 分区1 · `radar_reference` | `json_api` | 否 | `unreachable` | 0 (+0) | 24 | 11497ms | - | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate... |
| ★ `mengzeshop` | [梦泽 AI 货盘 (compare.mengzeshop.com)](https://compare.mengzeshop.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 1239 (-11) | 1239 | 3721ms | CNY: 0.01 ~ 22140 (1239条) | CNY: 0.01 ~ 22140 (1239条) |
| ★ `aibijia` | [Aibijia 比价 (aibijia.org)](https://aibijia.org) | 分区1 · `radar_reference` | `ssr_html` | 否 | `ok` | 230 (-5) | 230 | 11685ms | CNY: 0.84 ~ 3385 (230条) | CNY: 0.84 ~ 3385 (230条) |
| ★ `accsmarket` | [AccsMarket (accsmarket.com)](https://accsmarket.com) | 分区1 · `resale_manual` | `html_parse` | 是 | `ok` | 1453 (-1) | 1453 | 10794ms | USD: 0.002 ~ 375 (1453条) | USD: 0.002 ~ 375 (1453条) |
| ★ `darkstore` | [DarkStore (dark.shopping)](https://dark.shopping) | 分区1 · `resale_api` | `html_parse` | 是 | `ok` | 57 (+0) | 57 | 14738ms | RUB: 0.01 ~ 765 (57条) | RUB: 0.01 ~ 765 (57条) |
| ★ `firstmail` | [FirstMail (firstmail.ltd)](https://firstmail.ltd/shop/) | 分区1 · `resale_api` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 3226ms | EUR: 0.0015 ~ 0.004 (3条) | EUR: 0.0015 ~ 0.004 (3条) |
| ★ `zhanghaoya` | [账号鸭 (zhanghaoya.com)](https://www.zhanghaoya.com) | 分区1 · `resale_api` | `html_parse` | 否 | `unreachable` | 0 (+0) | 1691 | 1081ms | - | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate... |
| ★ `buyaccs` | [BuyAccs / TrueAccs (buyaccs.com)](https://buyaccs.com/en/) | 分区1 · `resale_manual` | `html_parse` | 是 | `ok` | 350 (+0) | 350 | 2789ms | USD: 0.005 ~ 350 (350条) | USD: 0.005 ~ 350 (350条) |
| ★ `accountboy` | [账号星球 AccountBoy (accountboy.com)](https://accountboy.com) | 分区1 · `resale_manual` | `html_parse` | 是 | `ok` | 127 (+0) | 127 | 26383ms | CNY: 13 ~ 9999.99 (127条) | CNY: 13 ~ 9999.99 (127条) |
| ★ `bitrefill` | [Bitrefill (bitrefill.com)](https://www.bitrefill.com) | 分区7 · `resale_manual` | `json_api` | 是 | `challenge_blocked` | 0 (+0) | 0 | 351ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `plati_market` | [Plati.market / Digiseller (plati.io)](https://plati.market) | 分区7 · `cps_affiliate` | `json_api` | 是 | `ok` | 528 (+0) | 666 | 50751ms | USD: 0.05 ~ 370.76 (528条) | USD: 0.05 ~ 370.76 (528条) |
| ★ `wmcentre` | [WMCentre (wmcentre.net)](https://wmcentre.net/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 172 (+0) | 172 | 17937ms | USD: 0.1 ~ 189 (172条) | USD: 0.1 ~ 189 (172条) |
| ★ `ggsel` | [GGsel (ggsel.net)](https://ggsel.net/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 586 (+0) | 586 | 49954ms | USD: 0.03 ~ 986 (586条) | USD: 0.03 ~ 986 (586条) |
| ★ `g2g` | [G2G (g2g.com)](https://www.g2g.com) | 分区7 · `resale_manual` | `json_api` | 是 | `ok` | 185 (+0) | 214 | 34188ms | USD: 0.28 ~ 465.91 (185条) | USD: 0.28 ~ 465.91 (185条) |
| ★ `funpay` | [FunPay (funpay.com)](https://funpay.com/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `partial` | 215 (+1) | 753 | 52807ms | USD: 0.00146 ~ 34.14 (215条) | USD: 0.00146 ~ 34.14 (215条) |
| ★ `coinsbee` | [Coinsbee (coinsbee.com)](https://www.coinsbee.com/en/shop) | 分区7 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 13646ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `z2u` | [Z2U AI账号集市 (z2u.com)](https://www.z2u.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 243 (-2) | 243 | 11306ms | USD: 0.44 ~ 1320 (243条) | USD: 0.44 ~ 1320 (243条) |
| ★ `stacksocial` | [StackSocial (stacksocial.com)](https://www.stacksocial.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 78 (+0) | 88 | 4780ms | USD: 9.97 ~ 1811.99 (78条) | USD: 9.97 ~ 1811.99 (78条) |
| ★ `dealmirror` | [DealMirror (dealmirror.com)](https://dealmirror.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 15 (+0) | 15 | 2175ms | USD: 7 ~ 199 (15条) | USD: 7 ~ 199 (15条) |
| ★ `codecanyon` | [CodeCanyon (codecanyon.net)](https://codecanyon.net/popular_item/by_category?category=php-scripts) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 30 (+0) | 30 | 1043ms | USD: 17 ~ 179 (30条) | USD: 17 ~ 179 (30条) |
| ★ `themeforest` | [ThemeForest (themeforest.net)](https://themeforest.net/popular_item/by_category?category=wordpress) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 30 (+0) | 30 | 1427ms | USD: 13 ~ 89 (30条) | USD: 13 ~ 89 (30条) |
| ★ `gumroad` | [Gumroad Discover (gumroad.com)](https://gumroad.com/discover) | 分区4 · `cps_affiliate` | `browser_render` | 是 | `ok` | 14 (+1) | 14 | 5971ms | EUR: 15 ~ 99 (2条) \| USD: 5 ~ 380 (12条) | EUR: 15 ~ 99 (2条) \| USD: 5 ~ 380 (12条) |
| ★ `appsumo` | [AppSumo (appsumo.com)](https://appsumo.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 440ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `whop` | [Whop Marketplace (whop.com)](https://whop.com/discover/) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `no_public_catalog` | 0 (+0) | 0 | 8081ms | - | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口... |
| ★ `apsdai` | [软代 (apsdai.com)](https://www.apsdai.com) | 分区4 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 101ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅... |
| ★ `geopriced` | [GeoPriced (geopriced.com)](https://geopriced.com) | 分区1 · `radar_reference` | `html_parse` | 是 | `ok` | 208 (+0) | 208 | 14144ms | USD: 0.2 ~ 26.45 (208条) | USD: 0.2 ~ 26.45 (208条) |
| ★ `goingbus` | [环球巴士 (goingbus.com)](https://cn.goingbus.com) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 51 (+0) | 51 | 4446ms | CNY: 8.88 ~ 999.99 (51条) | CNY: 8.88 ~ 999.99 (51条) |
| ★ `gamsgo` | [GamsGo (gamsgo.com)](https://www.gamsgo.com) | 分区5 · `cps_affiliate` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 0 | 366ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `nf_video` | [银河录像局 (nf.video)](https://nf.video) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 29 (+0) | 29 | 855ms | CNY: 1 ~ 7100 (29条) | CNY: 1 ~ 7100 (29条) |
| ★ `kelie_faka` | [可列卡网 (123456787kelie.top)](https://123456787kelie.top) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 159 (+1) | 159 | 15322ms | CNY: 0.08 ~ 1068 (159条) | CNY: 0.08 ~ 1068 (159条) |
| ★ `tuzifaka` | [兔子发卡 (tuzifaka.net)](https://tuzifaka.net) | 分区1 · `resale_manual` | `html_parse` | 否 | `ok` | 99 (+0) | 99 | 1658ms | CNY: 2 ~ 9600 (99条) | CNY: 2 ~ 9600 (99条) |
| ★ `qifeng_ai` | [奇风 AI (shop.qifeng-ai.com)](https://shop.qifeng-ai.com) | 分区1 · `resale_manual` | `json_api` | 是 | `ok` | 13 (-1) | 13 | 10071ms | CNY: 5 ~ 99999 (13条) | CNY: 5 ~ 99999 (13条) |
| ★ `yitai_ai` | [以太 AI (google7676.top)](https://google7676.top) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 11 (+0) | 11 | 14730ms | CNY: 19 ~ 3100 (11条) | CNY: 19 ~ 3100 (11条) |
| ★ `partnershare` | [PartnerShare (partnershare.net)](https://www.partnershare.net) | 分区4 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 586ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.partnershare.net/saas/），但... |
| ★ `fanxiaoqin` | [范小钦杂货铺 (shop.fanxiaoqin0852.com)](https://shop.fanxiaoqin0852.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 66 (-1) | 66 | 2437ms | CNY: 0.9 ~ 2300 (66条) | CNY: 0.9 ~ 2300 (66条) |
| ★ `zhanghao66` | [张号66 (www.zhanghao66.com)](https://www.zhanghao66.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 36 (+0) | 36 | 45271ms | CNY: 0.03 ~ 3080 (36条) | CNY: 0.03 ~ 3080 (36条) |
| ★ `catcard` | [猫咔 AI (catcard.uk)](https://catcard.uk) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 20 (+0) | 20 | 1084ms | CNY: 0.01 ~ 3150 (20条) | CNY: 0.01 ~ 3150 (20条) |
| ★ `onlyai` | [OnlyAI (onlyai.pro)](https://onlyai.pro) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 28 (+0) | 28 | 18481ms | CNY: 0.55 ~ 3130 (28条) | CNY: 0.55 ~ 3130 (28条) |
| ★ `dalooai` | [DalooAI (dalooai.com)](https://dalooai.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 36 (+0) | 36 | 20285ms | CNY: 0.02 ~ 3200 (36条) | CNY: 0.02 ~ 3200 (36条) |
| ★ `aisou_pro` | [Aisou 智充 (aisou.pro)](https://aisou.pro) | 分区1 · `resale_manual` | `json_api` | 否 | `unreachable` | 0 (-34) | 34 | 11678ms | - | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate... |
| ★ `tehuio` | [特惠 AI (tehuio.com)](https://tehuio.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 16 (+0) | 16 | 28992ms | CNY: 5 ~ 3000 (16条) | CNY: 5 ~ 3000 (16条) |
| ★ `cccrad` | [CC 卡网 (cccrad.uk)](https://cccrad.uk) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 7 (+0) | 7 | 2644ms | CNY: 29.99 ~ 3100 (7条) | CNY: 29.99 ~ 3100 (7条) |
| ★ `ai_iq6` | [IQ6 AI (ai.iq6.cn)](https://ai.iq6.cn) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 10 (+0) | 10 | 11805ms | CNY: 1 ~ 3300 (10条) | CNY: 1 ~ 3300 (10条) |
| ★ `aixuvo` | [云际小铺 (aixuvo.top)](https://aixuvo.top) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 212 (-2) | 212 | 7787ms | CNY: 1.88 ~ 630 (212条) | CNY: 1.88 ~ 630 (212条) |
| ★ `xxxyan` | [乄杂货小店 (xxxyan.cc)](https://xxxyan.cc) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 25 (+0) | 25 | 3914ms | CNY: 2 ~ 670 (25条) | CNY: 2 ~ 670 (25条) |
| ★ `tcc99` | [TCC99 账号批发 (tcc99.top)](https://tcc99.top) | 分区1 · `resale_manual` | `json_api` | 否 | `unreachable` | 0 (+0) | 285 | 11070ms | - | 状态异常=unreachable (无HTTP状态): URLError: <urlopen error [Errno 11004] getaddrinfo fai... |
| ★ `web3chirou` | [蔚莱云发卡 (web3chirou.com)](https://web3chirou.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 361 (+0) | 361 | 38917ms | CNY: 0.05 ~ 35000 (361条) | CNY: 0.05 ~ 35000 (361条) |
| ★ `ai1hc` | [AI1HC 卡网 (ai1hc.com)](https://ai1hc.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 30 (+0) | 30 | 30551ms | CNY: 1.2 ~ 3050 (30条) | CNY: 1.2 ~ 3050 (30条) |
| ★ `ycloudshop` | [YCloud 商城 (ycloudshop.com)](https://ycloudshop.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 32 (+0) | 32 | 14981ms | CNY: 0.1 ~ 498 (32条) | CNY: 0.1 ~ 498 (32条) |
| ★ `ellaixshop` | [EllaiX 小铺 (ellaixshop.com)](https://ellaixshop.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 28 (+0) | 28 | 37018ms | CNY: 4.2 ~ 150150 (28条) | CNY: 4.2 ~ 150150 (28条) |
| ★ `dlswang` | [DLSWang AI 铺 (dlswang.top)](https://dlswang.top) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 24 (+0) | 24 | 20962ms | CNY: 4.5 ~ 9999 (24条) | CNY: 4.5 ~ 9999 (24条) |
| ★ `yh_mo` | [YH-MO 反重力铺 (yh-mo.xyz)](https://yh-mo.xyz) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 4 (+0) | 4 | 5900ms | CNY: 5 ~ 20 (4条) | CNY: 5 ~ 20 (4条) |
| ★ `vipagii` | [VipAGII (gpt.vipagii.com)](https://gpt.vipagii.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 31 (+0) | 31 | 3789ms | CNY: 2.24 ~ 3110 (31条) | CNY: 2.24 ~ 3110 (31条) |
| ★ `lalakunaozi` | [拉拉酷脑子 AI (zh.lalakunaozi.fun)](https://zh.lalakunaozi.fun) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 14 (+0) | 14 | 11806ms | CNY: 1.5 ~ 1250 (14条) | CNY: 1.5 ~ 1250 (14条) |
| ★ `payforgpt` | [PayForGPT (payforgpt.com)](https://payforgpt.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 11 (+0) | 11 | 2968ms | CNY: 80 ~ 2799 (11条) | CNY: 80 ~ 2799 (11条) |
| ★ `hh681ai` | [HH681 AI (hh681ai.vip)](https://hh681ai.vip) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 3 (+0) | 3 | 1490ms | CNY: 110 ~ 1288 (3条) | CNY: 110 ~ 1288 (3条) |
| ★ `llid_me` | [老霖出海 (llid.me)](https://llid.me) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 54 (+0) | 54 | 17889ms | CNY: 1.9 ~ 59.8 (54条) | CNY: 1.9 ~ 59.8 (54条) |
| ★ `goodyhop` | [GoodyHop (goodyhop.com)](https://goodyhop.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 408 (-12) | 408 | 11026ms | CNY: 0.04 ~ 3410.5 (408条) | CNY: 0.04 ~ 3410.5 (408条) |
| ★ `maihao_ai` | [买号 AI (maihao.ai)](https://maihao.ai) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 1000 (+0) | 1000 | 101921ms | CNY: 0.1 ~ 220415 (1000条) | CNY: 0.1 ~ 220415 (1000条) |
| ★ `cdstools` | [CDS Tools (cdstools.shop)](https://cdstools.shop) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 15 (+0) | 15 | 11960ms | CNY: 0.01 ~ 700 (15条) | CNY: 0.01 ~ 700 (15条) |
| ★ `dali2897` | [大力 AI 卡网 (card.dali2897.com)](https://card.dali2897.com) | 分区1 · `resale_manual` | `json_api` | 是 | `ok` | 56 (+0) | 56 | 68281ms | CNY: 0.01 ~ 3080 (56条) | CNY: 0.01 ~ 3080 (56条) |
| ★ `xinghaopu` | [星号铺 (xinghaopu.com)](https://xinghaopu.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 692 (+530) | 692 | 40465ms | CNY: 0.07 ~ 1029 (692条) | CNY: 0.07 ~ 1029 (692条) |
| ★ `linshou` | [临手 AI (linshou.me)](https://linshou.me) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 10 (+0) | 10 | 13002ms | CNY: 0.1 ~ 640 (10条) | CNY: 0.1 ~ 640 (10条) |
| `faka_16688` | [16688 卡网货源广场 (16688.com.cn)](https://www.16688.com.cn) | 分区1 · `resale_api` | `faka_16688_square_sync` | 否 | `ok` | 2942 | 3077 | 928438ms | - | - |
| `ldxp` | [链动小铺货源广场 (wzyp.cn)](https://wzyp.cn) | 分区1 · `resale_api` | `ldxp_square_sync` | 否 | `partial` | 0 | 6325 | 29422ms | - | - |

---

## 三、未成功拉取 / 异常拦截源头排查清单

| `source_id` | 平台与原站链接 | 原始网址 | 最新状态 | 失败 / 拦截原因 | 手动排查与解锁参考 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `aihaotan` | [AI好摊 (aihaotan.com)](https://aihaotan.com) | `https://aihaotan.com` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: certificate has exp... | 目标域名存在 TLS 证书异常或网络不可达，需人工核查最新官方域名或网络连通性。 |
| `zhanghaoya` | [账号鸭 (zhanghaoya.com)](https://www.zhanghaoya.com) | `https://www.zhanghaoya.com` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, ... | 目标域名存在 TLS 证书异常或网络不可达，需人工核查最新官方域名或网络连通性。 |
| `bitrefill` | [Bitrefill (bitrefill.com)](https://www.bitrefill.com) | `https://www.bitrefill.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `coinsbee` | [Coinsbee (coinsbee.com)](https://www.coinsbee.com/en/shop) | `https://www.coinsbee.com/en/shop` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。 |
| `appsumo` | [AppSumo (appsumo.com)](https://appsumo.com) | `https://appsumo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `whop` | [Whop Marketplace (whop.com)](https://whop.com/discover/) | `https://whop.com/discover/` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 | 需在 https://whop.com/discover/ 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。 |
| `apsdai` | [软代 (apsdai.com)](https://www.apsdai.com) | `https://www.apsdai.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。 |
| `gamsgo` | [GamsGo (gamsgo.com)](https://www.gamsgo.com) | `https://www.gamsgo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `partnershare` | [PartnerShare (partnershare.net)](https://www.partnershare.net) | `https://www.partnershare.net` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.co... |
| `aisou_pro` | [Aisou 智充 (aisou.pro)](https://aisou.pro) | `https://aisou.pro` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, ... | 目标域名存在 TLS 证书异常或网络不可达，需人工核查最新官方域名或网络连通性。 |
| `tcc99` | [TCC99 账号批发 (tcc99.top)](https://tcc99.top) | `https://tcc99.top` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: <urlopen error [Errno 11004] getaddrinfo failed> | 检查本地代理/网络连通性或核实目标站点最新可用域名。 |
| `ldxp` | [链动小铺货源广场 (wzyp.cn)](https://wzyp.cn) | `https://wzyp.cn` | `partial` | 未抓取到商品 | 人工打开原站核实商品页面与接口状态 |

---

## 四、各已接入源详细档案（字段覆盖率与真实样本对照）

### `openprice` — OpenPrice (openprice.club)

- **官网**：https://openprice.club | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:32+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_and_markdown` | **耗时**：`15414 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:32+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11705** 条（较上轮 -7），库内活跃 **11705** 条
- **价格与币种**：CNY: 0.02 ~ 150150 (11705条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 38.8%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：SSR 抓取 61/61 个品类页 + 回退/官方对照，共 11705 条报价
- **真实样本对照（前 3 条）**：
  - `ssr:phone-verification:18734b8b9abaa2bb` | 美国实卡接马｜自动化codex接马/长效接马・Claude・Cursor・Google｜CDK 自动发货 | `CNY 0.02` | 质保=`-` | https://wzyp.cn/item/k878lt
  - `ssr:phone-verification:a1e3767259ad15e0` | 🔥 CDK 美国实卡 自动化codex接马绑定 1次 单次接马 100%接🐴【低价引流】 | `CNY 0.55` | 质保=`-` | https://wzyp.cn/item/o4hmd6
  - `ssr:phone-verification:8316db193ff69b1b` | 🔥 CDK 美国实卡 1次 自动化codex接马绑定 单次接马 100%接🐴 | `CNY 0.85` | 质保=`-` | https://wzyp.cn/item/vi021o
- **源头背景说明**：聚合 1,950+ 家第三方卡网 AI 订阅报价；含低价成品号与代充，须与实名资产隔离使用。

### `aiprice_club` — AI价网全库 (aiprice.club)

- **官网**：https://aiprice.club/market | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`22972 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **76301** 条（较上轮 -334），库内活跃 **76301** 条
- **价格与币种**：CNY: 0.01 ~ 1e+08 (76301条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：单次 JSON 拉取 1824 家店铺，去重入库 76301 条实时报价
- **真实样本对照（前 3 条）**：
  - `e026a4f632f7a82c808497d175ae9d0c:751f25` | 【codex手机号验证】【长效美国实卡】【可自助换号5次】 | `CNY 4.4` | 质保=`-` | https://wzyp.cn/item/751f25
  - `e026a4f632f7a82c808497d175ae9d0c:41d3mi` | OpenAI Plus正价代充【菲律宾渠道】【带官方账单】【质保一个月】【可开票】 | `CNY 115.0` | 质保=`-` | https://wzyp.cn/item/41d3mi
  - `b6db32959e2e3af830dd644dd0f28baa:G49852709` | 【IOS美区正价充值】GP..T 100刀 5X 质保30天 自动发货，库存充足 免排队 秒到账 | `CNY 595.0` | 质保=`-` | https://www.16688.com.cn/goods/G49852709
- **源头背景说明**：单次公开 JSON (/api/shop-products.json) 每小时同步 1,800+ 在线卡网店铺、73,000+ 全量 AI 订阅/CDK/反重力/接码直达报价。

### `nine_aipay` — AI圈货源广场 (9aipay.com)

- **官网**：https://9aipay.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`9784 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1732** 条（较上轮 -2），库内活跃 **1732** 条
- **价格与币种**：CNY: 0.01 ~ 99999 (1732条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 93.8%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /api/storefront 拉取并去重入库 1732 条 AI 批发/零售报价
- **真实样本对照（前 3 条）**：
  - `6713` | 【Gemini Pro 可用最新模型】【质保6H内首登】gemini pro2020-2026年邮箱 【不包GCP】不可用反重力 | `CNY 30.0` | 质保=`-` | https://9aipay.com/offers/6713
  - `6712` | 【保1H首登】（带RT有概率需要扫脸验证）Antigravity成品号 带反重力保首登（非协议不易掉订阅・独家稳定渠道）谷歌gemini pro三个月或6个月丨可用Pro4和opus5.5 | `CNY 63.88` | 质保=`-` | https://9aipay.com/offers/6712
  - `6711` | 【正规实付】独享Gemini Pro月卡代充 质保订阅30天 Google one 反重力Antigravity 优质 | `CNY 140.1` | 质保=`-` | https://9aipay.com/offers/6711
- **源头背景说明**：公开 /api/storefront JSON 直出 16688/链动小铺/云猫寄售 2,700+ AI 批发供货报价（同时含供货价、售价、商户对接ID与完整质保条款）。

### `cardnav` — 卡网大全 CardNav (cardnav.xyz)

- **官网**：https://cardnav.xyz | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:47+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_html` | **耗时**：`41166 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:47+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5740** 条（较上轮 +54），库内活跃 **5740** 条
- **价格与币种**：CNY: 0 ~ 1e+12 (5737条) | USD: 37 ~ 568.49 (3条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 20.7%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：遍历 91/91 个 CardNav 品类页，去重入库 5740 条报价
- **真实样本对照（前 3 条）**：
  - `f53ed4a145c02903` | Codex Plus 年卡【质保订阅~秒充-可覆盖~可续费】（iOS渠道~凭证很新） | `CNY 1259.0` | 质保=`-` | https://www.16688.com.cn/goods/G97901677
  - `8bd42b084609ff53` | chatgpt-PLUS菲区直冲-质保全程订阅 | `CNY 110.0` | 质保=`-` | https://ycy.baibaicat.site/item/87
  - `f2da67aee5407865` | 🔥 超级低价--GPT Plus 一个月成品账号【质保全程订阅和封号】 | `CNY 64.0` | 质保=`-` | https://aizzx.me/item/84
- **源头背景说明**：聚合 1,095+ 家卡网、5.3万+ AI/软件/会员/代理/接码商品，91 个品类 SSR 直出且附直达原店铺外链。

### `aiapiprice` — 别买贵 (aiapiprice.com)

- **官网**：https://aiapiprice.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`24874 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5241** 条（较上轮 +0），库内活跃 **5241** 条
- **价格与币种**：CNY: 0 ~ 4320 (5234条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 99.9%, `currency` 99.9%, `url` 100.0%, `in_stock` 99.3%, `warranty` 35.9%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：抓取 59 个干净品类 JSON + 561 家 API 中转站，共 5241 条实时报价（失败 SKU: 0）
- **真实样本对照（前 3 条）**：
  - `sku:antigravity:0f8559d6432ad02d` | Antigravity反重力 pro 3个月成品号 支持5.5+4.0 不带rt凭证 需要过自拍验证【保1H首登】 | `CNY 50.6` | 质保=`-` | https://www.16688.com.cn/shop/S545395
  - `sku:antigravity:95b17c930cc6fe6e` | Antigravity反重力 pro 3个月成品号 支持5.5+4.0 不带rt凭证 需要过自拍验证【保1H首登】 | `CNY 50.6` | 质保=`-` | https://www.16688.com.cn/shop/S764490
  - `sku:antigravity:5991f58b0255e014` | Antigravity反重力 pro 3个月成品号 支持5.5+4.0 带rt凭证【保1H首登】 | `CNY 61.6` | 质保=`-` | https://www.16688.com.cn/shop/S545395
- **源头背景说明**：官方提供 /api/index.json、/data/<sku>.json（48 个干净品类）与 /api/relays.json（568 家中转站）。

### `quanqusou` — 全渠搜 (quanqusou.com)

- **官网**：https://quanqusou.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:47+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_html` | **耗时**：`34002 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:47+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2006** 条（较上轮 -13），库内活跃 **2006** 条
- **价格与币种**：CNY: 0.01 ~ 1e+08 (2006条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 83.0%, `warranty` 100.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：遍历 54/54 个全渠搜频道，去重入库 2006 条报价
- **真实样本对照（前 3 条）**：
  - `raw_b1b5f644-f168-47c1-9dae-92020f179d5e` | ChatGPT Plus 独享账号 | 新注册 | `CNY 5.5` | 质保=`质保30分钟` | https://wzyp.cn/item/ruuup3
  - `raw_aa44d9a5-aecd-4db4-967e-ee51e5509b49` | ChatGPT Plus 独享成品账号 | 未绑定手机 · 账密+2fa · 质保首登 | `CNY 5.5` | 质保=`仅首登质保（30分钟内）` | https://wzyp.cn/item/4dgi1l
  - `raw_b5400003-c9d4-446c-a5ce-5dea5ee662eb` | ChatGPT Plus 成品账号 | 没接手机号 · ic邮箱 · gopay和pix渠道 · 质保首登 · 登录： 邮箱账密+2FA登录 · 发货形式： 邮箱----密码----2FA 或者 邮箱----取件链接 · 质保首登，登录后会员权益在！ · 账号成功 首登后无后续质保 · 产品只质保首登 | `CNY 5.5` | 质保=`仅首登质保` | https://www.16688.store/goods/G24196982
- **源头背景说明**：按细类目直接输出 16688/链动小铺/独角数卡等在售商品、库存、质保、销量与直达买链（含 Apple ID/接码/AI）。

### `aiguangchang` — AI 广场 (aiguangchang.cn)

- **官网**：https://www.aiguangchang.cn | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`187464 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **210** 条（较上轮 -3），库内活跃 **275** 条（本轮过期下线 3 条）
- **价格与币种**：CNY: 0.08 ~ 12000 (210条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /price-check/query 实测 13 组关键词 + /sites 站点目录，去重入库 210 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）
- **真实样本对照（前 3 条）**：
  - `9dc1bd85ca853c8c` | Chatgpt Free 普号(hotmail 含快捷取件) | `CNY 0.3` | 质保=`-` | https://www.aiguangchang.cn/site/20
  - `f9b9cbbdd17fd79f` | GPT UPI提链 ⚠️ 無掃碼渠道請勿下單！ | `CNY 3.0` | 质保=`-` | https://www.aiguangchang.cn/site/45
  - `332a57b89227813a` | Chatgpt普号 firstmail邮箱手工 25年9月注册 无使用痕迹 | `CNY 15.0` | 质保=`-` | https://www.aiguangchang.cn/site/12
- **源头背景说明**：32 个 AI 代充/账号卡网实时比价 + 收录站点导航。

### `apppricelens` — AppPriceLens (apppricelens.com)

- **官网**：https://apppricelens.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:47+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`11526 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:47+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **12** 条（较上轮 +0），库内活跃 **13** 条
- **价格与币种**：USD: 1.52 ~ 108.82 (12条)
- **类目**：`account_goods`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 AppPriceLens 解析 12 款核心 AI/效率工具的全球最低官方区与折合美元价
- **真实样本对照（前 3 条）**：
  - `chatgpt-6448311069` | ChatGPT（全球最低 🇮🇩 Indonesia Asia） | `USD 4.08` | 质保=`-` | https://apppricelens.com/app/chatgpt-6448311069
  - `claude-by-anthropic-6473753684` | Claude by Anthropic（全球最低 🇮🇩 Indonesia Asia） | `USD 108.82` | 质保=`-` | https://apppricelens.com/app/claude-by-anthropic-6473753684
  - `google-gemini-6477489729` | Google Gemini（全球最低 🇰🇷 South Korea Asia） | `USD 1.52` | 质保=`-` | https://apppricelens.com/app/google-gemini-6477489729
- **源头背景说明**：全球 50+ 国家 App Store 订阅真实最低价区对照基准，自动识别 ChatGPT/Claude/Grok/Notion/Shadowrocket 最便宜国家。

### `pricememo` — AI Price Memory (ai.pricememo.cn)

- **官网**：https://ai.pricememo.cn | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:39+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`58705 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:39+00:00` | 最近失败 `2026-12-08T05:32:55+00:00`
- **数量**：本轮抓到 **7763** 条（较上轮 +25），库内活跃 **7763** 条
- **价格与币种**：CNY: 0.01 ~ 1e+08 (7755条) | USD: 0.94 ~ 51.24 (8条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 65.8%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /api/v1/catalog/groups 拉取 7763 条在售代表报价（失败 0 页）
- **真实样本对照（前 3 条）**：
  - `69550` | Muse Ai 邀请码，另有10亿/310亿成品号/代邀请服务 助力满30单送成品号 | `CNY 0.01` | 质保=`-` | https://wzyp.cn/item/p46h9h
  - `66982` | gr0k官方直充 Plus|Premium|Super|Ultra | `CNY 0.01` | 质保=`-` | https://wzyp.cn/item/9tqzix
  - `99939` | 免费送GPLUS注册机-lufeiai.sop 各种低价商品 | `CNY 0.01` | 质保=`-` | https://catfk.com/item/hcrg0v
- **源头背景说明**：开源 AI 订阅比价雷达，覆盖链动/16688/独角/ACG 等卡网在售最低代表报价与店铺直链。

### `kawanghub` — 卡网Hub (kawanghub.com)

- **官网**：https://kawanghub.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:09+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`44727 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:09+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **16877** 条（较上轮 +0），库内活跃 **16877** 条
- **价格与币种**：CNY: 0.01 ~ 159998 (16877条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：分页抓取 kawanghub.com 共 16877 条链动现货（失败 0 页）
- **真实样本对照（前 3 条）**：
  - `9103c63f4ab89dcc` | 大白科技小铺官网 邀请码 | `CNY 0.01` | 质保=`-` | https://wzyp.cn/item/r6y816
  - `bb4b7d2367f0dd8f` | 小白学会使用G完整教程 | `CNY 0.01` | 质保=`-` | https://wzyp.cn/item/mw6sdr
  - `e00e1150995dd42d` | 有网的地方就有工作 | `CNY 0.01` | 质保=`-` | https://wzyp.cn/item/xa2wh1
- **源头背景说明**：实时监测 660+ 活跃链动小铺的 1.5 万+ 在售商品与 wzyp.cn 直达外链。

### `biwu_ai` — BiWu.Ai 比物 (biwu.ai)

- **官网**：https://biwu.ai | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:47+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`11216 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:47+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5362** 条（较上轮 +0），库内活跃 **5362** 条
- **价格与币种**：CNY: 0.01 ~ 119999 (5362条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 99.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 biwu.ai /api/offers 拉取并去重入库 5362 条报价（失败切片 0 个）
- **真实样本对照（前 3 条）**：
  - `live-链动小铺-沈万三的ai聚宝盆-shenwansan-28-gr0k官方直充-plus-premium-su` | gr0k官方直充 Plus|Premium|Super|Ultra | `CNY 0.01` | 质保=`-` | https://wzyp.cn/item/9tqzix
  - `live-链动小铺-franklybuilds的ai小店-7lfucyi0-1-gfree-icloud邮箱账号-已注册-未绑手` | GFree-iCloud邮箱账号【已注册】 【未绑手机号】 【网页生图】 【一号一住宅ip】已售88W+ | `CNY 0.02` | 质保=`-` | https://wzyp.cn/item/nspet1
  - `live-链动小铺-franklybuilds的ai小店-7lfucyi0-0-gfree-icloud邮箱账号-已注册-高品质` | GFree-iCloud邮箱账号【已注册】【高品质】【未绑手机号】 【生图】 【一号一住宅ip】已售88W+ | `CNY 0.03` | 质保=`-` | https://wzyp.cn/item/5qgji4
- **源头背景说明**：聚合 280+ 卡网 7,000+ 实时在售 AI 报价，/api/offers 支持 limit=200 分页与关键词切片。

### `priceai_cc` — PriceAI (priceai.cc)

- **官网**：https://priceai.cc/channels | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:38+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`json_api` | **耗时**：`48458 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:38+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **684** 条（较上轮 +30），库内活跃 **1083** 条
- **价格与币种**：CNY: 0.01 ~ 1250 (684条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 95.8%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：按 limit=30 关键词切片拉取 priceai.cc 共 684 条去重报价（触发 429 温柔提前收口）
- **真实样本对照（前 3 条）**：
  - `id-ijjhl3` | GFree-iCloud邮箱账号【已注册】 【未绑手机号】 【网页生图】 【一号一住宅ip】已售88W+ | `CNY 0.01` | 质保=`-` | https://wzyp.cn/item/5o6yfj
  - `id-1mopqt8` | Gfree-iCloud格式：账号-密码-2fa|部分有试用|未接M|可反代生图（高品质） | `CNY 0.02` | 质保=`-` | https://www.16688.com.cn/goods/G76576323
  - `id-16zgvpa` | GFree-纯iCloud|邮箱|未接| 生图 | 一号一住宅ip · 账密+2FA | `CNY 0.02` | 质保=`-` | https://www.16688.com.cn/goods/G59955451
- **源头背景说明**：独立开源 AI 比价雷达 (1.7 万+ 库)，严格按 limit=30 / 多关键词低并发温柔切片拉取防 429。

### `openprice_cc` — OpenPrice (openprice.cc)

- **官网**：https://www.openprice.cc/card-products/all | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:32+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_rsc` | **耗时**：`21232 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:32+00:00` | 最近失败 `2026-12-07T12:25:49+00:00`
- **数量**：本轮抓到 **50** 条（较上轮 +0），库内活跃 **50** 条
- **价格与币种**：CNY: 17.6 ~ 79 (50条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：遍历 openprice.cc 59 个子页提取去重 50 条报价（失败 0 页）
- **真实样本对照（前 3 条）**：
  - `31aa407b-3dc8-4776-b4d5-a7c0a580a1e3` | 需要自行绑卡，一经发货不退不换，Gemini plus 6-12个月激活链接 质保 | `CNY 36.05` | 质保=`-` | https://wzyp.cn/item/tbws9e
  - `dd65acb4-7a27-4605-95ad-f4f7b6934738` | Gemini Plus 正价官充（非 BUG 获取） | `CNY 40.17` | 质保=`-` | https://wzyp.cn/item/690ar7
  - `4bb7f93b-fb8b-4bec-a6e7-a79b3d1e3161` | 【官方充值】 Gemini plus 卡冲 | `CNY 43.25` | 质保=`-` | https://wzyp.cn/item/bbzr2b
- **源头背景说明**：独立于 openprice.club 的 700+ 渠道 AI 比价雷达，联合提取 RSC payload 与静态产品页报价卡片。

### `aihaotan` — AI好摊 (aihaotan.com)

- **官网**：https://aihaotan.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:47+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`json_api` | **耗时**：`11497 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `17` 次 | 上次成功 `2026-12-08T05:29:40+00:00` | 最近失败 `2026-12-09T14:34:47+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **24** 条
- **未产出原因**：`ssl_error` — URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: certificate has expired (_ssl.c:1010)
- **处理建议**：目标域名存在 TLS 证书异常或网络不可达，需人工核查最新官方域名或网络连通性。
- **源头背景说明**：链动小铺精选好摊目录，/api/goods 直接返回带富文本 HTML 描述与 wzyp.cn/ldxp.cn 外链的商品。

### `mengzeshop` — 梦泽 AI 货盘 (compare.mengzeshop.com)

- **官网**：https://compare.mengzeshop.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3721 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1239** 条（较上轮 -11），库内活跃 **1239** 条
- **价格与币种**：CNY: 0.01 ~ 22140 (1239条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：遍历梦泽货盘 13 页拉取去重 1239 条报价（失败 0 页）
- **真实样本对照（前 3 条）**：
  - `liandong:jelo1c` | 【官方充值】Codex Plus [菲区] CDK 质保订阅30天 | `CNY 114.99` | 质保=`-` | https://wzyp.cn/item/jelo1c
  - `liandong:wfjfe5` | 【直充】Gemini Pro一个月直充(ios渠道)【质保一个月】 | `CNY 145.0` | 质保=`-` | https://wzyp.cn/item/wfjfe5
  - `liandong:gpb9z7` | plus直充 官方 日本 一卡一充 保订阅 30天 | `CNY 135.16` | 质保=`-` | https://wzyp.cn/item/gpb9z7
- **源头背景说明**：梦泽自建全量在售货盘目录（覆盖 wzyp.cn/shop/mengze 与 16688.com.cn/shop/MENGZE，带详细库存与说明）。

### `aibijia` — Aibijia 比价 (aibijia.org)

- **官网**：https://aibijia.org | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_html` | **耗时**：`11685 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **230** 条（较上轮 -5），库内活跃 **230** 条
- **价格与币种**：CNY: 0.84 ~ 3385 (230条)
- **类目**：`ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：直采 Aibijia 首页 230 条实时卡网报价
- **真实样本对照（前 3 条）**：
  - `7032db9c1649ba73` | 全新OpenAI家G账号，已注册好OpenAI开箱即用（不含plus） | `CNY 0.84` | 质保=`-` | https://wzyp.cn/item/c4uobu
  - `ddeb355e33b7a9f7` | 【Ch-at Free号】已绑手机带RT 邮箱可接马 美国家宽|带2FA｜Codex/网页双用|支持5.6-Terra | `CNY 0.9` | 质保=`-` | https://wzyp.cn/item/150kpe
  - `985b303a54a660ce` | 【Ch-at Free号】已绑手机+微软邮箱可接马 美国家宽|带2FA｜Codex/网页双用|支持5.6-Terra | `CNY 1.14` | 质保=`-` | https://wzyp.cn/item/mvktu2
- **源头背景说明**：GitHub 开源热门 AI 比价站，单页直出 200+ 条在售卡网报价（含店名/平台/直达链接）。

### `accsmarket` — AccsMarket (accsmarket.com)

- **官网**：https://accsmarket.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`10794 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1453** 条（较上轮 -1），库内活跃 **1453** 条
- **价格与币种**：USD: 0.002 ~ 375 (1453条)
- **类目**：`account_goods`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 1453 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `34329` | GMail accounts | mix. May require confirmation via SMS. Phone number is not included in profile security method. Email included without password. Registered wi… | `USD 0.407` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-may-require-confirmation-via-sms-phone-number-is-not-included-in-profile-security-method-email-included-without-password-registered-with-mix-ip
  - `31804` | GMail accounts | mix. Require confirmation via SMS. Email included without password. Registered with USA ip. | `USD 0.426` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-require-confirmation-via-sms-confirm-email-included-without-password-registered-with-usa-ip
  - `35250` | GMail accounts | mix. Require confirmation via SMS. Email included without password. Registered with USA ip. | `USD 0.463` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-require-confirmation-via-sms-email-included-without-password-registered-with-usa-ip
- **源头背景说明**：全球老牌社媒/邮箱/AI 账号批量采购市场，公开价格与库存目录（260+ SKU）。

### `darkstore` — DarkStore (dark.shopping)

- **官网**：https://dark.shopping | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`14738 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:59+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **57** 条（较上轮 +0），库内活跃 **57** 条
- **价格与币种**：RUB: 0.01 ~ 765 (57条)
- **类目**：`account_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 57 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `603f22648cb196d2` | Gmail | USED SELFREG | `RUB 17.4` | 质保=`-` | https://darkstore.bz/product/gmail-with-submail-used-full-valid-100-garanty-4-hour-live-4-24
  - `5d2a824f2ece73ad` | АВТОРЕГИ gmail | Подтверждены по смс | Не требуют смс при входе | Отлежка mix | Premium качество | 24-48h live | `RUB 24.65` | 质保=`-` | https://darkstore.bz/product/avtoregi-gmail-podtverzdeny-po-sms-ne-trebuut-sms-pri-vhode-otlezka-do-2h-mesacev-premium-kacestvo
  - `f22131da84b78a1f` | OUTLOOK ACCOUNTS | 1 MONTH AGED | WEB LOGIN | OAUTH2 TOKEN | POP3, IMAP, SMTP ACTIVATED | `RUB 1.9` | 质保=`-` | https://darkstore.bz/product/akkaunty-outlook-akkaunty-vida-poctaoutlookcom-pol-mix-aktivirovany-pop3-smtp-imap
- **源头背景说明**：俄区自动化批量账号发卡大市，公开卢布报价与库存。

### `firstmail` — FirstMail (firstmail.ltd)

- **官网**：https://firstmail.ltd/shop/ | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:05+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3226 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:05+00:00` | 最近失败 `2026-12-08T15:51:44+00:00`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：EUR: 0.0015 ~ 0.004 (3条)
- **类目**：`account_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `397ce7238a5ac403` | FirstMail (firstmail.ltd) - Eternal | `EUR 0.0015` | 质保=`-` | https://firstmail.ltd/shop/
  - `cd411c11b83c9954` | FirstMail (firstmail.ltd) - LIMITED | `EUR 0.0025` | 质保=`-` | https://firstmail.ltd/shop/
  - `58444d5b219ae644` | FirstMail (firstmail.ltd) - PRIVILEGED | `EUR 0.004` | 质保=`-` | https://firstmail.ltd/shop/
- **源头背景说明**：全球极低价 IMAP/OAuth 批发邮箱 API，解析 /shop/ 与官网定价。

### `zhanghaoya` — 账号鸭 (zhanghaoya.com)

- **官网**：https://www.zhanghaoya.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:21+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`html_parse` | **耗时**：`1081 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `15` 次 | 上次成功 `2026-12-08T09:38:52+00:00` | 最近失败 `2026-12-09T14:36:21+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **1691** 条
- **未产出原因**：`ssl_error` — URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, certificate is not valid for 'www.zhanghaoya.com'. (_ssl.c:1010)
- **处理建议**：目标域名存在 TLS 证书异常或网络不可达，需人工核查最新官方域名或网络连通性。
- **源头背景说明**：主售海外社媒/邮箱/Google/Apple ID，属高敏灰区；有卡密提取 API (/store/ga/account)。

### `buyaccs` — BuyAccs / TrueAccs (buyaccs.com)

- **官网**：https://buyaccs.com/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:47+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2789 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:47+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **350** 条（较上轮 +0），库内活跃 **350** 条
- **价格与币种**：USD: 0.005 ~ 350 (350条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 350 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `78` | Gmail.com 2025–2026 Cookie | `USD 4.5` | 质保=`-` | https://buyaccs.com/en/#product-78
  - `332` | Gmail.com 2024 Easy Login | `USD 2.3` | 质保=`-` | https://buyaccs.com/en/#product-332
  - `253` | Gmail.com 2 Years Aged | `USD 2.3` | 质保=`-` | https://buyaccs.com/en/#product-253
- **源头背景说明**：海外批量 Gmail / Google Voice / Apple ID 现货市场（350+ SKU 带库存与年份标签）。

### `accountboy` — 账号星球 AccountBoy (accountboy.com)

- **官网**：https://accountboy.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`26383 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **127** 条（较上轮 +0），库内活跃 **127** 条
- **价格与币种**：CNY: 13 ~ 9999.99 (127条)
- **类目**：`account_goods`, `ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 127 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `1578299168` | 谷歌ID - 谷歌（全新）白号 | `CNY 29.8` | 质保=`-` | https://www.accountboy.com/zh-cn-cny/buy-Google?id=1578299168
  - `1578300577` | 谷歌ID - 谷歌（美国）全新白号 | `CNY 29.8` | 质保=`-` | https://www.accountboy.com/zh-cn-cny/buy-Google?id=1578300577
  - `1578299875` | 谷歌ID - 谷歌（随机地区）账号（谷歌云可用） | `CNY 39.8` | 质保=`-` | https://www.accountboy.com/zh-cn-cny/buy-Google?id=1578299875
- **源头背景说明**：海外 Google / ChatGPT / Gemini / Apple ID / Netflix / TK / X 全程质保直购站。

### `bitrefill` — Bitrefill (bitrefill.com)

- **官网**：https://www.bitrefill.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:29+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`json_api` | **耗时**：`351 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `44` 次 | 上次成功 `-` | 最近失败 `2026-12-09T14:36:29+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：全球主流礼品卡与预付卡平台，/api/omni 公开返回结构化商品与面额区间。

### `plati_market` — Plati.market / Digiseller (plati.io)

- **官网**：https://plati.market | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:34+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`50751 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:34+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **528** 条（较上轮 +0），库内活跃 **666** 条
- **价格与币种**：USD: 0.05 ~ 370.76 (528条)
- **类目**：`account_goods`, `ai_subscription`, `game_giftcard`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Digiseller search.ashx 检索 21 类核心关键词，入库 528 件商品
- **真实样本对照（前 3 条）**：
  - `3636620` | 24/7 | AUTO | Chat GPT 6 ASTRA | PLUS | PRO | CODEX | PERSONAL ACC | `USD 10.2` | 质保=`-` | https://plati.market/itm/3636620
  - `4306654` | 🚨[AUTO-ISSUE] | ChatGPT 6.2 PLUS | PRO X5 - X20 | GO | 1 MONTH | SUBSCRIPTION | CODE | `USD 5.36` | 质保=`-` | https://plati.market/itm/4306654
  - `4313142` | [AUTO 24/7] ChatGPT 6 PLUS 1M | GO | PRO | CODEX | SUBSCRIPTION 🚀 | `USD 5.0` | 质保=`-` | https://plati.market/itm/4313142
- **源头背景说明**：主站网页有 DDoS-Guard 盾，但官方 Digiseller search.ashx JSON 接口稳定可用；注意防黑卡找回（原生支持 Digiseller 全站 ?ai=<partner_id> 一次配置 CPS 返佣）。

### `wmcentre` — WMCentre (wmcentre.net)

- **官网**：https://wmcentre.net/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:37+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`17937 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:37+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **172** 条（较上轮 +0），库内活跃 **172** 条
- **价格与币种**：USD: 0.1 ~ 189 (172条)
- **类目**：`ai_api`, `ai_subscription`, `game_giftcard`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 172 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `a743310c12e8e930` | Crimson Desert Enhanced: Charting the Unknown [Deluxe + ALL DLC] STEAM [+ Bonuses] offline | `USD 4.85` | 质保=`-` | https://wmcentre.su/en/item/crimson-desert-enhanced-charting-the-unknown-deluxe-vse-dlc-steam-bonusy-offlayn-5726914
  - `3248792d9bfc5ee3` | Win 10 | 11 Pro-Home + Office 2021 | 2024 Bundle | `USD 8.33` | 质保=`-` | https://wmcentre.su/en/item/komplekt-win-10-11-pro-home-office-2021-2024-3706216
  - `43652fcabf19646d` | Windows 10 | 11 PRO - HOME | ONLINE | BINDING | `USD 4.16` | 质保=`-` | https://wmcentre.su/en/item/windows-10-11-pro-domashnyaya-onlayn-privyazka-3720021
- **源头背景说明**：东欧 Digiseller 生态老牌数字商品与 AI/流媒体自动发卡集市。

### `ggsel` — GGsel (ggsel.net)

- **官网**：https://ggsel.net/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:33+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`49954 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:33+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **586** 条（较上轮 +0），库内活跃 **586** 条
- **价格与币种**：USD: 0.03 ~ 986 (586条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `game_giftcard`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 586 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `575b8dd03858241e` | 24/7 AUTO | NO LOGIN REQUIRED | ChatGPT 6 PLUS | 1 Month | Purchase/Renewal | ChatGPT | `USD 29.0` | 质保=`-` | https://ggsel.net/en/catalog/product/24-7-auto-no-login-required-chatgpt-6-plus-1-month-purchase-renewal-chatgpt-103992673
  - `93f7cf69ae9f4044` | 24/7 | ChatGPT 6 (ASTRA) + 5.6 PLUS | SUBSCRIPTION VIA TOKEN | 1 MONTH GPT | `USD 29.0` | 质保=`-` | https://ggsel.net/en/catalog/product/24-7-chatgpt-6-astra-5-6-plus-subscription-via-token-1-month-gpt-4378425
  - `9150678a9fddf136` | AUTO | 1/3/6/12 MONTH SPOTIFY PREMIUM INDIVIDUAL/DUO/FAMILY | `USD 3.57` | 质保=`-` | https://ggsel.net/en/catalog/product/auto-1-3-6-12-month-spotify-premium-individual-duo-family-4088262
- **源头背景说明**：俄区/东欧大型数字商品与 AI 会员自动发卡集市（英文入口 /en/ 可正常返回 200 目录，避开根域 401）。

### `g2g` — G2G (g2g.com)

- **官网**：https://www.g2g.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:37:05+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`34188 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:37:05+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **185** 条（较上轮 +0），库内活跃 **214** 条（本轮过期下线 3 条）
- **价格与币种**：USD: 0.28 ~ 465.91 (185条)
- **类目**：`account_goods`, `ai_subscription`, `game_giftcard`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **真实样本对照（前 3 条）**：
  - `G1794687019123PW` | Claude Pro Subscription 1 Month - Private Account (Global) | `USD 34.99` | 质保=`-` | https://www.g2g.com/offer/G1794687019123PW?service_id=f6a1aba5-473a-4044-836a-8968bbab16d7&brand_id=c02e28f8-b410-4656-b9ee-867cc711cb44
  - `G1796007097432KN` | Claude Pro Subscription 1 Month - Shared Account (Global) | `USD 8.39` | 质保=`-` | https://www.g2g.com/offer/G1796007097432KN?service_id=f6a1aba5-473a-4044-836a-8968bbab16d7&brand_id=c02e28f8-b410-4656-b9ee-867cc711cb44
  - `G1785857574925EY` | Claude Max Subscription 1 Month - Private Account (Global) | `USD 320.0` | 质保=`-` | https://www.g2g.com/offer/G1785857574925EY?service_id=f6a1aba5-473a-4044-836a-8968bbab16d7&brand_id=c02e28f8-b410-4656-b9ee-867cc711cb44
- **源头背景说明**：全球最大英文账号/订阅/礼品卡托管市场（直连免密 sls.g2g.com/offer/search JSON 接口）。

### `funpay` — FunPay (funpay.com)

- **官网**：https://funpay.com/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:37:22+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`52807 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:37:22+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **215** 条（较上轮 +1），库内活跃 **753** 条
- **价格与币种**：USD: 0.00146 ~ 34.14 (215条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **真实样本对照（前 3 条）**：
  - `83791663` | [Canva] 🔥 7 GB AVATAR PACK: ANIME, ZXC, MATCHING, MEMES 📦 15 ARCHIVES 🚀 INSTANT DELIVERY 24/7, Without a subscription | `USD 0.0137` | 质保=`-` | https://funpay.com/en/lots/offer?id=83791663
  - `82882490` | [Canva] ✅【 FULL OPTIMIZATION + FPS BOOST 】✅, Without a subscription | `USD 0.0137` | 质保=`-` | https://funpay.com/en/lots/offer?id=82882490
  - `75336548` | [Canva] ➤ 🕸️🟦「 AUTOMATIC ISSUE, Canva Pro 6 months, activation by link, only you can see your projects」🕸️🟦, With a subscription, Pro | `USD 0.11` | 质保=`-` | https://funpay.com/en/lots/offer?id=75336548
- **源头背景说明**：俄罗斯最大 C2C 虚拟品集市（直连抓 AI/软件/流媒体/礼品卡类目页 tc-price 实时报价）。

### `coinsbee` — Coinsbee (coinsbee.com)

- **官网**：https://www.coinsbee.com/en/shop | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:29+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`13646 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `44` 次 | 上次成功 `-` | 最近失败 `2026-12-09T14:36:29+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。
- **源头背景说明**：全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。

### `z2u` — Z2U AI账号集市 (z2u.com)

- **官网**：https://www.z2u.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:38+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`11306 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:38+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **243** 条（较上轮 -2），库内活跃 **243** 条
- **价格与币种**：USD: 0.44 ~ 1320 (243条)
- **类目**：`ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 243 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `c8c814bdd451521c` | ChatGPT Plus Individual 1 Month Account - Exclusive Account - One Time Payment | `USD 7.81` | 质保=`-` | https://www.z2u.com/product-7942/CG-Plus-personal-exclusive-Account.html
  - `3a86433d9ae1abe5` | ChatGPT Plus Individual 2 Months Account - Exclusive Account | `USD 14.3` | 质保=`-` | https://www.z2u.com/product-683726/CG-Plus-Individual-2-Months-Account-Exclusive-Account.html
  - `226ecda50504e652` | ChatGPT Plus Individual 3 Months Account - Exclusive Account | `USD 33.0` | 质保=`-` | https://www.z2u.com/product-671808/CG-Plus-Individual-3-Months-Account-Exclusive-Account-One-Time-Payment.html
- **源头背景说明**：海外大型 C2C AI 账号与数字商品集市（原生支持支付宝结算），覆盖 ChatGPT/Gemini/Claude/Cursor/Perplexity/Grok/Midjourney/Copilot 等 10 大 AI 账号品类。

### `stacksocial` — StackSocial (stacksocial.com)

- **官网**：https://www.stacksocial.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:23+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`4780 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:23+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **78** 条（较上轮 +0），库内活跃 **88** 条
- **价格与币种**：USD: 9.97 ~ 1811.99 (78条)
- **类目**：`ai_subscription`, `software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 StackSocial 首页及 Software/AI 栏目解析 78 款正版特惠/买断商品
- **真实样本对照（前 3 条）**：
  - `microsoft-windows-11-pro-7` | Microsoft Windows 11 Pro | `USD 9.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-windows-11-pro-7
  - `voicetype-ai-voice-to-text-lifetime-subscription-5k-words-month` | VoiceType AI Voice-to-Text: Lifetime Subscription | `USD 19.97` | 质保=`-` | https://www.stacksocial.com/sales/voicetype-ai-voice-to-text-lifetime-subscription-5k-words-month
  - `microsoft-office-2024-professional-plus` | Microsoft Office 2024 Professional Plus for Windows: Lifetime License | `USD 49.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-office-2024-professional-plus
- **源头背景说明**：欧美正版软件/VPN/AI 工具 1~2 折终身买断官方合作平台，信息差大且带 CPS 联盟。

### `dealmirror` — DealMirror (dealmirror.com)

- **官网**：https://dealmirror.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:21+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2175 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:21+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **15** 条（较上轮 +0），库内活跃 **15** 条
- **价格与币种**：USD: 7 ~ 199 (15条)
- **类目**：`ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 15 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `344be758f2b9c8a4` | Giant WP Solutions WordPress and WooCommerce plugin collection | `USD 13.0` | 质保=`-` | https://dealmirror.com/product/giant-wp-solutions/
  - `b20d2f85c50397c8` | GoTinyURL: Branded Short Links, Bio Pages and QR Codes in One Dashboard | `USD 59.0` | 质保=`-` | https://dealmirror.com/product/gotinyurl/
  - `abb291dcb99472b1` | Decloak AI website security scanner dashboard | `USD 49.0` | 质保=`-` | https://dealmirror.com/product/decloak/
- **源头背景说明**：海外 SaaS 与 AI 工具终身买断特惠站，高佣 CPS（首页直采 50+ 买断特惠 SKU）。

### `codecanyon` — CodeCanyon (codecanyon.net)

- **官网**：https://codecanyon.net/popular_item/by_category?category=php-scripts | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:21+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1043 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:21+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **30** 条（较上轮 +0），库内活跃 **30** 条
- **价格与币种**：USD: 17 ~ 179 (30条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 30 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `65907700` | Visigoo | AI Visibility Tracker SaaS | `USD 19.0` | 质保=`-` | https://codecanyon.net/item/visigoo-ai-visibility-tracker-saas/65907700
  - `65955973` | Adsgoo | AI Marketing Ads Solution SaaS | `USD 19.0` | 质保=`-` | https://codecanyon.net/item/adsgoo-ai-marketing-ads-solution-saas/65955973
  - `22256829` | SalePro – All-in-One POS, Inventory, ERP & eCommerce | `USD 25.0` | 质保=`-` | https://codecanyon.net/item/lims-stock-manager-pro-with-pos/22256829
- **源头背景说明**：Envato 旗下 PHP/JS 成品脚本、SaaS 源码与插件市场（高毛利可二次打包/CPS）。

### `themeforest` — ThemeForest (themeforest.net)

- **官网**：https://themeforest.net/popular_item/by_category?category=wordpress | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:24+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1427 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:24+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **30** 条（较上轮 +0），库内活跃 **30** 条
- **价格与币种**：USD: 13 ~ 89 (30条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 30 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `2833226` | Avada | Website Builder For WordPress & eCommerce | `USD 69.0` | 质保=`-` | https://themeforest.net/item/avada-responsive-multipurpose-theme/2833226
  - `20264492` | WoodMart - Multipurpose WooCommerce Theme | `USD 69.0` | 质保=`-` | https://themeforest.net/item/woodmart-woocommerce-wordpress-theme/20264492
  - `5484319` | Flatsome | Multi-Purpose Responsive WooCommerce Theme | `USD 59.0` | 质保=`-` | https://themeforest.net/item/flatsome-multipurpose-responsive-woocommerce-theme/5484319
- **源头背景说明**：Envato 旗下全球最大 WordPress 主题与网站模板市场（高单价商业源码模板 CPS）。

### `gumroad` — Gumroad Discover (gumroad.com)

- **官网**：https://gumroad.com/discover | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:22+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`5971 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:22+00:00` | 最近失败 `2026-12-05T08:58:27+00:00`
- **数量**：本轮抓到 **14** 条（较上轮 +1），库内活跃 **14** 条
- **价格与币种**：EUR: 15 ~ 99 (2条) | USD: 5 ~ 380 (12条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 14 条展示条目；
- **真实样本对照（前 3 条）**：
  - `6bce2dd6e2c8a110` | Gumroad Discover (gumroad.com) - TMC Plugins Pack - Pro | `USD 100.0` | 质保=`-` | https://gumroad.com/discover
  - `3ae86e1de191fa5e` | Gumroad Discover (gumroad.com) - Iconly Pro Subscription 40,000+ icons | `USD 12.0` | 质保=`-` | https://gumroad.com/discover
  - `28c339b08b8759cb` | Gumroad Discover (gumroad.com) - 💸 Paycheck to Portfolio Membership | `USD 29.0` | 质保=`-` | https://gumroad.com/discover
- **源头背景说明**：Discover 列表由前端动态加载，启用良性 SPA 只读渲染提取公开带价商品。

### `appsumo` — AppSumo (appsumo.com)

- **官网**：https://appsumo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:21+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`440 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `44` 次 | 上次成功 `-` | 最近失败 `2026-12-09T14:36:21+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `whop` — Whop Marketplace (whop.com)

- **官网**：https://whop.com/discover/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:25+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`8081 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `44` 次 | 上次成功 `-` | 最近失败 `2026-12-09T14:36:25+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_public_catalog` — 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **处理建议**：需在 https://whop.com/discover/ 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **源头背景说明**：Marketplace 列表由客户端加载，启用良性 SPA 只读渲染提取公开带价商品。

### `apsdai` — 软代 (apsdai.com)

- **官网**：https://www.apsdai.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-09T14:36:21+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`101 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `44` 次 | 上次成功 `-` | 最近失败 `2026-12-09T14:36:21+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。
- **源头背景说明**：需注册软代分销账号登录查看正版软件代销拿货价。

### `geopriced` — GeoPriced (geopriced.com)

- **官网**：https://geopriced.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:20+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`14144 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:20+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **208** 条（较上轮 +0），库内活跃 **208** 条
- **价格与币种**：USD: 0.2 ~ 26.45 (208条)
- **类目**：`account_goods`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **真实样本对照（前 3 条）**：
  - `1password:TR` | 1Password (Turkey TR 低价区) | `USD 0.99` | 质保=`-` | https://geopriced.com/cheapest/1password
  - `1password:AR` | 1Password (Argentina AR 低价区) | `USD 1.0` | 质保=`-` | https://geopriced.com/cheapest/1password
  - `1password:EG` | 1Password (Egypt EG 低价区) | `USD 1.03` | 质保=`-` | https://geopriced.com/cheapest/1password
- **源头背景说明**：全球订阅制服务（AI/流媒体/SaaS）跨国定价套利对比雷达（抓 /cheapest/<slug>）。

### `goingbus` — 环球巴士 (goingbus.com)

- **官网**：https://cn.goingbus.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:26+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`4446 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:26+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **51** 条（较上轮 +0），库内活跃 **51** 条
- **价格与币种**：CNY: 8.88 ~ 999.99 (51条)
- **类目**：`ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过环球巴士 /best/seller + 7 个分类接口获取 51 条实时合租报价
- **真实样本对照（前 3 条）**：
  - `2` | 环球巴士 - Netflix | `CNY 29.99` | 质保=`-` | https://cn.goingbus.com/
  - `39` | 环球巴士 - ChatGPT Plus充值 | `CNY 218.88` | 质保=`-` | https://cn.goingbus.com/
  - `35` | 环球巴士 - Apple ID | `CNY 15.88` | 质保=`-` | https://cn.goingbus.com/
- **源头背景说明**：海外流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。

### `gamsgo` — GamsGo (gamsgo.com)

- **官网**：https://www.gamsgo.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:26+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`366 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `44` 次 | 上次成功 `-` | 最近失败 `2026-12-09T14:36:26+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：全球头部 AI 与流媒体合租平台（直连可正常返回 Nuxt SSR，代理节点易触发 Cloudflare 403）。

### `nf_video` — 银河录像局 (nf.video)

- **官网**：https://nf.video | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:28+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`855 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:28+00:00` | 最近失败 `-`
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

### `kelie_faka` — 可列卡网 (123456787kelie.top)

- **官网**：https://123456787kelie.top | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:13+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`15322 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:13+00:00` | 最近失败 `2026-12-07T02:06:59+00:00`
- **数量**：本轮抓到 **159** 条（较上轮 +1），库内活跃 **159** 条
- **价格与币种**：CNY: 0.08 ~ 1068 (159条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 12 个分类、去重后 159 条商品（已按目录列表字段快速采数，跳过详情页并发请求）（完整快照）
- **真实样本对照（前 3 条）**：
  - `2417` | Gmail（7天以上）-需要验证手机号码 | `CNY 3.67` | 质保=`-` | https://123456787kelie.top/#/?commodityId=2417
  - `2746` | 苹果ID已购2.99项目，共享 | `CNY 3.88` | 质保=`-` | https://123456787kelie.top/#/?commodityId=2746
  - `2377` | ChatGPT 普号版已验证手机 Codex 使用 - 无质保 | `CNY 2.11` | 质保=`-` | https://123456787kelie.top/#/?commodityId=2377
- **源头背景说明**：ACG-Faka 免登 JSON 接口；Grok Plus / 低价 Gmail 与普号源头站。

### `tuzifaka` — 兔子发卡 (tuzifaka.net)

- **官网**：https://tuzifaka.net | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:54+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1658 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:54+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **99** 条（较上轮 +0），库内活跃 **99** 条
- **价格与币种**：CNY: 2 ~ 9600 (99条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 91.9%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 99 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `1` | 苹果ID成品号（可改密）| 自带$美金已购小火箭Shadowrocket | 含密保 | 独享｜可改密码·货源不多随时涨价 | `CNY 65.9` | 质保=`-` | https://tuzifaka.net/buy/1
  - `381` | 已购小火箭 Shadowrocket｜苹果ID下载（不可改密）·到手即用 | `CNY 46.64` | 质保=`-` | https://tuzifaka.net/buy/381
  - `410` | 苹果ID老号｜不带小火箭（没买Shadowrocket）｜只能下载免费App｜含密保｜看清楚再拍 | `CNY 39.9` | 质保=`-` | https://tuzifaka.net/buy/410
- **源头背景说明**：首页直接输出 170+ AI/苹果ID/代充卡片与人民币报价及库存。

### `qifeng_ai` — 奇风 AI (shop.qifeng-ai.com)

- **官网**：https://shop.qifeng-ai.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:41+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`10071 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:41+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **13** 条（较上轮 -1），库内活跃 **13** 条
- **价格与币种**：CNY: 5 ~ 99999 (13条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 13 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `11` | AI 订阅商城分销代理资格 | `CNY 20.0` | 质保=`-` | https://shop.qifeng-ai.com/products/reseller-access
  - `32` | Claude KYC Portal 门户验证 | `CNY 200.0` | 质保=`-` | https://shop.qifeng-ai.com/products/claude-portal-verification
  - `31` | Claude KYC Persona（非门户）验证 | `CNY 100.0` | 质保=`-` | https://shop.qifeng-ai.com/products/claude-persona-verification
- **源头背景说明**：Dujiao-Next 公开接口直连；Claude KYC Persona ¥100 / Portal 门户 ¥200 / 分销代理资格。

### `yitai_ai` — 以太 AI (google7676.top)

- **官网**：https://google7676.top | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:08+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`14730 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:08+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 +0），库内活跃 **11** 条
- **价格与币种**：CNY: 19 ~ 3100 (11条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 1 个分类、去重后 11 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `9` | Gemini Pro 3-12个月Pro 随机22-26年邮箱 | `CNY 19.0` | 质保=`-` | https://google7676.top/item/9
  - `29` | Gemini Pro 3-12个月Pro 包能用Flow | `CNY 25.0` | 质保=`-` | https://google7676.top/item/29
  - `10` | Gemini Pro 3个月Pro包反重力可用GCP正常 随机22-26年邮箱 | `CNY 35.0` | 质保=`-` | https://google7676.top/item/10
- **源头背景说明**：ACG-Faka 免登 JSON 接口；Gemini Pro / Antigravity / ChatGPT / Claude 自助直充与成品号源头站（antigravityup.top 关联店铺）。

### `partnershare` — PartnerShare (partnershare.net)

- **官网**：https://www.partnershare.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-09T14:36:23+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`586 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `44` 次 | 上次成功 `-` | 最近失败 `2026-12-09T14:36:23+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.conversion_token。
- **源头背景说明**：少有支持支付宝结算的国内+出海 SaaS 联盟（含 302.AI/AdsPower/站酷海洛）；完整列表 API 需 conversion_token。

### `fanxiaoqin` — 范小钦杂货铺 (shop.fanxiaoqin0852.com)

- **官网**：https://shop.fanxiaoqin0852.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:02+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`2437 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:02+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **66** 条（较上轮 -1），库内活跃 **66** 条
- **价格与币种**：CNY: 0.9 ~ 2300 (66条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 /api/products 采集 66 条一手独立铺报价
- **真实样本对照（前 3 条）**：
  - `tunvn:111` | 🔥主推 · Muse AI 10亿Token · Gmail成品号（质保2天） | `CNY 0.9` | 质保=`-` | https://shop.fanxiaoqin0852.com/
  - `didipifa:347` | 🔥主推 · Telegram 飞机号 · 美国+1（带周会员） | `CNY 19.9` | 质保=`-` | https://shop.fanxiaoqin0852.com/
  - `didipifa:255` | 🔥主推 · Telegram 飞机号 · 美国+1（5年老号） | `CNY 12.9` | 质保=`-` | https://shop.fanxiaoqin0852.com/
- **源头背景说明**：独立个人发卡小铺，公开 /api/products 直接返回 Grok/Claude/TG/Apple ID/Muse 的人民币与 USDT 实时报价与库存。

### `zhanghao66` — 张号66 (www.zhanghao66.com)

- **官网**：https://www.zhanghao66.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:18+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`45271 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:18+00:00` | 最近失败 `2026-12-08T18:03:32+00:00`
- **数量**：本轮抓到 **36** 条（较上轮 +0），库内活跃 **36** 条
- **价格与币种**：CNY: 0.03 ~ 3080 (36条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 15 个分类、去重后 36 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `513` | 🔥Gemini正规充值pro1个月成品账号（ 本店唯一100%可用 Gemini4） | `CNY 20.0` | 质保=`-` | https://www.zhanghao66.com/item/513
  - `515` | CapCut（国际剪映）个人版 pro 账号 1 个月会员 | `CNY 10.0` | 质保=`-` | https://www.zhanghao66.com/item/515
  - `285` | GROK 专属普号（没有会员的普通号 适合用来开通 grok 会员） | `CNY 5.0` | 质保=`-` | https://www.zhanghao66.com/item/285
- **源头背景说明**：ACG-Faka 免登 JSON 接口；主售 Gemini/GPT/Claude/海外订阅，主域须走 www.zhanghao66.com（裸域可能触发连接重置），须物理隔离。

### `catcard` — 猫咔 AI (catcard.uk)

- **官网**：https://catcard.uk | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:50+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1084 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:50+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **20** 条（较上轮 +0），库内活跃 **20** 条
- **价格与币种**：CNY: 0.01 ~ 3150 (20条)
- **类目**：`account_goods`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 30.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 catcard.uk /api/products 拉取 20 个现货 AI 商品与代理资格
- **真实样本对照（前 3 条）**：
  - `44` | 【人机邮箱】普号22-24年（需申诉） | `CNY 1.5` | 质保=`-` | https://catcard.uk/products/44
  - `46` | 【GPT】Plus 一个月官方直充（质保订阅） | `CNY 125.0` | 质保=`-` | https://catcard.uk/products/46
  - `60` | 【短效接码】OpenAI Codex 接码 | `CNY 1.5` | 质保=`无售后` | https://catcard.uk/products/60
- **源头背景说明**：Claude 过 KYC 独享普号 ¥90 / 代过 ¥100 / Gemini / GPT 源头厂，站内直接支持代理资格开通。

### `onlyai` — OnlyAI (onlyai.pro)

- **官网**：https://onlyai.pro | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`18481 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:29+00:00` | 最近失败 `2026-12-08T18:03:01+00:00`
- **数量**：本轮抓到 **28** 条（较上轮 +0），库内活跃 **28** 条
- **价格与币种**：CNY: 0.55 ~ 3130 (28条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 7 个分类、去重后 28 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `46` | Claude pro【官方直充｜月卡｜风控变低，但请看清楚商品介绍】 | `CNY 136.0` | 质保=`-` | https://onlyai.pro/item/46
  - `51` | GPT PLUS【官方直充｜月卡｜质保30天订阅】 | `CNY 112.0` | 质保=`-` | https://onlyai.pro/item/51
  - `84` | 🔥 超级低价--GPT Plus 一个月成品账号【质保全程订阅和封号】 | `CNY 61.0` | 质保=`-` | https://onlyai.pro/item/84
- **源头背景说明**：ACG-Faka 免登 JSON 接口；支持 0.01 元开分站代理自动发卡，须物理隔离。

### `dalooai` — DalooAI (dalooai.com)

- **官网**：https://dalooai.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`20285 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:59+00:00` | 最近失败 `2026-12-08T18:02:37+00:00`
- **数量**：本轮抓到 **36** 条（较上轮 +0），库内活跃 **36** 条
- **价格与币种**：CNY: 0.02 ~ 3200 (36条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 12 个分类、去重后 36 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `46` | Claude pro【官方直充｜月卡｜风控变低，但请看清楚商品介绍】 | `CNY 138.0` | 质保=`-` | https://dalooai.com/item/46
  - `51` | GPT PLUS【官方直充｜月卡｜质保30天订阅】 | `CNY 125.0` | 质保=`-` | https://dalooai.com/item/51
  - `84` | 🔥 超级低价--GPT Plus 一个月成品账号【质保全程订阅和封号】 | `CNY 84.0` | 质保=`-` | https://dalooai.com/item/84
- **源头背景说明**：ACG-Faka 免登 JSON 接口；主售 AI 账号与代充，须物理隔离。

### `aisou_pro` — Aisou 智充 (aisou.pro)

- **官网**：https://aisou.pro | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:47+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`json_api` | **耗时**：`11678 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `1` 次 | 上次成功 `2026-12-09T12:31:00+00:00` | 最近失败 `2026-12-09T14:34:47+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 -34），库内活跃 **34** 条
- **未产出原因**：`ssl_error` — URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, certificate is not valid for 'aisou.pro'. (_ssl.c:1010)
- **处理建议**：目标域名存在 TLS 证书异常或网络不可达，需人工核查最新官方域名或网络连通性。
- **源头背景说明**：ACG-Faka 免登 JSON 接口；Grok+X+Cursor 三合一 Plus 等 AI 成品与代理发卡。

### `tehuio` — 特惠 AI (tehuio.com)

- **官网**：https://tehuio.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:51+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`28992 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:51+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **16** 条（较上轮 +0），库内活跃 **16** 条
- **价格与币种**：CNY: 5 ~ 3000 (16条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 4 个分类、去重后 16 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `46` | ChatGPT Go一个月 CDK 自助激活 | `CNY 34.0` | 质保=`-` | https://tehuio.com/item/46
  - `30` | 【秒冲】GPT续费一个月卡密《质保订阅不质保封号》可囤 安卓ios均支持 | `CNY 140.0` | 质保=`-` | https://tehuio.com/item/30
  - `10` | 100刀Codex API中转额度(纯Pro号池) | `CNY 100.0` | 质保=`-` | https://tehuio.com/item/10
- **源头背景说明**：ACG-Faka 免登 JSON 接口；虚拟卡 / Codex 号池 / Gemini Ultra 源头站。

### `cccrad` — CC 卡网 (cccrad.uk)

- **官网**：https://cccrad.uk | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:51+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`2644 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:51+00:00` | 最近失败 `-`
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
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`11805 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **10** 条（较上轮 +0），库内活跃 **10** 条
- **价格与币种**：CNY: 1 ~ 3300 (10条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 10 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `7` | ChatGPT Go 卡充埃及区全自动 | `CNY 28.98` | 质保=`-` | https://ai.iq6.cn/products/gptgo
  - `1` | 【菲区官充】ChatGPT Plus 月卡｜质保30天｜新开/续费均可｜自动发货 | `CNY 108.0` | 质保=`-` | https://ai.iq6.cn/products/chatgpt-plus-monthly
  - `4` | 【智利区官充】ChatGPT Pro100(10x) 月卡｜质保30天｜新开/续费均可｜自动发货 | `CNY 620.0` | 质保=`-` | https://ai.iq6.cn/products/chatgpt-pro5xz-monthly
- **源头背景说明**：Dujiao-Next 公开接口直连；GPT Go 埃及 ¥28.98 / Plus 菲区 ¥110 / Pro100 智利 ¥620 / Codex 接码 ¥1。

### `aixuvo` — 云际小铺 (aixuvo.top)

- **官网**：https://aixuvo.top | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:46+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`7787 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:46+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **212** 条（较上轮 -2），库内活跃 **212** 条
- **价格与币种**：CNY: 1.88 ~ 630 (212条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 212 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `461` | X账号购买 X成品号购买 | 附带邮箱使用权 | 首登保30分钟 | `CNY 1.88` | 质保=`-` | https://aixuvo.top/products/yunji-xxinpin
  - `591` | MUSE AI 20亿token [质保2小时] | `CNY 2.0` | 质保=`-` | https://aixuvo.top/products/9d057fb853f5cefb-2468
  - `231` | Instagram账号 已添加头像 已开启2FA | `CNY 3.0` | 质保=`-` | https://aixuvo.top/products/sku1003299-3803
- **源头背景说明**：Dujiao-Next 公开接口直连；Grok Plus 与 AI 成品号源头站。

### `xxxyan` — 乄杂货小店 (xxxyan.cc)

- **官网**：https://xxxyan.cc | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3914 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:59+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **25** 条（较上轮 +0），库内活跃 **25** 条
- **价格与币种**：CNY: 2 ~ 670 (25条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 25 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `2` | Google voice | `CNY 40.0` | 质保=`-` | https://xxxyan.cc/products/Googlevoice-account
  - `20` | Gmail(美国）2FA一年以上 | `CNY 18.0` | 质保=`-` | https://xxxyan.cc/products/Old-Gmail-Account-Usa
  - `1` | Gmail(随机)一年以上 | `CNY 7.5` | 质保=`-` | https://xxxyan.cc/products/Google-account
- **源头背景说明**：Dujiao-Next 公开接口直连；Midjourney 与 AI 代充杂货小店。

### `tcc99` — TCC99 账号批发 (tcc99.top)

- **官网**：https://tcc99.top | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:59+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`json_api` | **耗时**：`11070 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `22` 次 | 上次成功 `2026-12-07T19:13:39+00:00` | 最近失败 `2026-12-09T14:35:59+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **285** 条
- **未产出原因**：`dns_error` — URLError: <urlopen error [Errno 11004] getaddrinfo failed>
- **处理建议**：检查本地代理/网络连通性或核实目标站点最新可用域名。
- **源头背景说明**：ACG-Faka 公开 JSON；Google/Gmail/Threads/TG 批量批发源头站（280+ SKU）。

### `web3chirou` — 蔚莱云发卡 (web3chirou.com)

- **官网**：https://web3chirou.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:55+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`38917 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:55+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **361** 条（较上轮 +0），库内活跃 **361** 条
- **价格与币种**：CNY: 0.05 ~ 35000 (361条)
- **类目**：`account_goods`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 28 个分类、去重后 361 条商品（已按目录列表字段快速采数，跳过详情页并发请求）（完整快照）
- **真实样本对照（前 3 条）**：
  - `483` | TK随机地区满月白 | `CNY 2.0` | 质保=`-` | https://web3chirou.com/#/?commodityId=483
  - `705` | Gemini Pro 6个月会员自助开通 | `CNY 18.0` | 质保=`-` | https://web3chirou.com/#/?commodityId=705
  - `176` | 推特真人号 不限流 2006-2020年150-400 以上真粉 | `CNY 88.0` | 质保=`-` | https://web3chirou.com/#/?commodityId=176
- **源头背景说明**：ACG-Faka 公开 JSON；Gemini Pro/TikTok/AI 账号与代充源头站（360+ SKU）。

### `ai1hc` — AI1HC 卡网 (ai1hc.com)

- **官网**：https://ai1hc.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`30551 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:36+00:00` | 最近失败 `2026-12-08T18:02:20+00:00`
- **数量**：本轮抓到 **30** 条（较上轮 +0），库内活跃 **30** 条
- **价格与币种**：CNY: 1.2 ~ 3050 (30条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 9 个分类、去重后 30 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `46` | Claude Pro【官方直充｜月卡】 | `CNY 131.0` | 质保=`-` | https://ai1hc.com/item/46
  - `51` | GPT PLUS【官方直充｜月卡｜质保30天订阅】 | `CNY 112.0` | 质保=`-` | https://ai1hc.com/item/51
  - `84` | 🔥 超级低价--GPT Plus 一个月成品账号【质保全程订阅和封号】 | `CNY 60.0` | 质保=`-` | https://ai1hc.com/item/84
- **源头背景说明**：ACG-Faka 公开 JSON；Claude Pro 官充 / Gemini Pro / ChatGPT / Grok 源头站。

### `ycloudshop` — YCloud 商城 (ycloudshop.com)

- **官网**：https://ycloudshop.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:03+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`14981 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:03+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **32** 条（较上轮 +0），库内活跃 **32** 条
- **价格与币种**：CNY: 0.1 ~ 498 (32条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 12 个分类、去重后 32 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `5` | ChatGPT Plus/Pro/Go 代充｜原账号会员充值｜自动发货 | `CNY 158.0` | 质保=`-` | https://ycloudshop.com/product/chatgpt-plus-pro-recharge
  - `127` | Google 谷歌账号扫码验证协助｜Gemini 登录验证｜人工服务 | `CNY 48.0` | 质保=`-` | https://ycloudshop.com/product/google-login-verification
  - `125` | Gemini Ultra 家庭组拼车｜Google AI Ultra 5X/20X 月席位｜支持 Antigravity | `CNY 228.0` | 质保=`-` | https://ycloudshop.com/product/gemini-ultra-family
- **源头背景说明**：ACG-Faka 公开 JSON；ChatGPT 代充 / Google 扫码验证 / AI 成品号源头站。

### `ellaixshop` — EllaiX 小铺 (ellaixshop.com)

- **官网**：https://ellaixshop.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:01+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`37018 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:01+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **28** 条（较上轮 +0），库内活跃 **28** 条
- **价格与币种**：CNY: 4.2 ~ 150150 (28条)
- **类目**：`ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 8 个分类、去重后 28 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `164` | 官方半价资格plus会员成品号订阅质保一个月当日开，不能屯 | `CNY 9.04` | 质保=`-` | https://ellaixshop.com/item/164
  - `4` | ChatGPT Go 兑换码｜自动发码 | `CNY 5.7` | 质保=`-` | https://ellaixshop.com/item/4
  - `82` | ChatGPT Go 兑换码｜渠道三（埃及） | `CNY 4.2` | 质保=`-` | https://ellaixshop.com/item/82
- **源头背景说明**：ACG-Faka 公开 JSON；ChatGPT Plus 半价资格号 / ChatGPT Go 兑换码源头站。

### `dlswang` — DLSWang AI 铺 (dlswang.top)

- **官网**：https://dlswang.top | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`20962 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:59+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **24** 条（较上轮 +0），库内活跃 **24** 条
- **价格与币种**：CNY: 4.5 ~ 9999 (24条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 8 个分类、去重后 24 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `164` | 官方半价资格plus会员成品号订阅质保一个月当日开，不能屯 | `CNY 9.04` | 质保=`-` | https://dlswang.top/item/164
  - `4` | ChatGPT Go 兑换码｜自动发码 | `CNY 6.15` | 质保=`-` | https://dlswang.top/item/4
  - `82` | ChatGPT Go 兑换码｜渠道三（埃及） | `CNY 4.5` | 质保=`-` | https://dlswang.top/item/82
- **源头背景说明**：ACG-Faka 公开 JSON；ChatGPT Plus / Go 兑换码与 AI 账号源头站。

### `yh_mo` — YH-MO 反重力铺 (yh-mo.xyz)

- **官网**：https://yh-mo.xyz | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:36:03+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`5900 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:36:03+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4** 条（较上轮 +0），库内活跃 **4** 条
- **价格与币种**：CNY: 5 ~ 20 (4条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 3 个分类、去重后 4 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `53` | 【渠道五】Gemini pro 小米真机协议3个月成品号（随机地区，22-26年账号） | `CNY 16.5` | 质保=`-` | https://yh-mo.xyz/item/53
  - `52` | 反重力小米真机协议3个月 pro成品号（JSON文件，带账号信息。随机地区，包首登） | `CNY 20.0` | 质保=`-` | https://yh-mo.xyz/item/52
  - `33` | 反重力普号邮箱，没订阅，只过了反重力（2020--2026年邮箱） | `CNY 13.0` | 质保=`-` | https://yh-mo.xyz/item/33
- **源头背景说明**：ACG-Faka 公开 JSON；Gemini Pro / Antigravity 小米真机协议成品号源头站。

### `vipagii` — VipAGII (gpt.vipagii.com)

- **官网**：https://gpt.vipagii.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:54+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3789 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:54+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **31** 条（较上轮 +0），库内活跃 **31** 条
- **价格与币种**：CNY: 2.24 ~ 3110 (31条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 31 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `65` | Claude Pro 成品号|质保首登 | `CNY 313.6` | 质保=`-` | https://gpt.vipagii.com/products/claude-pro-ready-account
  - `66` | Claude Max 成品号 | `CNY 1568.0` | 质保=`-` | https://gpt.vipagii.com/products/claude-max-ready-account
  - `67` | Claude Ultra 成品号 | `CNY 2576.0` | 质保=`-` | https://gpt.vipagii.com/products/claude-ultra-ready-account
- **源头背景说明**：Dujiao-Next 公开 JSON；ChatGPT Plus 半价资格 / Go 埃及卡 / Codex 点数源头站。

### `lalakunaozi` — 拉拉酷脑子 AI (zh.lalakunaozi.fun)

- **官网**：https://zh.lalakunaozi.fun | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:17+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`11806 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:17+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **14** 条（较上轮 +0），库内活跃 **14** 条
- **价格与币种**：CNY: 1.5 ~ 1250 (14条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 14 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `1` | ChatGPT Plus | `CNY 120.0` | 质保=`-` | https://zh.lalakunaozi.fun/products/gpt-plus
  - `2` | ChatGPT Plus 成品号 | `CNY 85.0` | 质保=`-` | https://zh.lalakunaozi.fun/products/gpt-plus-account
  - `3` | ChatGPT Pro 5x 100刀 | `CNY 629.0` | 质保=`-` | https://zh.lalakunaozi.fun/products/gpt-pro-5x
- **源头背景说明**：Dujiao-Next 公开 JSON；ChatGPT Plus / Pro 5x 成品号源头站。

### `payforgpt` — PayForGPT (payforgpt.com)

- **官网**：https://payforgpt.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:38+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`2968 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:38+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 +0），库内活跃 **11** 条
- **价格与币种**：CNY: 80 ~ 2799 (11条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 11 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `35` | Claude Pro 成品号月卡（实卡/iOS · 过K · 可开票） | `CNY 399.0` | 质保=`-` | https://payforgpt.com/products/claude-pro-account
  - `36` | Claude Max 5x 成品号月卡（实卡/iOS · 过K · 可开票） | `CNY 1499.0` | 质保=`-` | https://payforgpt.com/products/claude-max-5x-monthly
  - `37` | Claude Max 20x 成品号月卡（实卡/iOS · 旗舰高配 · 可开票） | `CNY 2799.0` | 质保=`-` | https://payforgpt.com/products/claude-max-20x-monthly
- **源头背景说明**：Dujiao-Next 公开 JSON；Claude Pro / Max 5x / Max 20x 成品号与普票直充站。

### `hh681ai` — HH681 AI (hh681ai.vip)

- **官网**：https://hh681ai.vip | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:08+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1490 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:08+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：CNY: 110 ~ 1288 (3条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 3 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `3` | ChatGPT Pro 20x | `CNY 1288.0` | 质保=`-` | https://hh681ai.vip/products/gpt-pro-20x
  - `2` | ChatGPT Pro 5x | `CNY 688.0` | 质保=`-` | https://hh681ai.vip/products/gpt-pro-5x
  - `1` | ChatGPT Plus | `CNY 110.0` | 质保=`-` | https://hh681ai.vip/products/gpt-plus
- **源头背景说明**：Dujiao-Next 公开 JSON；ChatGPT Pro 20x / 5x / Plus 源头站。

### `llid_me` — 老霖出海 (llid.me)

- **官网**：https://llid.me | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:20+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`17889 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:20+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **54** 条（较上轮 +0），库内活跃 **54** 条
- **价格与币种**：CNY: 1.9 ~ 59.8 (54条)
- **类目**：`account_goods`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 54 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `1` | 【共享/独享 Apple ID】美区ID/港区ID免费应用下载号 | `CNY 1.9` | 质保=`-` | https://llid.me/products/gxxz
  - `2` | 美区苹果Apple ID 已购Shadowrocket【免费下载小火箭】独享可改密改密保｜共享可使用24小时 | `CNY 7.9` | 质保=`-` | https://llid.me/products/gxxhj
  - `93` | 【各国独享 苹果Apple ID】个人永久使用｜可改密可换绑 | `CNY 5.0` | 质保=`-` | https://llid.me/products/upstream-4-812-1795074538949
- **源头背景说明**：Dujiao-Next 公开 JSON；Apple ID / Antigravity 人工认证 / AI 会员源头站。

### `goodyhop` — GoodyHop (goodyhop.com)

- **官网**：https://goodyhop.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:06+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`11026 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:06+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **408** 条（较上轮 -12），库内活跃 **408** 条
- **价格与币种**：CNY: 0.04 ~ 3410.5 (408条)
- **类目**：`account_goods`, `ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 408 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `5992` | 随机地区|不足6个月或者更低|Gemini Pro | `CNY 50.0` | 质保=`-` | https://goodyhop.com/products/boomasset-gemini-pro-year-mixed
  - `6017` | Grok Plus 代充（美区·一个月） | `CNY 86.1` | 质保=`-` | https://goodyhop.com/products/grok-plus-us
  - `6018` | Grok Premium 代充（美区·一个月） | `CNY 250.0` | 质保=`-` | https://goodyhop.com/products/grok-premium-us
- **源头背景说明**：Dujiao-Next 公开 JSON；Gemini Pro / Grok Plus / ChatGPT 等 400+ SKU 源头站。

### `maihao_ai` — 买号 AI (maihao.ai)

- **官网**：https://maihao.ai | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:20+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`101921 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:20+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1000** 条（较上轮 +0），库内活跃 **1000** 条
- **价格与币种**：CNY: 0.1 ~ 220415 (1000条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 98.9%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 1000 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `42086` | 美国注册的 13 年 LinkedIn 账号 | `CNY 4507.76` | 质保=`-` | https://maihao.ai/products/13-year-old-linkedin-account-registered-in-the-us-p42086
  - `42085` | 2024 年注册的 GitHub 账号（已通过邮箱验证，含 FirstMail 恢复） | `CNY 93.26` | 质保=`-` | https://maihao.ai/products/2024-github-account-verified-with-emails-firstmail-email-including
  - `42083` | 英国注册 WhatsApp 账号（+44 手机号码验证） | `CNY 31.09` | 质保=`-` | https://maihao.ai/products/uk-registered-whatsapp-account-with-plus-44-phone-verification-p42083
- **源头背景说明**：Dujiao-Next 公开 JSON；LinkedIn / Gmail / YouTube YPP / AI 批发大站。

### `cdstools` — CDS Tools (cdstools.shop)

- **官网**：https://cdstools.shop | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:54+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`11960 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:54+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **15** 条（较上轮 +0），库内活跃 **15** 条
- **价格与币种**：CNY: 0.01 ~ 700 (15条)
- **类目**：`account_goods`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 15 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `55` | claude pro成品号（美国免k苹果邮箱） | `CNY 299.0` | 质保=`-` | https://cdstools.shop/products/34321299
  - `54` | Gemini pro一个月正价代开 | `CNY 150.0` | 质保=`-` | https://cdstools.shop/products/213123
  - `53` | Gemini ultra 一个月代开，质保订阅 | `CNY 700.0` | 质保=`-` | https://cdstools.shop/products/35322423
- **源头背景说明**：Dujiao-Next 公开 JSON；Claude Pro 免 KYC / Gemini Pro & Ultra 代开源头站。

### `dali2897` — 大力 AI 卡网 (card.dali2897.com)

- **官网**：https://card.dali2897.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:34:54+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`68281 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:34:54+00:00` | 最近失败 `2026-12-09T04:18:34+00:00`
- **数量**：本轮抓到 **56** 条（较上轮 +0），库内活跃 **56** 条
- **价格与币种**：CNY: 0.01 ~ 3080 (56条)
- **类目**：`account_goods`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 56 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `21` | 账号交流群 | `CNY 0.01` | 质保=`-` | https://card.dali2897.com/products/qxvx-card-12572
  - `109` | muse成品号充值 | `CNY 3.94` | 质保=`-` | https://card.dali2897.com/products/muse-mu
  - `198` | 微信自动加人加群群发【0封号】 | `CNY 18.8` | 质保=`-` | https://card.dali2897.com/products/dafa-wct-pc-month
- **源头背景说明**：Dujiao-Next 公开 JSON；Gemini Ultra 2.5w 积分 / Muse / AI 成品号源头站。

### `xinghaopu` — 星号铺 (xinghaopu.com)

- **官网**：https://xinghaopu.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`40465 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **692** 条（较上轮 +530），库内活跃 **692** 条
- **价格与币种**：CNY: 0.07 ~ 1029 (692条)
- **类目**：`account_goods`, `ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 692 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `283` | 长效微软邮箱令牌号子邮箱随机国家一级域名『全球随机国家，双令牌取件，众多混合域名，子邮箱无邮箱密码，一级域名，全新正规』『海外平台注册收验证码，游戏账号绑定』丨质保当天首登，自购买日起算w | `CNY 0.07` | 质保=`-` | https://xinghaopu.com/products/kayixin-6134
  - `284` | 长效微软邮箱令牌号子邮箱随机国家二级域名『全球随机国家，双令牌取件，众多混合域名，子邮箱无邮箱密码，二级域名，全新正规』『海外平台注册收验证码，游戏账号绑定』丨质保当天首登，自购买日起算w | `CNY 0.07` | 质保=`-` | https://xinghaopu.com/products/kayixin-6135
  - `293` | 长效微软邮箱令牌号子邮箱『Outlook后戳，双令牌取件，子邮箱无邮箱密码，全新正规』『海外平台注册收验证码，游戏账号绑定』丨质保当天首登，自购买日起算w | `CNY 0.07` | 质保=`-` | https://xinghaopu.com/products/kayixin-5499
- **源头背景说明**：Dujiao-Next 公开 JSON；长效微软邮箱令牌号 / AI 账号批发源头站（160+ SKU）。

### `linshou` — 临手 AI (linshou.me)

- **官网**：https://linshou.me | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-09T14:35:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`13002 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-09T14:35:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **10** 条（较上轮 +0），库内活跃 **10** 条
- **价格与币种**：CNY: 0.1 ~ 640 (10条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 10 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `20` | 官方 大流量手机卡套餐｜千兆光纤宽带办理（首次打开需要刷新几次才能正常显示 | 172号卡邀请码：66028） | `CNY 0.1` | 质保=`-` | https://linshou.me/products/haoka
  - `2` | Codex 美区实卡接码号码｜20–30天使用期 | `CNY 7.0` | 质保=`-` | https://linshou.me/products/sms
  - `21` | ChatGPT GO月卡自助卡密（质保订阅） | `CNY 33.0` | 质保=`-` | https://linshou.me/products/Go
- **源头背景说明**：Dujiao-Next 公开 JSON；Codex 美区实卡接码 / GPT Go 源头站。

### `faka_16688` — 16688 卡网货源广场 (16688.com.cn)

- **官网**：https://www.16688.com.cn | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-07T01:51:03+00:00` | **状态**：`ok` (HTTP `-`) | **方式**：`faka_16688_square_sync` | **耗时**：`928438 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-07T01:51:03+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2942** 条（基线首轮），库内活跃 **3077** 条（本轮过期下线 3 条）
- **价格与币种**：-
- **类目**：-
- **字段真实覆盖率**：
- **源头背景说明**：需配置本机商户后台 Merchant-Token（localStorage['merchant-token']），支持拉取 16688 货源供货商名片与货源商品。

### `ldxp` — 链动小铺货源广场 (wzyp.cn)

- **官网**：https://wzyp.cn | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-06T22:25:27+00:00` | **状态**：`partial` (HTTP `-`) | **方式**：`ldxp_square_sync` | **耗时**：`29422 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-06T22:25:27+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **0** 条（基线首轮），库内活跃 **6325** 条
- **未产出原因**：`-` — -
- **源头背景说明**：需配置本机商户后台 Merchant-Token（localStorage['auth-token']），支持拉取货源广场全部商家名片与商品。

---

## 五、未启用的其余备选/历史探测适配器索引（共 220 个）

| 分区 | `source_id` | 平台名 | 分级 | 说明 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `burstpro` | BurstPro 智选商城 (burstpro.ai.online) | `core_high_value` | Claude Pro/Max 自助直充 CDK ¥140（域名偶发不可达，保持监控以便人工排查）。 |
| 1 | `ccdawang` | 大王 AI (ccdawang.win) | `core_high_value` | GPT Plus 菲区半价官充 ¥55 / Pro 5x 智利 ¥625（前端有 Cloudflare 盾，仍保留持续监控与失败日志）。 |
| 1 | `kaquanjishi` | 卡券集市 (kaquanjishi.com) | `commodity_excluded` | 主营肯德基/麦当劳/咖啡餐饮代下单等日常高频消费品（非高信息差稀缺虚拟品） |
| 1 | `kaquanwang` | 卡券网 (kaquanwang.cn) | `commodity_excluded` | 主营瓶盖发卡、常规视频会员与餐饮券等日常大路货，且含大量 0.01 元引流教程 |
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
| 4 | `adguard` | AdGuard (adguard.com) | `core_high_value` | AdGuard 广告拦截与 VPN 年度/终身买断授权。 |
| 4 | `adobe` | Adobe Creative Cloud (adobe.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `affiliate_watch` | Affiliate.Watch (affiliate.watch) | `core_high_value` | 前端 SPA 动态加载联盟目录，启用良性 SPA 只读渲染尝试抓取。 |
| 4 | `aiviy` | 艾维商城 (aiviy.com) | `core_high_value` | 需联系官网在线客服申请 pid= 后走 CPS；注意强制直连(不走代理)避免切换成美元报价。 |
| 4 | `anderro` | Anderro (anderro.com) | `core_high_value` | 首页展示商家入驻与目录入口，启用良性 SPA/通用卡片解析。 |
| 4 | `apsgo` | 软购商城 (apsgo.com) | `core_high_value` | 原域名 iruan.cn 已失效；apsgo.com 首页返回 SHA-256 工作量证明 (PoW) 反爬拦截。 |
| 4 | `artlist` | Artlist (artlist.io) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `awin` | Awin (awin.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `bitwarden` | Bitwarden (bitwarden.com) | `core_high_value` | 开源密码管理器官方个人与团队付费方案。 |
| 4 | `boundlessplr` | BoundlessPLR (boundlessplr.com) | `core_high_value` | 实测通过当前出口返回 RemoteProtocolError (服务器主动断开连接)。 |
| 4 | `canva` | Canva (canva.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `cj` | CJ Affiliate (cj.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `clickbank` | ClickBank (clickbank.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `creativemarket` | Creative Market (creativemarket.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `digistore24` | Digistore24 (digistore24.com) | `core_high_value` | 具体商品与 50%~100% 佣金清单主要位于推广后台，官网支持通用提取尝试。 |
| 4 | `envato` | Envato Elements (elements.envato.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `epidemic` | Epidemic Sound (epidemicsound.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `fiverr` | Fiverr (fiverr.com) | `commodity_excluded` | 零散外包众包服务平台（非标准化高信息差虚拟品，且首页无报价并强风控） |
| 4 | `freemius` | Freemius (freemius.com) | `commodity_excluded` | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 4 | `gaoding` | 稿定设计 (gaoding.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `hellorf` | 站酷海洛 (hellorf.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `idplr` | IDPLR (idplr.com) | `core_high_value` | 12,130+ PLR/MRR 库；公开首页直接解析带价 article.mc-card 资产及 /pricing 会员计划。 |
| 4 | `impact` | Impact.com (impact.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `jvzoo` | JVZoo (jvzoo.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `lizhi` | 数码荔枝 (lizhi.shop) | `core_high_value` | 国内头部正版软件商城，union.lizhi.shop 联盟支持 5%~20% CPS（严禁自买返利）。 |
| 4 | `mairuan` | 麦软网 (mairuan.com) | `core_high_value` | 国内老牌正版软件商城；需标准浏览器 UA。 |
| 4 | `paddle` | Paddle (paddle.com) | `commodity_excluded` | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 4 | `partnerstack` | PartnerStack (partnerstack.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `plr_me` | PLR.me (plr.me) | `core_high_value` | 海外教练/内容营销 PLR 资源库，按点数计费（支持良性 SPA 渲染读取定价）。 |
| 4 | `proton` | Proton (proton.me) | `core_high_value` | Proton VPN / Mail / Drive / Pass 隐私套件官方订阅，高佣 CPS。 |
| 4 | `resellready` | ResellReady PLR (resellready.co) | `core_high_value` | 海外 PLR/MRR 数字模板商店，原生支持 Shopify /products.json 全量拉取。 |
| 4 | `setapp` | Setapp (setapp.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `shutterstock` | Shutterstock (shutterstock.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `surfshark` | Surfshark VPN (surfshark.com) | `core_high_value` | 海外高佣 VPN 与隐私安全订阅官方定价。 |
| 4 | `systemdigitalstudio` | System Digital Studio (systemdigitalstudio.com) | `core_high_value` | 海外 PLR/MRR 模板商店，原生支持 Shopify /products.json 全量拉取。 |
| 4 | `ui8` | UI8 (ui8.net) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `warriorplus` | WarriorPlus (warriorplus.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 5 | `ai302` | 302.AI (302.ai) | `core_high_value` | 302.AI 走 PartnerShare 支持现金提现；无 Key 时通过良性 SPA 读公开定价，配 Key 调 /v1/models。 |
| 5 | `aihubmix` | AIHubMix (aihubmix.com) | `core_high_value` | 公开 /models 页可解析主力模型 $/M 单价；配置 api_key 可拉取全量 /v1/models。 |
| 5 | `aliyun_bailian` | 阿里云百炼 (bailian.console.aliyun.com) | `core_high_value` | 国内最稳合规 CPS（云大使最高 35%~45% 现金提现）；官网控制台动态渲染定价。 |
| 5 | `api2d` | API2D (api2d.com) | `core_high_value` | 前端为 SPA 壳；支持良性 SPA 读取公开价格，或配 ForwardKey 调用 /v1/models。 |
| 5 | `apify` | Apify (apify.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（20%~30% 终身 CPS）。 |
| 5 | `baidu_cloud` | 百度智能云千帆 (cloud.baidu.com) | `core_high_value` | 百度智能云 CPS 推广返佣 25%~35%；模型计量报价。 |
| 5 | `civitai` | Civitai 模型社区 (civitai.com) | `commodity_excluded` | 公开 REST API 仅返回无价免费开源权重元数据，无直接价差竞争力 |
| 5 | `closeai` | CloseAI (closeai-asia.com) | `core_high_value` | 企业级 AI 中转；支持官网 SPA 读取公开报价，或配 api_key 调 /v1/models。 |
| 5 | `coze` | 扣子 Coze (coze.cn) | `core_high_value` | 支持封装智能体/插件收费；启用良性 SPA 读取官方公开计费方案。 |
| 5 | `deepinfra` | DeepInfra (deepinfra.com) | `core_high_value` | 全球低价开源大模型（Qwen/DeepSeek/Llama/FLUX/Whisper）推理 API，/models/list 公开全量单价与规格。 |
| 5 | `deepseek_api` | DeepSeek 官方开放平台 (api-docs.deepseek.com) | `core_high_value` | DeepSeek 官方 API 阶梯计价表（全网大模型底价标杆）。 |
| 5 | `descript` | Descript (descript.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（音视频剪辑 AI）。 |
| 5 | `dify` | Dify (dify.ai) | `core_high_value` | 开源 LLMOps 平台云版本公开 SaaS 套餐价。 |
| 5 | `dmxapi` | DMXAPI (dmxapi.cn) | `core_high_value` | 实测 /api/pricing 返回 403；需配置 api_key 调用 /v1/models 或通过官网 SPA 读取公开价。 |
| 5 | `elevenlabs` | ElevenLabs (elevenlabs.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（22% 循环 CPS）。 |
| 5 | `fal_ai` | fal.ai (fal.ai) | `core_high_value` | Flux / 视频生成多模态实时推理 API 平台。 |
| 5 | `fireworks_ai` | Fireworks AI (fireworks.ai) | `core_high_value` | Fireworks AI 高性价比无服务器 LLM 与微调模型官方定价。 |
| 5 | `framer` | Framer (framer.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（最高 50% CPS）。 |
| 5 | `gamma` | Gamma (gamma.app) | `core_high_value` | 海外高佣 AI SaaS 官网定价（AI PPT 生成）。 |
| 5 | `gpuprice` | GPU价网 (gpuprice.cn) | `core_high_value` | 覆盖 222+ 家海内外算力平台（国内35/海外187）、105 种显卡型号、1600+ 条统一人民币单卡小时价（每6小时更新）。 |
| 5 | `gpushare` | 恒源云 (gpushare.com) | `core_high_value` | 国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。 |
| 5 | `groq` | Groq Cloud (groq.com) | `core_high_value` | Groq LPU 超高速 LLM 推理官方每百万 Token 定价基准。 |
| 5 | `happyapi` | Happy API (happyapi.org) | `core_high_value` | 站龄 817 天老牌 AI API 中转站，兼容 OpenAI 接口；须小额充测稳定性后再规模调用。 |
| 5 | `heygen` | HeyGen (heygen.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（需 5K+ 原创视频号审）。 |
| 5 | `invideo` | InVideo AI (invideo.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（最高 50% CPS）。 |
| 5 | `liblib` | LiblibAI 哩布 (liblib.art) | `core_high_value` | 国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。 |
| 5 | `lovable` | Lovable (lovable.dev) | `core_high_value` | 海外高佣 AI SaaS 官网定价（$100/单 CPA）。 |
| 5 | `monica` | Monica AI (monica.im) | `core_high_value` | 海外高佣 AI SaaS 官网定价（境外访问 AI 助手）。 |
| 5 | `n8n` | n8n (n8n.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（30% 循环 CPS）。 |
| 5 | `naifei` | 奈飞小铺 (naifei.net) | `core_high_value` | 主域 naifei.net 实测为 WordPress 导购博客站点，真实 SKU 价格托管于独立商城跳转页；暂不混入博客文章。 |
| 5 | `openrouter` | OpenRouter (openrouter.ai) | `core_high_value` | 全球最大 LLM 路由聚合，/api/v1/models 公开全量模型按百万 Token 美元官方计价基准，兼容 OpenAI API。 |
| 5 | `opus` | OpusClip (opus.pro) | `core_high_value` | 海外高佣 AI SaaS 官网定价（短视频切片 AI）。 |
| 5 | `replicate` | Replicate (replicate.com) | `core_high_value` | 开源生图/视频/音频模型按算力秒计费平台。 |
| 5 | `runninghub` | RunningHub AI (runninghub.ai) | `core_high_value` | ComfyUI 工作流按次运行，返佣主要为站内 RH 算力币；API 需开发者密钥。 |
| 5 | `runpod` | RunPod GPU 云 (runpod.io) | `core_high_value` | 普通推荐仅返平台 Credits（不可提现），但官方 GraphQL 实时公开全量 GPU 小时价适合做算力比价表。 |
| 5 | `runwayml` | Runway (runwayml.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（AI 视频生成）。 |
| 5 | `salad` | SaladCloud (salad.com) | `core_high_value` | 全球分布式消费级 GPU 算力云，直采按档位小时单价。 |
| 5 | `shadeform` | Shadeform (shadeform.ai) | `core_high_value` | 多云 GPU 算力聚合比价，hourly_price 原生以美分/小时计价（需 /100 折算美元）。 |
| 5 | `sider` | Sider AI (sider.ai) | `core_high_value` | 海外高佣 AI SaaS 官网定价（浏览器侧边栏 AI）。 |
| 5 | `siliconflow` | 硅基流动 (siliconflow.cn) | `core_high_value` | 官网 /pricing 公开大模型每百万 Tokens 人民币定价；普通个人返佣主要抵扣站内额度。 |
| 5 | `spliiit` | Spliiit (spliiit.com) | `core_high_value` | 欧洲大型订阅合租拼车平台（覆盖影音/软件/AI 家庭车位），启用良性 SPA 读取公开价格。 |
| 5 | `suno` | Suno AI (suno.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（AI 音乐订阅）。 |
| 5 | `synthesia` | Synthesia (synthesia.io) | `core_high_value` | 海外高佣 AI SaaS 官网定价（海外数字人视频）。 |
| 5 | `tensorart` | Tensor.Art (tensor.art) | `core_high_value` | 海外模型与在线生图算力平台（受 Cloudflare 拦截）。 |
| 5 | `together_ai` | Together AI (together.ai) | `core_high_value` | 海外主流开源模型推理与微调低价 API，直采 160+ 模型每百万 Token 单价。 |
| 5 | `tokenprice` | TokenPrice 中转比价 (tokenprice.cc) | `core_high_value` | OpenPrice 姊妹站：收录 4,106+ 家在线 API 中转站实际倍率、可用率、Claude Code/Codex 专项价与 240 个热门模型每... |
| 5 | `vast_ai` | Vast.ai GPU 算力市场 (vast.ai) | `core_high_value` | 被推荐人消费 3% 现金返佣；公开 /api/v0/bundles/ 实时返回 GPU 型号、显存、每小时美元价格。 |
| 5 | `vercel` | Vercel (vercel.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（前端部署云）。 |
| 5 | `volcengine` | 火山引擎方舟 (volcengine.com) | `core_high_value` | 豆包大模型与即梦底座；可走 cakegrowth.cn 或官方 BD CPS。 |
| 5 | `webflow` | Webflow (webflow.com) | `core_high_value` | 海外高佣 AI SaaS 官网定价（最高 50% CPS）。 |
| 6 | `adspower` | AdsPower (adspower.net) | `core_high_value` | 最高 30% 循环分成。 |
| 6 | `airalo` | Airalo eSIM (airalo.com) | `core_high_value` | 全球主流旅游 eSIM（10% CPS）；官方 /api/v2/countries 免鉴权直接返回各地套餐价与流量。 |
| 6 | `aliyun` | 阿里云 (aliyun.com) | `commodity_excluded` | 常规大厂原价云首页无结构化折扣 SKU，需云大使后台活动页选品 |
| 6 | `bandwagonhost` | 搬瓦工 BandwagonHost (bwh81.net) | `core_high_value` | 22% 循环佣金，$0.01 起提，个人免网站免 KYC 直开。 |
| 6 | `bitbrowser` | 比特浏览器 (bitbrowser.cn) | `core_high_value` | 永久分成（价格由前端动态渲染）。 |
| 6 | `brightdata` | Bright Data (brightdata.com) | `core_high_value` | 企业级数据采集代理。 |
| 6 | `bunny_net` | Bunny.net (bunny.net) | `core_high_value` | CDN 与对象存储按量付费。 |
| 6 | `cloudcone` | CloudCone (cloudcone.com) | `core_high_value` | 低价海外 KVM VPS。 |
| 6 | `contabo` | Contabo (contabo.com) | `core_high_value` | 高性价比大盘鸡（实测受 Cloudflare 拦截）。 |
| 6 | `decodo` | Decodo 原Smartproxy (decodo.com) | `core_high_value` | 最高 50% 代理分润。 |
| 6 | `digitalocean` | DigitalOcean (digitalocean.com) | `core_high_value` | 全球开发者主流 VPS 云（$200/$25 CPS 与官方定价参考）。 |
| 6 | `dmit` | DMIT (dmit.io) | `core_high_value` | 高端 CN2 GIA VPS（实测受 Cloudflare 拦截）。 |
| 6 | `dolphin_anty` | Dolphin{anty} (dolphin-anty.com) | `core_high_value` | 海外指纹浏览器。 |
| 6 | `esimdb` | eSIMDB (esimdb.com) | `core_high_value` | 全球 310+ 家 eSIM 供应商实时比价聚合雷达（解析 __NUXT_DATA__）。 |
| 6 | `esims_io` | eSIMs.io 全球 eSIM 比价 (esims.io) | `core_high_value` | 聚合 Airalo/Holafly/Nomad/Yesim/Saily/MobiMatter 等 46+ 家主流旅游 eSIM 供应商各目的地最低实价。 |
| 6 | `fivesim` | 5sim 接码 (5sim.net) | `core_high_value` | 支持全自动买号与收码 API；/v1/guest/prices 返回的 cost 实测单位为 USD（美元）。 |
| 6 | `gogetssl` | GoGetSSL (gogetssl.com) | `core_high_value` | 完整 RESTful API + WHMCS 插件支持自动下单签发证书；抓 /dv-ssl/ /ov-ssl/ /ev-ssl/ /wildcard-ss... |
| 6 | `grizzlysms` | GrizzlySMS (grizzlysms.com) | `core_high_value` | SMS-Activate 停运后主力替代；公开 getPrices 价格经对照官网实测单位为 USD（美元）。 |
| 6 | `herosms` | HeroSMS (hero-sms.com) | `core_high_value` | 接码平台，须选 Non-VoIP 通道并与主资产隔离。 |
| 6 | `hetzner` | Hetzner Cloud (hetzner.com) | `core_high_value` | 欧洲极高性价比 VPS 与独立服务器官方价格目录。 |
| 6 | `holafly` | Holafly eSIM (esim.holafly.com) | `core_high_value` | 不限流量旅游 eSIM。 |
| 6 | `hongshouzhi` | 红手指 (gc.com.cn) | `core_high_value` | 云手机套餐。 |
| 6 | `hostinger` | Hostinger (hostinger.com) | `core_high_value` | 高转化虚拟主机与 VPS。 |
| 6 | `iproyal` | IPRoyal (iproyal.com) | `core_high_value` | 实测易遇 Cloudflare 403。 |
| 6 | `juicysms` | JuicySMS (juicysms.com) | `core_high_value` | 欧美低价临时实卡接码 API，收不到码不扣费（公开页从 €0.50 起）。 |
| 6 | `ldcloud` | 雷电云手机 (ldcloud.net) | `core_high_value` | 云手机套餐。 |
| 6 | `linode` | Akamai Linode (linode.com) | `core_high_value` | 老牌海外 VPS 云主机，/v4/linode/types 免登返回全量实例规格与美元月/小时报价。 |
| 6 | `lunaproxy` | LunaProxy (lunaproxy.com) | `core_high_value` | 海外住宅代理。 |
| 6 | `mobimatter` | MobiMatter eSIM (mobimatter.com) | `core_high_value` | 全球超低价 eSIM 卡聚合成交市场（从各地 SSR 套餐页直接解析真实价格与流量天数）。 |
| 6 | `morelogin` | MoreLogin (morelogin.com) | `core_high_value` | 跨境指纹浏览器。 |
| 6 | `namecheap` | Namecheap (namecheap.com) | `core_high_value` | 实测受 Cloudflare 拦截。 |
| 6 | `namesilo` | NameSilo (namesilo.com) | `core_high_value` | 实测受 Cloudflare 拦截。 |
| 6 | `onlinesim` | OnlineSim (onlinesim.io) | `core_high_value` | 老牌全球多国接码与长租号码平台，/api/getTariffs.php 公开返回服务价格与可用数量（自动下单需配 api_key）。 |
| 6 | `oxylabs` | Oxylabs (oxylabs.io) | `core_high_value` | 企业级住宅代理。 |
| 6 | `payoneer` | Payoneer (payoneer.com) | `commodity_excluded` | 跨境收款工具推广（非虚拟商品报价源） |
| 6 | `porkbun` | Porkbun 域名 (porkbun.com) | `core_high_value` | 免认证公开 JSON 接口返回全部 TLD 的首年注册、续费、转入与优惠价格。 |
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
| 6 | `textverified` | TextVerified (textverified.com) | `core_high_value` | 美国纯物理 SIM 非 VoIP 接码王（DaisySMS 停运后过 OpenAI/Claude 严风控首选）。 |
| 6 | `todesk` | ToDesk (todesk.com) | `core_high_value` | 远程控制专业版。 |
| 6 | `tradingview` | TradingView (tradingview.com) | `core_high_value` | $10~$400 CPA。 |
| 6 | `vultr` | Vultr (vultr.com) | `core_high_value` | 官方公开 /v2/plans 无需密钥即可读取全部 VPS 套餐配置与价格。 |
| 6 | `webshare` | Webshare (webshare.io) | `core_high_value` | 首月 50% + 10% 循环周结（提现需 ID KYC）。 |
| 6 | `west_cn` | 西部数码 (west.cn) | `core_high_value` | 域名注册表由前端脚本渲染（启用良性 SPA 提取公开首年价）；完整代理价需调 V2/V3 API。 |
| 6 | `wise` | Wise (wise.com) | `commodity_excluded` | 跨境汇款金融工具推广（非虚拟商品报价源） |
| 6 | `ziniao` | 紫鸟浏览器 (ziniao.com) | `core_high_value` | 跨境电商浏览器，首单 ¥30。 |
| 7 | `aliyun_market` | 阿里云云市场 (market.aliyun.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `allkeyshop` | AllKeyShop (allkeyshop.com) | `core_high_value` | 全球数字 Key 全网比价聚合雷达。 |
| 7 | `cheapshark` | CheapShark (cheapshark.com) | `core_high_value` | 免鉴权 /api/1.0/deals 实时聚合 Steam/GOG/GMG/Humble/Fanatical 等 30+ 商店游戏 Key 史低折扣。 |
| 7 | `codashop` | Codashop (codashop.com) | `core_high_value` | 官方直充渠道。 |
| 7 | `codeswholesale` | CodesWholesale (codeswholesale.com) | `core_high_value` | CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。 |
| 7 | `driffle` | Driffle (driffle.com) | `core_high_value` | Next.js SSR 完整输出热销游戏 Key、订阅卡与礼品卡实时价格及返现率。 |
| 7 | `eldorado` | Eldorado.gg (eldorado.gg) | `core_high_value` | 海外数字游戏账号/点卡交易平台，/api/flexibleOffers 免登直接返回实时报价（美元）。 |
| 7 | `eneba` | Eneba (eneba.com) | `core_high_value` | 海外主流礼品卡/游戏 Key 集市（从 /store/gift-cards 详情页读取 JSON-LD AggregateOffer）。 |
| 7 | `eshop_prices` | eShop-Prices (eshop-prices.com) | `core_high_value` | 全球 50+ 国家 Nintendo Switch eShop 跨区低价套利雷达。 |
| 7 | `ezpin` | EZPin (ezpin.com) | `core_high_value` | 强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。 |
| 7 | `fanatical` | Fanatical (fanatical.com) | `core_high_value` | 实测受 Cloudflare 403 拦截。 |
| 7 | `g2a` | G2A (g2a.com) | `core_high_value` | 个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。 |
| 7 | `gamivo` | Gamivo (gamivo.com) | `core_high_value` | 实测受 Cloudflare 拦截。 |
| 7 | `gmg` | Green Man Gaming (greenmangaming.com) | `core_high_value` | 正版 PC 游戏 Key，商业联盟提供 Catalog API。 |
| 7 | `gog` | GOG.com (gog.com) | `core_high_value` | CD Projekt 旗下 DRM-Free 正版 PC 游戏官方商城，catalog.gog.com/v1/catalog 免登返回美元报价。 |
| 7 | `humble` | Humble Bundle (humblebundle.com) | `core_high_value` | 正版游戏特惠商城，启用良性 SPA 渲染尝试抽取。 |
| 7 | `instant_gaming` | Instant Gaming (instant-gaming.com) | `core_high_value` | 全球高折扣正版游戏与充值卡平台，直采 article.item 欧元折扣价。 |
| 7 | `isthereanydeal` | IsThereAnyDeal (isthereanydeal.com) | `core_high_value` | 全球正版数字商店历史最低价与全网打折雷达（良性 SPA 提取）。 |
| 7 | `jisuapi` | 极速数据 (jisuapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `juhe` | 聚合数据 (juhe.cn) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `k4g` | K4G (k4g.com) | `core_high_value` | 全球低价软件 Key、订阅码与游戏激活码集市，从 __NEXT_DATA__ 解析美元/欧元折后价。 |
| 7 | `kinguin` | Kinguin (kinguin.net) | `core_high_value` | 个人可做 Affiliate，API 采购需企业 KYB/AML。 |
| 7 | `mtcgame` | MTCGame (mtcgame.com) | `core_high_value` | 土耳其/中东及全球折扣礼品卡直采源，抓热门礼品卡二级定价页并保留良性 SPA 回退。 |
| 7 | `offgamers` | OffGamers (offgamers.com) | `core_high_value` | API 采购需企业 KYB/AML。 |
| 7 | `qiyou_dms` | 奇游 DMS 加速器 (dms.qiyou.cn) | `core_high_value` | 个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。 |
| 7 | `rapidapi` | RapidAPI Hub (rapidapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `reloadly` | Reloadly (reloadly.com) | `core_high_value` | 纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。 |
| 7 | `royalcdkeys` | RoyalCDKeys (royalcdkeys.com) | `core_high_value` | 全球超低价 Windows/Office/软件 Key 源，原生支持 Shopify /products.json 全量拉取。 |
| 7 | `seagm` | SEAGM (seagm.com) | `core_high_value` | 东南亚及全球点卡礼品卡大盘（钻取详情页 AggregateOffer JSON-LD 最低起价）。 |
| 7 | `steam_specials` | Steam 官方特惠基准 (store.steampowered.com) | `core_high_value` | Steam 官方 /api/featuredcategories 美区美元价格基准（final_price 原生单位为美分，需 /100 折算）。 |
| 7 | `tianapi` | 天聚数行 TianAPI (tianapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `turgame` | Turgame (turgame.com) | `core_high_value` | 土耳其区跨区礼品卡核心源，钻取商品详情页解析 WooCommerce 实时售价。 |
