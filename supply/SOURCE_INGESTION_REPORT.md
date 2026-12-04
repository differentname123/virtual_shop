# 上游数据源横向对比与监测档案 (`SOURCE_INGESTION_REPORT.md`)

> **自动更新时间（UTC）**：`2026-12-04T13:21:22+00:00`  
> **数据库**：`virtual_shop`（商品集合 `supply_offers` / 状态集合 `supply_sources` / 运行审计 `supply_runs`）  
> **复盘日志**：`logs/supply_sync.log`（可读摘要，自动滚动） · `logs/supply_runs.jsonl`（逐轮逐源结构化明细）

---

## 一、总体快照与最近拉取复盘

- **已入库活跃商品总数（`supply_offers`, `active=True`）**：**37954** 条（累计含下线 48293 条）
- **已纳入运行监控源数**：**73** 个（已配置 `ENABLED_SOURCES`：**73** 个 | 全库已注册适配器 **266** 个）
- **在库原始类目分布**：`ai_subscription`: 16603 / `sms_verify`: 4693 / `account_goods`: 4450 / `game_giftcard`: 2935 / `ai_api`: 2081 / `digital_goods`: 2028 / `gpu_compute`: 1613 / `domain_ssl`: 956 / `streaming_shared`: 739 / `esim_travel`: 711 / `software`: 652 / `plr_assets`: 428 / `vps_cloud`: 51 / `proxy_ip`: 14

### 最近运行批次对比（`supply_runs`）

| Run ID | 开始时间 (UTC) | 源数 | 抓取总数 | 写入数 | 耗时 | 状态统计 | 异常告警源 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| `2d281dc4943e` | `2026-12-04T13:18:58` | 73 | 37496 | 37496 | 144254ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:43, partial:7, unreachable:2` | kelie_faka, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |
| `f1981d0fa190` | `2026-12-04T11:17:04` | 73 | 37458 | 37458 | 113253ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:43, partial:7, unreachable:2` | kelie_faka, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |
| `48e20a91aadf` | `2026-12-04T10:42:39` | 73 | 37401 | 37401 | 138897ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:43, partial:7, unreachable:2` | kelie_faka, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |
| `179c71492891` | `2026-12-04T08:40:42` | 73 | 37628 | 37628 | 117070ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:44, partial:7, unreachable:1` | zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |
| `0f75400b9b5a` | `2026-12-04T06:38:05` | 73 | 37453 | 37453 | 156788ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:42, partial:8, unreachable:2` | kelie_faka, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |
| `a0621421dd0e` | `2026-12-04T04:36:15` | 73 | 37406 | 37406 | 109477ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:43, partial:7, unreachable:2` | kelie_faka, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |
| `ffa196379f55` | `2026-12-04T02:33:44` | 73 | 37388 | 37388 | 150603ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:43, partial:7, unreachable:2` | kelie_faka, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |
| `46a034188b92` | `2026-12-04T00:30:25` | 73 | 37386 | 37386 | 203584ms | `auth_required:2, challenge_blocked:16, no_public_catalog:3, ok:43, partial:7, unreachable:2` | kelie_faka, zhanghaoya, appsumo, apsdai, partnershare, whop, gamsgo, contabo, dmit, herosms, iproyal, namecheap, namesilo, racknerd, saily, sms_man, bitrefill, coinsbee, g2a, gamivo, kinguin, mtcgame, offgamers |

---

## 二、数据源横向对比总表（便于自己横向比较）

| `source_id` | 平台名 | 分区 / 定位 | 采数协议 | 代理 | 最新状态 | 本轮(较上轮) | 在库活跃 | 耗时 | 价格与币种范围 | 异常/备注 |
| :--- | :--- | :--- | :--- | :---: | :--- | ---: | ---: | ---: | :--- | :--- |
| ★ `openprice` | [OpenPrice (openprice.club)](https://openprice.club) | 分区1 · `radar_reference` | `ssr_and_markdown` | 否 | `ok` | 11205 (+6) | 11205 | 31720ms | CNY: 0.01 ~ 11000 (11205条) | CNY: 0.01 ~ 11000 (11205条) |
| ★ `cardnav` | [卡网大全 CardNav (cardnav.xyz)](https://cardnav.xyz) | 分区1 · `radar_reference` | `ssr_html` | 否 | `ok` | 5851 (+3) | 5851 | 47410ms | CNY: 0 ~ 1e+12 (5851条) | CNY: 0 ~ 1e+12 (5851条) |
| ★ `aiapiprice` | [别买贵 (aiapiprice.com)](https://aiapiprice.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 5385 (+0) | 5385 | 20011ms | CNY: 0 ~ 4320 (5378条) | CNY: 0 ~ 4320 (5378条) |
| ★ `quanqusou` | [全渠搜 (quanqusou.com)](https://quanqusou.com) | 分区1 · `radar_reference` | `ssr_html` | 否 | `ok` | 2160 (+5) | 2160 | 27752ms | CNY: 0.01 ~ 9999 (2160条) | CNY: 0.01 ~ 9999 (2160条) |
| ★ `aiguangchang` | [AI 广场 (aiguangchang.cn)](https://www.aiguangchang.cn) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 239 (+2) | 248 | 136269ms | CNY: 0.08 ~ 12000 (239条) | CNY: 0.08 ~ 12000 (239条) |
| ★ `gpuprice` | [GPU价网 (gpuprice.cn)](https://gpuprice.cn) | 分区5 · `radar_reference` | `json_and_ssr` | 否 | `ok` | 1613 (+0) | 1613 | 33030ms | CNY: 0.09 ~ 131 (1613条) | CNY: 0.09 ~ 131 (1613条) |
| ★ `esims_io` | [eSIMs.io 全球 eSIM 比价 (esims.io)](https://esims.io) | 分区6 · `radar_reference` | `next_data_ssr` | 否 | `partial` | 453 (+0) | 453 | 27009ms | USD: 0.05 ~ 56.1 (453条) | USD: 0.05 ~ 56.1 (453条) |
| ★ `apppricelens` | [AppPriceLens (apppricelens.com)](https://apppricelens.com) | 分区1 · `radar_reference` | `html_parse` | 是 | `ok` | 11 (+0) | 12 | 11447ms | USD: 1.1 ~ 108.42 (11条) | USD: 1.1 ~ 108.42 (11条) |
| ★ `accsmarket` | [AccsMarket (accsmarket.com)](https://accsmarket.com) | 分区1 · `resale_manual` | `html_parse` | 是 | `ok` | 269 (+0) | 269 | 4966ms | USD: 0.002 ~ 375 (269条) | USD: 0.002 ~ 375 (269条) |
| ★ `darkstore` | [DarkStore (dark.shopping)](https://dark.shopping) | 分区1 · `resale_api` | `html_parse` | 是 | `ok` | 11 (-2) | 11 | 4338ms | RUB: 1.9 ~ 497.35 (11条) | RUB: 1.9 ~ 497.35 (11条) |
| ★ `firstmail` | [FirstMail (firstmail.ltd)](https://firstmail.ltd/shop/) | 分区1 · `resale_api` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 3697ms | EUR: 0.0015 ~ 0.004 (3条) | EUR: 0.0015 ~ 0.004 (3条) |
| ★ `zhanghaoya` | [账号鸭 (zhanghaoya.com)](https://www.zhanghaoya.com) | 分区1 · `resale_api` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 0 | 12124ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `fivesim` | [5sim 接码 (5sim.net)](https://5sim.net) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 2500 (+0) | 2500 | 3373ms | USD: 0.01 ~ 8.5 (2500条) | USD: 0.01 ~ 8.5 (2500条) |
| ★ `grizzlysms` | [GrizzlySMS (grizzlysms.com)](https://grizzlysms.com) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 2000 (+0) | 2000 | 3709ms | USD: 0.0056 ~ 22.5 (2000条) | USD: 0.0056 ~ 22.5 (2000条) |
| ★ `onlinesim` | [OnlineSim (onlinesim.io)](https://onlinesim.io) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 120 (+0) | 120 | 6188ms | USD: 0.08 ~ 5.73 (120条) | USD: 0.08 ~ 5.73 (120条) |
| ★ `smspva` | [SMSPVA (smspva.com)](https://smspva.com) | 分区6 · `resale_api` | `html_parse` | 是 | `partial` | 69 (+0) | 69 | 2831ms | USD: 0.01 ~ 0.65 (69条) | USD: 0.01 ~ 0.65 (69条) |
| ★ `herosms` | [HeroSMS (hero-sms.com)](https://hero-sms.com) | 分区6 · `resale_api` | `probe_only` | 是 | `challenge_blocked` | 0 (+0) | 0 | 313ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `textverified` | [TextVerified (textverified.com)](https://www.textverified.com) | 分区6 · `resale_api` | `html_parse` | 是 | `partial` | 3 (+0) | 3 | 886ms | USD: 0.1 ~ 3 (3条) | USD: 0.1 ~ 3 (3条) |
| ★ `juicysms` | [JuicySMS (juicysms.com)](https://juicysms.com) | 分区6 · `resale_api` | `html_parse` | 是 | `partial` | 1 (+0) | 1 | 456ms | EUR: 0.5 ~ 0.5 (1条) | EUR: 0.5 ~ 0.5 (1条) |
| ★ `sms_man` | [SMS-Man (sms-man.com)](https://sms-man.com) | 分区6 · `resale_api` | `probe_only` | 是 | `challenge_blocked` | 0 (+0) | 0 | 1254ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `bitrefill` | [Bitrefill (bitrefill.com)](https://www.bitrefill.com) | 分区7 · `resale_manual` | `json_api` | 是 | `challenge_blocked` | 0 (+0) | 0 | 326ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `plati_market` | [Plati.market / Digiseller (plati.io)](https://plati.market) | 分区7 · `cps_affiliate` | `json_api` | 是 | `ok` | 232 (+0) | 240 | 20193ms | USD: 0.04 ~ 348 (232条) | USD: 0.04 ~ 348 (232条) |
| ★ `wmcentre` | [WMCentre (wmcentre.net)](https://wmcentre.net/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 68 (+0) | 68 | 3098ms | EUR: 1.66 ~ 22.12 (68条) | EUR: 1.66 ~ 22.12 (68条) |
| ★ `ggsel` | [GGsel (ggsel.net)](https://ggsel.net/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 36 (+0) | 36 | 5692ms | USD: 0.03 ~ 145 (36条) | USD: 0.03 ~ 145 (36条) |
| ★ `driffle` | [Driffle (driffle.com)](https://driffle.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 107 (+1) | 170 | 26598ms | USD: 0.29 ~ 578.73 (106条) | USD: 0.29 ~ 578.73 (106条) |
| ★ `k4g` | [K4G (k4g.com)](https://k4g.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 12 (+0) | 12 | 1853ms | USD: 1.37 ~ 67.05 (12条) | USD: 1.37 ~ 67.05 (12条) |
| ★ `mtcgame` | [MTCGame (mtcgame.com)](https://www.mtcgame.com/itunes-gift-cards) | 分区7 · `resale_manual` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 992ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `royalcdkeys` | [RoyalCDKeys (royalcdkeys.com)](https://royalcdkeys.com) | 分区7 · `resale_manual` | `json_api` | 是 | `ok` | 2500 (+0) | 2500 | 15968ms | USD: 0 ~ 12411.6 (2500条) | USD: 0 ~ 12411.6 (2500条) |
| ★ `g2g` | [G2G (g2g.com)](https://www.g2g.com) | 分区7 · `resale_manual` | `json_api` | 是 | `partial` | 105 (+0) | 115 | 24594ms | USD: 0.32 ~ 639.9 (105条) | USD: 0.32 ~ 639.9 (105条) |
| ★ `funpay` | [FunPay (funpay.com)](https://funpay.com/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `partial` | 216 (+13) | 373 | 52495ms | USD: 0.0071 ~ 37.93 (216条) | USD: 0.0071 ~ 37.93 (216条) |
| ★ `g2a` | [G2A (g2a.com)](https://www.g2a.com) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `unreachable` | 0 (+0) | 0 | 63072ms | - | 状态异常=unreachable (无HTTP状态): TimeoutError: The read operation timed out |
| ★ `eneba` | [Eneba (eneba.com)](https://www.eneba.com) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `ok` | 10 (+1) | 11 | 20217ms | KRW: 1199 ~ 127959 (10条) | KRW: 1199 ~ 127959 (10条) |
| ★ `kinguin` | [Kinguin (kinguin.net)](https://www.kinguin.net) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 336ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Access Denied / WAF block |
| ★ `gamivo` | [Gamivo (gamivo.com)](https://www.gamivo.com) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 709ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `coinsbee` | [Coinsbee (coinsbee.com)](https://www.coinsbee.com/en/shop) | 分区7 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 11227ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `seagm` | [SEAGM (seagm.com)](https://www.seagm.com/card?code=gift-card) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 24 (+0) | 24 | 21259ms | CNY: 5 ~ 49.43 (24条) | CNY: 5 ~ 49.43 (24条) |
| ★ `turgame` | [Turgame (turgame.com)](https://www.turgame.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 24 (+0) | 24 | 58569ms | USD: 0.49 ~ 49.74 (24条) | USD: 0.49 ~ 49.74 (24条) |
| ★ `offgamers` | [OffGamers (offgamers.com)](https://www.offgamers.com) | 分区7 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 6261ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `stacksocial` | [StackSocial (stacksocial.com)](https://www.stacksocial.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 92 (+6) | 110 | 9622ms | USD: 9.97 ~ 1811.99 (92条) | USD: 9.97 ~ 1811.99 (92条) |
| ★ `dealmirror` | [DealMirror (dealmirror.com)](https://dealmirror.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 11 (+0) | 11 | 2436ms | USD: 7 ~ 199 (11条) | USD: 7 ~ 199 (11条) |
| ★ `codecanyon` | [CodeCanyon (codecanyon.net)](https://codecanyon.net/popular_item/by_category?category=php-scripts) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 30 (+0) | 30 | 2446ms | USD: 19 ~ 89 (30条) | USD: 19 ~ 89 (30条) |
| ★ `themeforest` | [ThemeForest (themeforest.net)](https://themeforest.net/popular_item/by_category?category=wordpress) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 30 (+0) | 30 | 2562ms | USD: 13 ~ 119 (30条) | USD: 13 ~ 119 (30条) |
| ★ `resellready` | [ResellReady PLR (resellready.co)](https://resellready.co) | 分区4 · `buyout_plr` | `json_api` | 是 | `ok` | 213 (+0) | 213 | 7060ms | USD: 0 ~ 499 (213条) | USD: 0 ~ 499 (213条) |
| ★ `systemdigitalstudio` | [System Digital Studio (systemdigitalstudio.com)](https://systemdigitalstudio.com) | 分区4 · `buyout_plr` | `json_api` | 是 | `ok` | 200 (+0) | 200 | 6954ms | USD: 6 ~ 386 (200条) | USD: 6 ~ 386 (200条) |
| ★ `idplr` | [IDPLR (idplr.com)](https://www.idplr.com) | 分区4 · `buyout_plr` | `html_parse` | 是 | `ok` | 11 (+0) | 11 | 4906ms | USD: 6.9 ~ 47 (11条) | USD: 6.9 ~ 47 (11条) |
| ★ `plr_me` | [PLR.me (plr.me)](https://www.plr.me) | 分区4 · `buyout_plr` | `browser_render` | 是 | `ok` | 4 (+0) | 4 | 11519ms | USD: 470 ~ 1870 (4条) | USD: 470 ~ 1870 (4条) |
| ★ `gumroad` | [Gumroad Discover (gumroad.com)](https://gumroad.com/discover) | 分区4 · `cps_affiliate` | `browser_render` | 是 | `ok` | 15 (+3) | 15 | 9481ms | EUR: 15 ~ 99 (2条) \| USD: 5 ~ 380 (13条) | EUR: 15 ~ 99 (2条) \| USD: 5 ~ 380 (13条) |
| ★ `appsumo` | [AppSumo (appsumo.com)](https://appsumo.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 476ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `whop` | [Whop Marketplace (whop.com)](https://whop.com/discover/) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `no_public_catalog` | 0 (+0) | 0 | 10490ms | - | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口... |
| ★ `apsdai` | [软代 (apsdai.com)](https://www.apsdai.com) | 分区4 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 259ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅... |
| ★ `porkbun` | [Porkbun 域名 (porkbun.com)](https://porkbun.com) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 900 (+0) | 900 | 10349ms | USD: 1.03 ~ 516.22 (900条) | USD: 1.03 ~ 516.22 (900条) |
| ★ `gogetssl` | [GoGetSSL (gogetssl.com)](https://www.gogetssl.com/ssl-certificates/) | 分区6 · `resale_api` | `html_parse` | 是 | `ok` | 56 (+0) | 56 | 8597ms | USD: 1 ~ 982.24 (56条) | USD: 1 ~ 982.24 (56条) |
| ★ `proxy_seller` | [Proxy-Seller (proxy-seller.com)](https://proxy-seller.com/pricing/) | 分区6 · `resale_api` | `html_parse` | 是 | `ok` | 5 (+0) | 5 | 2976ms | USD: 0.02 ~ 10 (5条) | USD: 0.02 ~ 10 (5条) |
| ★ `decodo` | [Decodo 原Smartproxy (decodo.com)](https://decodo.com/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 8 (+0) | 8 | 2718ms | USD: 2 ~ 4 (8条) | USD: 2 ~ 4 (8条) |
| ★ `webshare` | [Webshare (webshare.io)](https://www.webshare.io/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 1512ms | USD: 3.5 ~ 3.5 (1条) | USD: 3.5 ~ 3.5 (1条) |
| ★ `bandwagonhost` | [搬瓦工 BandwagonHost (bwh81.net)](https://bwh81.net/cart.php) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 51 (+0) | 51 | 1962ms | USD: 19.99 ~ 1889.99 (51条) | USD: 19.99 ~ 1889.99 (51条) |
| ★ `racknerd` | [RackNerd (racknerd.com)](https://www.racknerd.com/BlackFriday/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 304ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `dmit` | [DMIT (dmit.io)](https://www.dmit.io/pages/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 498ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `contabo` | [Contabo (contabo.com)](https://contabo.com/en/vps/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 1609ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `iproyal` | [IPRoyal (iproyal.com)](https://iproyal.com/pricing/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 463ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `saily` | [Saily eSIM (saily.com)](https://saily.com) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 315ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `mobimatter` | [MobiMatter eSIM (mobimatter.com)](https://mobimatter.com) | 分区6 · `resale_manual` | `html_parse` | 是 | `ok` | 172 (+0) | 172 | 8447ms | USD: 0.67 ~ 89.99 (172条) | USD: 0.67 ~ 89.99 (172条) |
| ★ `esimdb` | [eSIMDB (esimdb.com)](https://esimdb.com) | 分区6 · `radar_reference` | `html_parse` | 是 | `partial` | 86 (+0) | 86 | 16243ms | EUR: 10.99 ~ 14.9 (2条) \| USD: 4 ~ 59 (84条) | EUR: 10.99 ~ 14.9 (2条) \| USD: 4 ~ 59 (84条) |
| ★ `geopriced` | [GeoPriced (geopriced.com)](https://geopriced.com) | 分区1 · `radar_reference` | `html_parse` | 是 | `ok` | 208 (+0) | 208 | 27757ms | USD: 0.2 ~ 26.45 (208条) | USD: 0.2 ~ 26.45 (208条) |
| ★ `namecheap` | [Namecheap (namecheap.com)](https://www.namecheap.com/domains/registration/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 459ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `namesilo` | [NameSilo (namesilo.com)](https://www.namesilo.com/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 391ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `goingbus` | [环球巴士 (goingbus.com)](https://cn.goingbus.com) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 52 (+0) | 52 | 15802ms | CNY: 8.88 ~ 999.99 (52条) | CNY: 8.88 ~ 999.99 (52条) |
| ★ `gamsgo` | [GamsGo (gamsgo.com)](https://www.gamsgo.com) | 分区5 · `cps_affiliate` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 0 | 1344ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `nf_video` | [银河录像局 (nf.video)](https://nf.video) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 29 (+0) | 29 | 12083ms | CNY: 1 ~ 6900 (29条) | CNY: 1 ~ 6900 (29条) |
| ★ `kelie_faka` | [可列卡网 (123456787kelie.top)](https://123456787kelie.top) | 分区1 · `resale_manual` | `json_api` | 否 | `unreachable` | 0 (+0) | 191 | 6715ms | - | 状态异常=unreachable (HTTP=520): Unexpected HTTP 520 from https://123456787kelie.top/u... |
| ★ `tuzifaka` | [兔子发卡 (tuzifaka.net)](https://tuzifaka.net) | 分区1 · `resale_manual` | `html_parse` | 否 | `ok` | 80 (+0) | 80 | 12413ms | CNY: 2 ~ 4000 (80条) | CNY: 2 ~ 4000 (80条) |
| ★ `qifeng_ai` | [奇风 AI (shop.qifeng-ai.com)](https://shop.qifeng-ai.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 15 (+0) | 15 | 13686ms | CNY: 5 ~ 99999 (15条) | CNY: 5 ~ 99999 (15条) |
| ★ `partnershare` | [PartnerShare (partnershare.net)](https://www.partnershare.net) | 分区4 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1082ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.partnershare.net/saas/），但... |

---

## 三、未成功拉取 / 异常拦截源头排查清单

| `source_id` | 平台与原站链接 | 原始网址 | 最新状态 | 失败 / 拦截原因 | 手动排查与解锁参考 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `zhanghaoya` | [账号鸭 (zhanghaoya.com)](https://www.zhanghaoya.com) | `https://www.zhanghaoya.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `herosms` | [HeroSMS (hero-sms.com)](https://hero-sms.com) | `https://hero-sms.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 注册 HeroSMS 账户领取 API Key 并调用标准 action=getPrices/getNumber 接口（已先抓首页公开起价）。 |
| `sms_man` | [SMS-Man (sms-man.com)](https://sms-man.com) | `https://sms-man.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 在 SMS-Man 注册获取 token 后调用 /control/get-prices。 |
| `bitrefill` | [Bitrefill (bitrefill.com)](https://www.bitrefill.com) | `https://www.bitrefill.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `mtcgame` | [MTCGame (mtcgame.com)](https://www.mtcgame.com/itunes-gift-cards) | `https://www.mtcgame.com/itunes-gift-cards` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `g2a` | [G2A (g2a.com)](https://www.g2a.com) | `https://www.g2a.com` | `unreachable` | 状态异常=unreachable (无HTTP状态): TimeoutError: The read operation timed out | 检查本地代理/网络连通性或核实目标站点最新可用域名。 |
| `kinguin` | [Kinguin (kinguin.net)](https://www.kinguin.net) | `https://www.kinguin.net` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Access Denied / WAF block | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `gamivo` | [Gamivo (gamivo.com)](https://www.gamivo.com) | `https://www.gamivo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `coinsbee` | [Coinsbee (coinsbee.com)](https://www.coinsbee.com/en/shop) | `https://www.coinsbee.com/en/shop` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。 |
| `offgamers` | [OffGamers (offgamers.com)](https://www.offgamers.com) | `https://www.offgamers.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | API 采购需企业 KYB/AML。 |
| `appsumo` | [AppSumo (appsumo.com)](https://appsumo.com) | `https://appsumo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `whop` | [Whop Marketplace (whop.com)](https://whop.com/discover/) | `https://whop.com/discover/` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 | 需在 https://whop.com/discover/ 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。 |
| `apsdai` | [软代 (apsdai.com)](https://www.apsdai.com) | `https://www.apsdai.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。 |
| `racknerd` | [RackNerd (racknerd.com)](https://www.racknerd.com/BlackFriday/) | `https://www.racknerd.com/BlackFriday/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `dmit` | [DMIT (dmit.io)](https://www.dmit.io/pages/pricing) | `https://www.dmit.io/pages/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `contabo` | [Contabo (contabo.com)](https://contabo.com/en/vps/) | `https://contabo.com/en/vps/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `iproyal` | [IPRoyal (iproyal.com)](https://iproyal.com/pricing/) | `https://iproyal.com/pricing/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `saily` | [Saily eSIM (saily.com)](https://saily.com) | `https://saily.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `namecheap` | [Namecheap (namecheap.com)](https://www.namecheap.com/domains/registration/) | `https://www.namecheap.com/domains/registration/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `namesilo` | [NameSilo (namesilo.com)](https://www.namesilo.com/pricing) | `https://www.namesilo.com/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `gamsgo` | [GamsGo (gamsgo.com)](https://www.gamsgo.com) | `https://www.gamsgo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `kelie_faka` | [可列卡网 (123456787kelie.top)](https://123456787kelie.top) | `https://123456787kelie.top` | `unreachable` | 状态异常=unreachable (HTTP=520): Unexpected HTTP 520 from https://123456787kelie.top/user/api/index/data | 人工打开原站核实商品页面与接口状态 |
| `partnershare` | [PartnerShare (partnershare.net)](https://www.partnershare.net) | `https://www.partnershare.net` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.co... |

---

## 四、各已接入源详细档案（字段覆盖率与真实样本对照）

### `openprice` — OpenPrice (openprice.club)

- **官网**：https://openprice.club | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_and_markdown` | **耗时**：`31720 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11205** 条（较上轮 +6），库内活跃 **11205** 条
- **价格与币种**：CNY: 0.01 ~ 11000 (11205条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 37.4%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：SSR 抓取 61/61 个品类页 + 回退/官方对照，共 11205 条报价
- **真实样本对照（前 3 条）**：
  - `ssr:gemini:1d598ae24fd4aea1` | 谷歌 Antigravity反重力验证问题解决｜99%通过率 | `CNY 3.9` | 质保=`-` | https://www.llid.me/products/Antigravity
  - `ssr:gemini:f90c2abff291971b` | 【Gemini Pro 3-6个月会员成品号】免费送永久美区谷歌邮箱｜包含反重力Antigravity | `CNY 40.99` | 质保=`-` | https://www.llid.me/products/gemini
  - `ssr:gemini:138b6ab54693875e` | 谷歌账号 Antigravity 反重力二次验证解决｜99%通过率 | `CNY 3.9` | 质保=`-` | https://www.kmdian.com/shop/LLID/p/KM57309910
- **源头背景说明**：聚合 1,950+ 家第三方卡网 AI 订阅报价；含低价成品号与代充，须与实名资产隔离使用。

### `cardnav` — 卡网大全 CardNav (cardnav.xyz)

- **官网**：https://cardnav.xyz | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_html` | **耗时**：`47410 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5851** 条（较上轮 +3），库内活跃 **5851** 条
- **价格与币种**：CNY: 0 ~ 1e+12 (5851条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 22.2%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：遍历 91/91 个 CardNav 品类页，去重入库 5851 条报价
- **真实样本对照（前 3 条）**：
  - `6793460db0d17adc` | 【源头・自营新号】Codex plus成品号 新开gmail邮箱越南实卡 非日抛iospay/googlepay谷歌邮箱质保首登支持登录网页，支持登录codex（需要接吗） | `CNY 39.6` | 质保=`-` | https://www.16688.com.cn/goods/G93708879
  - `c6391356385aef85` | 【稳・新号・店铺自营 质保首登 】 PLUS独享成品号Codex越南gmail邮箱手搓ios pay丨google pay谷歌邮箱|实卡稳定渠道|已稳定28天 未接*码 | `CNY 37.27` | 质保=`-` | https://www.16688.com.cn/goods/G29630943
  - `2daeffbc2699d1e6` | GPT PLUS【官方直充｜月卡｜质保30天订阅】 | `CNY 127.0` | 质保=`-` | https://aizzx.me/item/51
- **源头背景说明**：聚合 1,095+ 家卡网、5.3万+ AI/软件/会员/代理/接码商品，91 个品类 SSR 直出且附直达原店铺外链。

### `aiapiprice` — 别买贵 (aiapiprice.com)

- **官网**：https://aiapiprice.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`20011 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5385** 条（较上轮 +0），库内活跃 **5385** 条
- **价格与币种**：CNY: 0 ~ 4320 (5378条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 99.9%, `currency` 99.9%, `url` 100.0%, `in_stock` 99.4%, `warranty` 33.9%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：抓取 59 个干净品类 JSON + 561 家 API 中转站，共 5385 条实时报价（失败 SKU: 0）
- **真实样本对照（前 3 条）**：
  - `sku:antigravity:eeac2928163f9f3b` | Gemini 白号成品号｜已过 18+ 免改区｜包反重力 Antigravity 可用｜带 RT 带 2FA | `CNY 33.88` | 质保=`-` | https://wzyp.cn/shop/DFT712GK
  - `sku:antigravity:2801b42fdf765599` | Antigravity成品号（需要网页验证）丨Geminipro正常用，协议开通4模型可用丨质保半小时登陆发货格式为账号-密码-2fa-rt | `CNY 40.0` | 质保=`-` | https://www.16688.com.cn/shop/S458074
  - `sku:antigravity:906ec6df9a9dafbd` | 反重力资格号带RT | 高权重 | 有真实痕迹 | 已过反重力验证 |可直接激活Pro | `CNY 45.5` | 质保=`-` | https://pay.ldxp.cn/shop/GU3XQH61
- **源头背景说明**：官方提供 /api/index.json、/data/<sku>.json（48 个干净品类）与 /api/relays.json（568 家中转站）。

### `quanqusou` — 全渠搜 (quanqusou.com)

- **官网**：https://quanqusou.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:02+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`ssr_html` | **耗时**：`27752 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:02+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2160** 条（较上轮 +5），库内活跃 **2160** 条
- **价格与币种**：CNY: 0.01 ~ 9999 (2160条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 83.7%, `warranty` 100.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：遍历 54/54 个全渠搜频道，去重入库 2160 条报价
- **真实样本对照（前 3 条）**：
  - `raw_8456805b-b727-4f77-aae5-5fd57afd90ef` | ChatGPT Plus 巴西渠道成品账号 | 邮箱----密码----2fa | `CNY 7.0` | 质保=`仅首登质保（1小时内）` | https://www.16688.store/goods/G26405937
  - `raw_bb9fb4c3-fbf3-475a-a376-e266bd0e5087` | ChatGPT Plus 成品号 | 11.27号新产 · 未接🐴 · IC邮箱 · 账密2FA格式 · 质保一小时 · gopay渠道 | `CNY 8.8` | 质保=`仅首登质保（1小时内）` | https://www.16688.store/goods/G94273607
  - `raw_72712ee3-9642-4e37-afc1-c73c808e1438` | ChatGPT Plus 成品号 | 质保首登 · 未接马 · 邮箱账密+2FA登录 · 邮箱----密码----2FA · 下单后 60 分钟内 · plus试用账号 | `CNY 8.88` | 质保=`仅首登质保（1小时内）` | https://wzyp.cn/item/8rew9e
- **源头背景说明**：按细类目直接输出 16688/链动小铺/独角数卡等在售商品、库存、质保、销量与直达买链（含 Apple ID/接码/AI）。

### `aiguangchang` — AI 广场 (aiguangchang.cn)

- **官网**：https://www.aiguangchang.cn | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`136269 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **239** 条（较上轮 +2），库内活跃 **248** 条
- **价格与币种**：CNY: 0.08 ~ 12000 (239条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /price-check/query 实测 13 组关键词 + /sites 站点目录，去重入库 239 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）
- **真实样本对照（前 3 条）**：
  - `9dc1bd85ca853c8c` | Chatgpt Free 普号(hotmail 含快捷取件) | `CNY 0.3` | 质保=`-` | https://www.aiguangchang.cn/site/20
  - `f9b9cbbdd17fd79f` | GPT UPI提链 ⚠️ 無掃碼渠道請勿下單！ | `CNY 3.0` | 质保=`-` | https://www.aiguangchang.cn/site/45
  - `1e487d4ea7c8efea` | ChatGPT普号 高质量手工注册老号 | `CNY 10.0` | 质保=`-` | https://www.aiguangchang.cn/site/12
- **源头背景说明**：32 个 AI 代充/账号卡网实时比价 + 收录站点导航。

### `gpuprice` — GPU价网 (gpuprice.cn)

- **官网**：https://gpuprice.cn | **定位**：`radar_reference` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:27+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_and_ssr` | **耗时**：`33030 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:27+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1613** 条（较上轮 +0），库内活跃 **1613** 条
- **价格与币种**：CNY: 0.09 ~ 131 (1613条)
- **类目**：`gpu_compute`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 11.5%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：读取 104/104 个 GPU 型号页，入库 1613 条平台小时报价
- **真实样本对照（前 3 条）**：
  - `07ad7cae09656e4d` | D算力（亿速云） - RTX 4090 24GB (官网活动价) | `CNY 0.98` | 质保=`-` | https://www.ddd.cn/
  - `514162619d29784a` | 算家云 - RTX 4090 24GB | `CNY 1.24` | 质保=`-` | https://suanjiayun.com/
  - `2273b21ead5b326d` | 算力自由 - RTX 4090 24GB (起步价) | `CNY 1.38` | 质保=`-` | https://www.gpufree.cn/home
- **源头背景说明**：覆盖 222+ 家海内外算力平台（国内35/海外187）、105 种显卡型号、1600+ 条统一人民币单卡小时价（每6小时更新）。

### `esims_io` — eSIMs.io 全球 eSIM 比价 (esims.io)

- **官网**：https://esims.io | **定位**：`radar_reference` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:30+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`next_data_ssr` | **耗时**：`27009 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:30+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **453** 条（较上轮 +0），库内活跃 **453** 条
- **价格与币种**：USD: 0.05 ~ 56.1 (453条)
- **类目**：`esim_travel`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：抓取 28/31 个国家/大洲页，聚合 453 条跨供应商 eSIM 报价
- **真实样本对照（前 3 条）**：
  - `02420102477fe1` | [japan] MyTravel eSIM - Asia (14 areas) 1GB 7Days - 0.3€ - First 5 buyers only | `USD 0.33` | 质保=`-` | https://esims.io/en/countries/japan
  - `894512020309881` | [japan] BNESIM - Surf 20 GB in Japan for 30 days | `USD 7.65` | 质保=`-` | https://esims.io/en/countries/japan
  - `066612010240153a5` | [japan] Redteago - Japan | `USD 3.9` | 质保=`-` | https://esims.io/en/countries/japan
- **源头背景说明**：聚合 Airalo/Holafly/Nomad/Yesim/Saily/MobiMatter 等 46+ 家主流旅游 eSIM 供应商各目的地最低实价。

### `apppricelens` — AppPriceLens (apppricelens.com)

- **官网**：https://apppricelens.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`11447 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 +0），库内活跃 **12** 条
- **价格与币种**：USD: 1.1 ~ 108.42 (11条)
- **类目**：`ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 AppPriceLens 解析 11 款核心 AI/效率工具的全球最低官方区与折合美元价
- **真实样本对照（前 3 条）**：
  - `chatgpt-6448311069` | ChatGPT（全球最低 🇮🇩 Indonesia Asia） | `USD 4.07` | 质保=`-` | https://apppricelens.com/app/chatgpt-6448311069
  - `claude-by-anthropic-6473753684` | Claude by Anthropic（全球最低 🇮🇩 Indonesia Asia） | `USD 108.42` | 质保=`-` | https://apppricelens.com/app/claude-by-anthropic-6473753684
  - `google-gemini-6477489729` | Google Gemini（全球最低 🇰🇷 South Korea Asia） | `USD 1.52` | 质保=`-` | https://apppricelens.com/app/google-gemini-6477489729
- **源头背景说明**：全球 50+ 国家 App Store 订阅真实最低价区对照基准，自动识别 ChatGPT/Claude/Grok/Notion/Shadowrocket 最便宜国家。

### `accsmarket` — AccsMarket (accsmarket.com)

- **官网**：https://accsmarket.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`4966 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **269** 条（较上轮 +0），库内活跃 **269** 条
- **价格与币种**：USD: 0.002 ~ 375 (269条)
- **类目**：`account_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 269 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `37203` | GMail accounts | mix. May require confirmation via SMS. Email not included. 2fa is included in set. Registered with MIX ip. | `USD 0.13` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-may-require-confirmation-via-sms-email-not-included-2fa-is-included-in-set-registered-with-mix-ip-37203
  - `31418` | GMail accounts | mix. Email included without password. Registered with MIX ip. | `USD 0.278` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-confirm-email-included-without-password-registered-with-mix-ip-31418
  - `37200` | GMail accounts | mix. May require confirmation via SMS. Email included, may not work (does not affect the operation of the main account). Registered with MIX i… | `USD 0.278` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-may-require-confirmation-via-sms-email-included-may-not-work-does-not-affect-the-operation-of-the-main-account-registered-with-mix-ip
- **源头背景说明**：全球老牌社媒/邮箱/AI 账号批量采购市场，公开价格与库存目录（260+ SKU）。

### `darkstore` — DarkStore (dark.shopping)

- **官网**：https://dark.shopping | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`4338 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 -2），库内活跃 **11** 条
- **价格与币种**：RUB: 1.9 ~ 497.35 (11条)
- **类目**：`account_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 11 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `603f22648cb196d2` | Gmail | USED SELFREG | `RUB 7.25` | 质保=`-` | https://darkstore.bz/product/gmail-with-submail-used-full-valid-100-garanty-4-hour-live-4-24
  - `5d2a824f2ece73ad` | АВТОРЕГИ gmail | Подтверждены по смс | Не требуют смс при входе | Отлежка mix | Premium качество | 24-48h live | `RUB 24.65` | 质保=`-` | https://darkstore.bz/product/avtoregi-gmail-podtverzdeny-po-sms-ne-trebuut-sms-pri-vhode-otlezka-do-2h-mesacev-premium-kacestvo
  - `f22131da84b78a1f` | OUTLOOK ACCOUNTS | 1 MONTH AGED | WEB LOGIN | OAUTH2 TOKEN | POP3, IMAP, SMTP ACTIVATED | `RUB 1.9` | 质保=`-` | https://darkstore.bz/product/akkaunty-outlook-akkaunty-vida-poctaoutlookcom-pol-mix-aktivirovany-pop3-smtp-imap
- **源头背景说明**：俄区自动化批量账号发卡大市，公开卢布报价与库存。

### `firstmail` — FirstMail (firstmail.ltd)

- **官网**：https://firstmail.ltd/shop/ | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:18:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3697 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:18:58+00:00` | 最近失败 `-`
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
- **最近拉取**：`2026-12-04T13:19:17+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`12124 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:17+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：主售海外社媒/邮箱/Google/Apple ID，属高敏灰区；有卡密提取 API (/store/ga/account)。

### `fivesim` — 5sim 接码 (5sim.net)

- **官网**：https://5sim.net | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:30+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3373 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:30+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2500** 条（较上轮 +0），库内活跃 **2500** 条
- **价格与币种**：USD: 0.01 ~ 8.5 (2500条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 5sim 全量接口聚合出 33821 条有货通道（币种已核准为 USD），入库前 2500 条
- **真实样本对照（前 3 条）**：
  - `discord:nigeria` | 5sim [discord] @ nigeria | `USD 0.1538` | 质保=`-` | https://5sim.net/free
  - `google:england` | 5sim [google] @ england | `USD 0.185` | 质保=`-` | https://5sim.net/free
  - `twitter:nigeria` | 5sim [twitter] @ nigeria | `USD 0.1316` | 质保=`-` | https://5sim.net/free
- **源头背景说明**：支持全自动买号与收码 API；/v1/guest/prices 返回的 cost 实测单位为 USD（美元）。

### `grizzlysms` — GrizzlySMS (grizzlysms.com)

- **官网**：https://grizzlysms.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:33+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3709 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:33+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2000** 条（较上轮 +0），库内活跃 **2000** 条
- **价格与币种**：USD: 0.0056 ~ 22.5 (2000条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：GrizzlySMS getPrices 共 85605 条有货通道（币种已核准为 USD），保留高可用前 2000 条
- **真实样本对照（前 3 条）**：
  - `ds:87` | GrizzlySMS [ds] country=87 | `USD 0.03` | 质保=`-` | https://grizzlysms.com/prices
  - `go:28` | GrizzlySMS [go] country=28 | `USD 0.11` | 质保=`-` | https://grizzlysms.com/prices
  - `go:42` | GrizzlySMS [go] country=42 | `USD 0.11` | 质保=`-` | https://grizzlysms.com/prices
- **源头背景说明**：SMS-Activate 停运后主力替代；公开 getPrices 价格经对照官网实测单位为 USD（美元）。

### `onlinesim` — OnlineSim (onlinesim.io)

- **官网**：https://onlinesim.io | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:38+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`6188 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:38+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **120** 条（较上轮 +0），库内活跃 **120** 条
- **价格与币种**：USD: 0.08 ~ 5.73 (120条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 OnlineSim /api/getTariffs.php 拉取美/英/荷/德共 120 条接码项目实时报价
- **真实样本对照（前 3 条）**：
  - `US:vkcom` | OnlineSim US - VKontakte + Mail.ru | `USD 1.0` | 质保=`-` | https://onlinesim.io
  - `US:3223` | OnlineSim US - Facebook | `USD 1.37` | 质保=`-` | https://onlinesim.io
  - `US:google` | OnlineSim US - Google (Youtube, Gmail) | `USD 2.47` | 质保=`-` | https://onlinesim.io
- **源头背景说明**：老牌全球多国接码与长租号码平台，/api/getTariffs.php 公开返回服务价格与可用数量（自动下单需配 api_key）。

### `smspva` — SMSPVA (smspva.com)

- **官网**：https://smspva.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-04T13:19:44+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2831 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:44+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **69** 条（较上轮 +0），库内活跃 **69** 条
- **价格与币种**：USD: 0.01 ~ 0.65 (69条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：已从公开页面抓取 69 条展示条目；完整实时后台报价仍需：在 SMSPVA 注册并获取 apikey 调用 priemnik.php 读价与取号（已先抓首页 60+ 国家起价）。
- **真实样本对照（前 3 条）**：
  - `d647ecd71db7987a` | SMSPVA Unt. Kingdom | `USD 0.07` | 质保=`-` | https://smspva.com/country/united-kingdom
  - `04a42f70b4768bb2` | SMSPVA United States | `USD 0.65` | 质保=`-` | https://smspva.com/country/usa
  - `e719e9bbf82cf107` | SMSPVA France | `USD 0.1` | 质保=`-` | https://smspva.com/country/france
- **源头背景说明**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

### `herosms` — HeroSMS (hero-sms.com)

- **官网**：https://hero-sms.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-04T13:19:35+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`probe_only` | **耗时**：`313 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:35+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：注册 HeroSMS 账户领取 API Key 并调用标准 action=getPrices/getNumber 接口（已先抓首页公开起价）。
- **源头背景说明**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

### `textverified` — TextVerified (textverified.com)

- **官网**：https://www.textverified.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-04T13:19:44+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`886 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:44+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 0.1 ~ 3 (3条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：已从公开页面抓取 3 条展示条目；完整实时后台报价仍需：在 https://www.textverified.com 注册充值并配置 api_key 可调全自动 API；已先抽取公开定价供比对。
- **真实样本对照（前 3 条）**：
  - `d898c871142a24ad` | TextVerified - Verifications | `USD 0.1` | 质保=`-` | https://www.textverified.com
  - `e6cdc2ff2029b2ee` | TextVerified - Short-Term Rentals | `USD 1.2` | 质保=`-` | https://www.textverified.com
  - `59889e169a072b62` | TextVerified - Long-Term Rentals | `USD 3.0` | 质保=`-` | https://www.textverified.com
- **源头背景说明**：美国纯物理 SIM 非 VoIP 接码王（DaisySMS 停运后过 OpenAI/Claude 严风控首选）。

### `juicysms` — JuicySMS (juicysms.com)

- **官网**：https://juicysms.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-04T13:19:36+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`456 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：EUR: 0.5 ~ 0.5 (1条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：已从公开页面抓取 1 条展示条目；完整实时后台报价仍需：在 https://juicysms.com 注册充值并配置 api_key 可调全自动 API；已先抽取公开定价供比对。
- **真实样本对照（前 3 条）**：
  - `76935b62902aa18c` | JuicySMS SMS Verification Service | `EUR 0.5` | 质保=`-` | https://juicysms.com
- **源头背景说明**：欧美低价临时实卡接码 API，收不到码不扣费（公开页从 €0.50 起）。

### `sms_man` — SMS-Man (sms-man.com)

- **官网**：https://sms-man.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-04T13:19:44+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`probe_only` | **耗时**：`1254 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:44+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：在 SMS-Man 注册获取 token 后调用 /control/get-prices。
- **源头背景说明**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

### `bitrefill` — Bitrefill (bitrefill.com)

- **官网**：https://www.bitrefill.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:45+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`json_api` | **耗时**：`326 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:45+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：全球主流礼品卡与预付卡平台，/api/omni 公开返回结构化商品与面额区间。

### `plati_market` — Plati.market / Digiseller (plati.io)

- **官网**：https://plati.market | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:57+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`20193 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:57+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **232** 条（较上轮 +0），库内活跃 **240** 条
- **价格与币种**：USD: 0.04 ~ 348 (232条)
- **类目**：`ai_subscription`, `game_giftcard`, `software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Digiseller search.ashx 检索 8 类核心关键词，入库 232 件商品
- **真实样本对照（前 3 条）**：
  - `3636620` | 24/7 | AUTO | Chat GPT 6 ASTRA | PLUS | PRO | CODEX | PERSONAL ACC | `USD 10.25` | 质保=`-` | https://plati.market/itm/3636620
  - `4306654` | 🚨[AUTO-ISSUE] | ChatGPT 6.2 PLUS | PRO X5 - X20 | GO | 1 MONTH | SUBSCRIPTION | CODE | `USD 5.42` | 质保=`-` | https://plati.market/itm/4306654
  - `4313142` | [AUTO 24/7] ChatGPT 6 PLUS 1M | GO | PRO | CODEX | SUBSCRIPTION 🚀 | `USD 5.06` | 质保=`-` | https://plati.market/itm/4313142
- **源头背景说明**：主站网页有 DDoS-Guard 盾，但官方 Digiseller search.ashx JSON 接口稳定可用；注意防黑卡找回（原生支持 Digiseller 全站 ?ai=<partner_id> 一次配置 CPS 返佣）。

### `wmcentre` — WMCentre (wmcentre.net)

- **官网**：https://wmcentre.net/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:20:05+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3098 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:20:05+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **68** 条（较上轮 +0），库内活跃 **68** 条
- **价格与币种**：EUR: 1.66 ~ 22.12 (68条)
- **类目**：`ai_subscription`, `game_giftcard`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 68 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `a743310c12e8e930` | Crimson Desert Enhanced: Charting the Unknown [Deluxe + ALL DLC] STEAM [+ Bonuses] offline | `EUR 3.77` | 质保=`-` | https://wmcentre.su/en/item/crimson-desert-enhanced-charting-the-unknown-deluxe-vse-dlc-steam-bonusy-offlayn-5726914
  - `3248792d9bfc5ee3` | Win 10 | 11 Pro-Home + Office 2021 | 2024 Bundle | `EUR 7.76` | 质保=`-` | https://wmcentre.su/en/item/komplekt-win-10-11-pro-home-office-2021-2024-3706216
  - `43652fcabf19646d` | Windows 10 | 11 PRO - HOME | ONLINE | BINDING | `EUR 3.88` | 质保=`-` | https://wmcentre.su/en/item/windows-10-11-pro-domashnyaya-onlayn-privyazka-3720021
- **源头背景说明**：东欧 Digiseller 生态老牌数字商品与 AI/流媒体自动发卡集市。

### `ggsel` — GGsel (ggsel.net)

- **官网**：https://ggsel.net/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:50+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`5692 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:50+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **36** 条（较上轮 +0），库内活跃 **36** 条
- **价格与币种**：USD: 0.03 ~ 145 (36条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `game_giftcard`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 36 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `575b8dd03858241e` | 24/7 AUTO | NO LOGIN REQUIRED | ChatGPT 6 PLUS | 1 Month | Purchase/Renewal | ChatGPT 16 417 sales | `USD 29.0` | 质保=`-` | https://ggsel.net/en/catalog/product/24-7-auto-no-login-required-chatgpt-6-plus-1-month-purchase-renewal-chatgpt-103992673
  - `93f7cf69ae9f4044` | 24/7 | ChatGPT 6 (ASTRA) + 5.6 PLUS | SUBSCRIPTION VIA TOKEN | 1 MONTH GPT | `USD 29.0` | 质保=`-` | https://ggsel.net/en/catalog/product/24-7-chatgpt-6-astra-5-6-plus-subscription-via-token-1-month-gpt-4378425
  - `9150678a9fddf136` | AUTO | 1/3/6/12 MONTH SPOTIFY PREMIUM INDIVIDUAL/DUO/FAMILY | `USD 3.61` | 质保=`-` | https://ggsel.net/en/catalog/product/auto-1-3-6-12-month-spotify-premium-individual-duo-family-4088262
- **源头背景说明**：俄区/东欧大型数字商品与 AI 会员自动发卡集市（英文入口 /en/ 可正常返回 200 目录，避开根域 401）。

### `driffle` — Driffle (driffle.com)

- **官网**：https://driffle.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:45+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`26598 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:45+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **107** 条（较上轮 +1），库内活跃 **170** 条
- **价格与币种**：USD: 0.29 ~ 578.73 (106条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 99.1%, `currency` 99.1%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 Driffle __NEXT_DATA__ 抽取 107 个游戏/礼品卡报价（其中 106 个已补齐详情与配置要求）
- **真实样本对照（前 3 条）**：
  - `1364335` | Football Manager 27 (Europe) (PC / Mac) - Steam - Digital Key | `USD 33.99` | 质保=`-` | https://driffle.com/football-manager-27-europe-pc-mac-steam-digital-key-p10001615
  - `1059984` | Discord Nitro 3 Months Trial Subscription (Global) - Digital Key | `USD 0.49` | 质保=`-` | https://driffle.com/discord-nitro-3-months-trial-subscription-global-digital-key-p9890901
  - `104652` | Ghost of Tsushima Director’s Cut (Europe) (PC) - Steam - Digital Key | `USD 22.4` | 质保=`-` | https://driffle.com/ghost-of-tsushima-directors-cut-pc-steam-digital-code-p9901384
- **源头背景说明**：Next.js SSR 完整输出热销游戏 Key、订阅卡与礼品卡实时价格及返现率。

### `k4g` — K4G (k4g.com)

- **官网**：https://k4g.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:56+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1853 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:56+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **12** 条（较上轮 +0），库内活跃 **12** 条
- **价格与币种**：USD: 1.37 ~ 67.05 (12条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 12 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `TFCIWUKP` | Grand Theft Auto VI Standard Edition Europe XBOX Series X|S CD Key | `USD 67.05` | 质保=`-` | https://k4g.com/product/grand-theft-auto-vi-xbox-series-x-s-xbox-europe-instant-cd-key-standard-edition-cd-key
  - `DPNB876Y` | Warhammer 40,000: Dawn of War IV Standard Edition Steam CD Key | `USD 46.73` | 质保=`-` | https://k4g.com/product/warhammer-40-000-dawn-of-war-iv-steam-global-instant-cd-key-standard-edition-cd-key
  - `1630B2C7` | Bodycam Steam Gift | `USD 19.58` | 质保=`-` | https://k4g.com/product/bodycam-steam-global-instant-gift-gift
- **源头背景说明**：全球低价软件 Key、订阅码与游戏激活码集市，从 __NEXT_DATA__ 解析美元/欧元折后价。

### `mtcgame` — MTCGame (mtcgame.com)

- **官网**：https://www.mtcgame.com/itunes-gift-cards | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:57+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`992 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:57+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：土耳其/中东及全球折扣礼品卡直采源，抓热门礼品卡二级定价页并保留良性 SPA 回退。

### `royalcdkeys` — RoyalCDKeys (royalcdkeys.com)

- **官网**：https://royalcdkeys.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`15968 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2500** 条（较上轮 +0），库内活跃 **2500** 条
- **价格与币种**：USD: 0 ~ 12411.6 (2500条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Shopify /products.json 获取 2500 件商品
- **真实样本对照（前 3 条）**：
  - `9046565453961` | Ready Or Not EU Steam CD Key | `USD 17.5` | 质保=`-` | https://royalcdkeys.com/products/ready-or-not-eu-steam-cd-key
  - `9046564176009` | Electrician Simulator PC Steam CD Key | `USD 1.26` | 质保=`-` | https://royalcdkeys.com/products/electrician-simulator-pc-steam-cd-key
  - `9046561161353` | Hasbro's BATTLESHIP PC Steam CD Key | `USD 1.21` | 质保=`-` | https://royalcdkeys.com/products/hasbro-s-battleship-pc-steam-cd-key
- **源头背景说明**：全球超低价 Windows/Office/软件 Key 源，原生支持 Shopify /products.json 全量拉取。

### `g2g` — G2G (g2g.com)

- **官网**：https://www.g2g.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:20:11+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`json_api` | **耗时**：`24594 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:20:11+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **105** 条（较上轮 +0），库内活跃 **115** 条
- **价格与币种**：USD: 0.32 ~ 639.9 (105条)
- **类目**：`account_goods`, `ai_subscription`, `game_giftcard`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **真实样本对照（前 3 条）**：
  - `G1771344373884HB` | Claude Pro Subscription 1 Month - Shared Account (Global) | `USD 7.76` | 质保=`-` | https://www.g2g.com/offer/G1771344373884HB?service_id=f6a1aba5-473a-4044-836a-8968bbab16d7&brand_id=c02e28f8-b410-4656-b9ee-867cc711cb44
  - `G1794687019123PW` | Claude Pro Subscription 1 Month - Private Account (Global) | `USD 34.99` | 质保=`-` | https://www.g2g.com/offer/G1794687019123PW?service_id=f6a1aba5-473a-4044-836a-8968bbab16d7&brand_id=c02e28f8-b410-4656-b9ee-867cc711cb44
  - `G1785857574925EY` | Claude Max Subscription 1 Month - Private Account (Global) | `USD 134.99` | 质保=`-` | https://www.g2g.com/offer/G1785857574925EY?service_id=f6a1aba5-473a-4044-836a-8968bbab16d7&brand_id=c02e28f8-b410-4656-b9ee-867cc711cb44
- **源头背景说明**：全球最大英文账号/订阅/礼品卡托管市场（直连免密 sls.g2g.com/offer/search JSON 接口）。

### `funpay` — FunPay (funpay.com)

- **官网**：https://funpay.com/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:20:38+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`52495 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:20:38+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **216** 条（较上轮 +13），库内活跃 **373** 条
- **价格与币种**：USD: 0.0071 ~ 37.93 (216条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **真实样本对照（前 3 条）**：
  - `83994005` | [Canva] 🔥 Canva Pro | Shared Account | All PRO Features ✨👑, With a subscription, Pro | `USD 0.041` | 质保=`-` | https://funpay.com/en/lots/offer?id=83994005
  - `82264066` | [Canva] ⚡ CANVA BUSINESS | 1 MONTH | AUTO-DELIVERY 24/7 | INVITE LINK | NO LOGIN REQUIRED ⚡1MONTH, With a subscription, Teams | `USD 0.118` | 质保=`-` | https://funpay.com/en/lots/offer?id=82264066
  - `82263785` | [Canva] ⚡ CANVA BUSINESS | 1 MONTH | AUTO-DELIVERY 24/7 | INVITE LINK | NO LOGIN REQUIRED ⚡, With a subscription, Pro | `USD 0.118` | 质保=`-` | https://funpay.com/en/lots/offer?id=82263785
- **源头背景说明**：俄罗斯最大 C2C 虚拟品集市（直连抓 AI/软件/流媒体/礼品卡类目页 tc-price 实时报价）。

### `g2a` — G2A (g2a.com)

- **官网**：https://www.g2a.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:20:49+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`html_parse` | **耗时**：`63072 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:20:49+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`timeout` — TimeoutError: The read operation timed out
- **处理建议**：检查本地代理/网络连通性或核实目标站点最新可用域名。
- **源头背景说明**：个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。

### `eneba` — Eneba (eneba.com)

- **官网**：https://www.eneba.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:20:05+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`20217 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:20:05+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **10** 条（较上轮 +1），库内活跃 **11** 条
- **价格与币种**：KRW: 1199 ~ 127959 (10条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **真实样本对照（前 3 条）**：
  - `binance-binance-gift-card-usdt-10-usd-key-global` | Binance Gift Card (USDT) 10 USD Key GLOBAL | `KRW 13929.0` | 质保=`-` | https://www.eneba.com/binance-binance-gift-card-usdt-10-usd-key-global
  - `eneba-eneba-gift-card-10-eur-global` | Eneba Gift Card 10 EUR GLOBAL | `KRW 14272.0` | 质保=`-` | https://www.eneba.com/eneba-eneba-gift-card-10-eur-global
  - `eneba-eneba-gift-card-20-eur-global` | Eneba Gift Card 20 EUR GLOBAL | `KRW 28543.0` | 质保=`-` | https://www.eneba.com/eneba-eneba-gift-card-20-eur-global
- **源头背景说明**：海外主流礼品卡/游戏 Key 集市（从 /store/gift-cards 详情页读取 JSON-LD AggregateOffer）。

### `kinguin` — Kinguin (kinguin.net)

- **官网**：https://www.kinguin.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:56+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`336 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:56+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`waf_403` — HTTP 403 Access Denied / WAF block
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：个人可做 Affiliate，API 采购需企业 KYB/AML。

### `gamivo` — Gamivo (gamivo.com)

- **官网**：https://www.gamivo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:50+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`709 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:50+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `coinsbee` — Coinsbee (coinsbee.com)

- **官网**：https://www.coinsbee.com/en/shop | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:45+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`11227 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:45+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。
- **源头背景说明**：全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。

### `seagm` — SEAGM (seagm.com)

- **官网**：https://www.seagm.com/card?code=gift-card | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:20:21+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`21259 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:20:21+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **24** 条（较上轮 +0），库内活跃 **24** 条
- **价格与币种**：CNY: 5 ~ 49.43 (24条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **真实样本对照（前 3 条）**：
  - `apple-gift-card-at` | Apple 礼品卡(奥地利) | `CNY 15.49` | 质保=`-` | https://www.seagm.com/zh-cn/apple-gift-card-at
  - `apple-gift-card-au` | Apple 礼品卡 (澳洲) | `CNY 9.33` | 质保=`-` | https://www.seagm.com/zh-cn/apple-gift-card-au
  - `apple-gift-card-be` | Apple 礼品卡(比利时) | `CNY 38.18` | 质保=`-` | https://www.seagm.com/zh-cn/apple-gift-card-be
- **源头背景说明**：东南亚及全球点卡礼品卡大盘（钻取详情页 AggregateOffer JSON-LD 最低起价）。

### `turgame` — Turgame (turgame.com)

- **官网**：https://www.turgame.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:21:02+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`58569 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:21:02+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **24** 条（较上轮 +0），库内活跃 **24** 条
- **价格与币种**：USD: 0.49 ~ 49.74 (24条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **真实样本对照（前 3 条）**：
  - `apple-itunes-gift-card-100-tl-itunes-key-turkey` | Apple iTunes Gift Card 100 TL iTunes Key TURKEY | `USD 1.97` | 质保=`-` | https://www.turgame.com/apple-itunes-gift-card-100-tl-itunes-key-turkey/
  - `apple-itunes-gift-card-150-tl-itunes-key-turkey` | Apple iTunes Gift Card 150 TL iTunes Key TURKEY | `USD 2.95` | 质保=`-` | https://www.turgame.com/apple-itunes-gift-card-150-tl-itunes-key-turkey/
  - `apple-itunes-gift-card-200-tl-itunes-key-turkey` | Apple iTunes Gift Card 200 TL iTunes Key TURKEY | `USD 3.94` | 质保=`-` | https://www.turgame.com/apple-itunes-gift-card-200-tl-itunes-key-turkey/
- **源头背景说明**：土耳其区跨区礼品卡核心源，钻取商品详情页解析 WooCommerce 实时售价。

### `offgamers` — OffGamers (offgamers.com)

- **官网**：https://www.offgamers.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:57+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`6261 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:57+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：API 采购需企业 KYB/AML。
- **源头背景说明**：API 采购需企业 KYB/AML。

### `stacksocial` — StackSocial (stacksocial.com)

- **官网**：https://www.stacksocial.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:18+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`9622 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:18+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **92** 条（较上轮 +6），库内活跃 **110** 条
- **价格与币种**：USD: 9.97 ~ 1811.99 (92条)
- **类目**：`ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 StackSocial 首页及 Software/AI 栏目解析 92 款正版特惠/买断商品
- **真实样本对照（前 3 条）**：
  - `microsoft-windows-11-pro-7` | Microsoft Windows 11 Pro | `USD 9.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-windows-11-pro-7
  - `microsoft-office-2024-professional-plus` | Microsoft Office 2024 Professional Plus for Windows: Lifetime License | `USD 39.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-office-2024-professional-plus
  - `adguard-family-plan-lifetime-subscription` | AdGuard Family Plan: Lifetime Subscription | `USD 14.97` | 质保=`-` | https://www.stacksocial.com/sales/adguard-family-plan-lifetime-subscription
- **源头背景说明**：欧美正版软件/VPN/AI 工具 1~2 折终身买断官方合作平台，信息差大且带 CPS 联盟。

### `dealmirror` — DealMirror (dealmirror.com)

- **官网**：https://dealmirror.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:12+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2436 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:12+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 +0），库内活跃 **11** 条
- **价格与币种**：USD: 7 ~ 199 (11条)
- **类目**：`ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 11 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `344be758f2b9c8a4` | Giant WP Solutions WordPress and WooCommerce plugin collection | `USD 13.0` | 质保=`-` | https://dealmirror.com/product/giant-wp-solutions/
  - `b20d2f85c50397c8` | GoTinyURL: Branded Short Links, Bio Pages and QR Codes in One Dashboard | `USD 59.0` | 质保=`-` | https://dealmirror.com/product/gotinyurl/
  - `abb291dcb99472b1` | Decloak AI website security scanner dashboard | `USD 49.0` | 质保=`-` | https://dealmirror.com/product/decloak/
- **源头背景说明**：海外 SaaS 与 AI 工具终身买断特惠站，高佣 CPS（首页直采 50+ 买断特惠 SKU）。

### `codecanyon` — CodeCanyon (codecanyon.net)

- **官网**：https://codecanyon.net/popular_item/by_category?category=php-scripts | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:10+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2446 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:10+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **30** 条（较上轮 +0），库内活跃 **30** 条
- **价格与币种**：USD: 19 ~ 89 (30条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 30 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `65907700` | Visigoo | AI Visibility Tracker SaaS | `USD 19.0` | 质保=`-` | https://codecanyon.net/item/visigoo-ai-visibility-tracker-saas/65907700
  - `31445124` | Stocky POS – ERP, Inventory Management, Point of Sale & Invoicing | `USD 34.0` | 质保=`-` | https://codecanyon.net/item/stockyultimate-inventory-management-system-with-pos/31445124
  - `65955973` | Adsgoo | AI Marketing Ads Solution SaaS | `USD 19.0` | 质保=`-` | https://codecanyon.net/item/adsgoo-ai-marketing-ads-solution-saas/65955973
- **源头背景说明**：Envato 旗下 PHP/JS 成品脚本、SaaS 源码与插件市场（高毛利可二次打包/CPS）。

### `themeforest` — ThemeForest (themeforest.net)

- **官网**：https://themeforest.net/popular_item/by_category?category=wordpress | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:24+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2562 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:24+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **30** 条（较上轮 +0），库内活跃 **30** 条
- **价格与币种**：USD: 13 ~ 119 (30条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 30 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `2833226` | Avada | Website Builder For WordPress & eCommerce | `USD 69.0` | 质保=`-` | https://themeforest.net/item/avada-responsive-multipurpose-theme/2833226
  - `20264492` | WoodMart - Multipurpose WooCommerce Theme | `USD 69.0` | 质保=`-` | https://themeforest.net/item/woodmart-woocommerce-wordpress-theme/20264492
  - `5484319` | Flatsome | Multi-Purpose Responsive WooCommerce Theme | `USD 49.0` | 质保=`-` | https://themeforest.net/item/flatsome-multipurpose-responsive-woocommerce-theme/5484319
- **源头背景说明**：Envato 旗下全球最大 WordPress 主题与网站模板市场（高单价商业源码模板 CPS）。

### `resellready` — ResellReady PLR (resellready.co)

- **官网**：https://resellready.co | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:17+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`7060 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:17+00:00` | 最近失败 `-`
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
- **最近拉取**：`2026-12-04T13:19:20+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`6954 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:20+00:00` | 最近失败 `-`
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

### `idplr` — IDPLR (idplr.com)

- **官网**：https://www.idplr.com | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:15+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`4906 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:15+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 +0），库内活跃 **11** 条
- **价格与币种**：USD: 6.9 ~ 47 (11条)
- **类目**：`plr_assets`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 90.9%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 9.1%
- **采集实况**：从公开页面解析到 11 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `3cdae7e9-0663-4ed9-9e28-2b9d4d313881` | Online Safety | `USD 6.9` | 质保=`-` | https://www.idplr.com/online-safety
  - `1e6da41f-1bf1-4f4e-baf6-19b18fa13944` | The AI Edge For Small Businesses | `USD 7.9` | 质保=`-` | https://www.idplr.com/the-ai-edge-for-small-businesses
  - `5e7e0555-2575-4cd0-9105-4c92ce953b55` | Bible Stories For Kids - New Testament | `USD 10.0` | 质保=`-` | https://www.idplr.com/bible-stories-for-kids-new-testament
- **源头背景说明**：12,130+ PLR/MRR 库；公开首页直接解析带价 article.mc-card 资产及 /pricing 会员计划。

### `plr_me` — PLR.me (plr.me)

- **官网**：https://www.plr.me | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:16+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`11519 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:16+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4** 条（较上轮 +0），库内活跃 **4** 条
- **价格与币种**：USD: 470 ~ 1870 (4条)
- **类目**：`plr_assets`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 4 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `e7205c8424834353` | PLR.me (plr.me) - Pick your plan. Start selling. | `USD 470.0` | 质保=`-` | https://www.plr.me/pricing
  - `eea20807abac56f9` | PLR.me (plr.me) - Starter | `USD 470.0` | 质保=`-` | https://www.plr.me/pricing
  - `b5a264e97acd5409` | PLR.me (plr.me) - Essentials | `USD 870.0` | 质保=`-` | https://www.plr.me/pricing
- **源头背景说明**：海外教练/内容营销 PLR 资源库，按点数计费（支持良性 SPA 渲染读取定价）。

### `gumroad` — Gumroad Discover (gumroad.com)

- **官网**：https://gumroad.com/discover | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:15+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`9481 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:15+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **15** 条（较上轮 +3），库内活跃 **15** 条
- **价格与币种**：EUR: 15 ~ 99 (2条) | USD: 5 ~ 380 (13条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 15 条展示条目；
- **真实样本对照（前 3 条）**：
  - `612fb3719514d3e2` | Gumroad Discover (gumroad.com) - Patronage Program | `USD 7.0` | 质保=`-` | https://gumroad.com/discover
  - `0005ee204b405ac6` | Gumroad Discover (gumroad.com) - WoW Forever Goldmaking Membership | `USD 14.99` | 质保=`-` | https://gumroad.com/discover
  - `6bce2dd6e2c8a110` | Gumroad Discover (gumroad.com) - TMC Plugins Pack - Pro | `USD 100.0` | 质保=`-` | https://gumroad.com/discover
- **源头背景说明**：Discover 列表由前端动态加载，启用良性 SPA 只读渲染提取公开带价商品。

### `appsumo` — AppSumo (appsumo.com)

- **官网**：https://appsumo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:10+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`476 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:10+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `whop` — Whop Marketplace (whop.com)

- **官网**：https://whop.com/discover/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:24+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`10490 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:24+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_public_catalog` — 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **处理建议**：需在 https://whop.com/discover/ 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **源头背景说明**：Marketplace 列表由客户端加载，启用良性 SPA 只读渲染提取公开带价商品。

### `apsdai` — 软代 (apsdai.com)

- **官网**：https://www.apsdai.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-04T13:19:10+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`259 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:10+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。
- **源头背景说明**：需注册软代分销账号登录查看正版软件代销拿货价。

### `porkbun` — Porkbun 域名 (porkbun.com)

- **官网**：https://porkbun.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:39+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`10349 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:39+00:00` | 最近失败 `-`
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
- **最近拉取**：`2026-12-04T13:19:32+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`8597 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:32+00:00` | 最近失败 `-`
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

### `proxy_seller` — Proxy-Seller (proxy-seller.com)

- **官网**：https://proxy-seller.com/pricing/ | **定位**：`resale_api` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:41+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2976 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:41+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5** 条（较上轮 +0），库内活跃 **5** 条
- **价格与币种**：USD: 0.02 ~ 10 (5条)
- **类目**：`proxy_ip`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 5 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `ps-ipv4` | IPv4 Datacenter Proxies | `USD 0.49` | 质保=`-` | https://proxy-seller.com/ipv4/
  - `ps-isp` | ISP Proxies | `USD 0.98` | 质保=`-` | https://proxy-seller.com/isp/
  - `ps-ipv6` | IPv6 Proxies | `USD 0.02` | 质保=`-` | https://proxy-seller.com/ipv6/
- **源头背景说明**：有算价与自动下单购买代理 IP 的 API。

### `decodo` — Decodo 原Smartproxy (decodo.com)

- **官网**：https://decodo.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2718 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **8** 条（较上轮 +0），库内活跃 **8** 条
- **价格与币种**：USD: 2 ~ 4 (8条)
- **类目**：`proxy_ip`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 8 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `7dbd3f72e2e08a8e` | Decodo Residential Proxy ($ 2 / GB) | `USD 2.0` | 质保=`-` | https://decodo.com/pricing
  - `bbae52fed49f773c` | Decodo Residential Proxy ($ 2.25 / GB) | `USD 2.25` | 质保=`-` | https://decodo.com/pricing
  - `b849167f8b79818e` | Decodo Residential Proxy ($2/GB) | `USD 2.0` | 质保=`-` | https://decodo.com/pricing
- **源头背景说明**：最高 50% 代理分润。

### `webshare` — Webshare (webshare.io)

- **官网**：https://www.webshare.io/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:44+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1512 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:44+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 3.5 ~ 3.5 (1条)
- **类目**：`proxy_ip`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `427ae609630ed559` | Webshare Rotating Residential (per GB) | `USD 3.5` | 质保=`-` | https://www.webshare.io/pricing
- **源头背景说明**：首月 50% + 10% 循环周结（提现需 ID KYC）。

### `bandwagonhost` — 搬瓦工 BandwagonHost (bwh81.net)

- **官网**：https://bwh81.net/cart.php | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:27+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1962 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:27+00:00` | 最近失败 `-`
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

### `racknerd` — RackNerd (racknerd.com)

- **官网**：https://www.racknerd.com/BlackFriday/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:42+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`304 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:42+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：15% 循环佣金免审核直开（实测受 Cloudflare 拦截）。

### `dmit` — DMIT (dmit.io)

- **官网**：https://www.dmit.io/pages/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:30+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`498 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:30+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：高端 CN2 GIA VPS（实测受 Cloudflare 拦截）。

### `contabo` — Contabo (contabo.com)

- **官网**：https://contabo.com/en/vps/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:29+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`1609 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:29+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：高性价比大盘鸡（实测受 Cloudflare 拦截）。

### `iproyal` — IPRoyal (iproyal.com)

- **官网**：https://iproyal.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:36+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`463 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:36+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测易遇 Cloudflare 403。

### `saily` — Saily eSIM (saily.com)

- **官网**：https://saily.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:43+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`315 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:43+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `mobimatter` — MobiMatter eSIM (mobimatter.com)

- **官网**：https://mobimatter.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:45+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`8447 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:45+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **172** 条（较上轮 +0），库内活跃 **172** 条
- **价格与币种**：USD: 0.67 ~ 89.99 (172条)
- **类目**：`esim_travel`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **真实样本对照（前 3 条）**：
  - `esimplus-japan-premium-unlimited-15-days-esim` | MobiMatter [japan] Japan Premium Unlimited 15 Days | `USD 28.99` | 质保=`-` | https://mobimatter.com/zh/travel-esim/esimplus-japan-premium-unlimited-15-days-esim
  - `esimplus-japan-premium-unlimited-10-days-esim` | MobiMatter [japan] Japan Premium Unlimited 10 Days | `USD 19.99` | 质保=`-` | https://mobimatter.com/zh/travel-esim/esimplus-japan-premium-unlimited-10-days-esim
  - `esimplus-japan-premium-unlimited-7-days-esim` | MobiMatter [japan] Japan Premium Unlimited 7 Days | `USD 13.99` | 质保=`-` | https://mobimatter.com/zh/travel-esim/esimplus-japan-premium-unlimited-7-days-esim
- **源头背景说明**：全球超低价 eSIM 卡聚合成交市场（从各地 SSR 套餐页直接解析真实价格与流量天数）。

### `esimdb` — eSIMDB (esimdb.com)

- **官网**：https://esimdb.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:46+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`16243 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:46+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **86** 条（较上轮 +0），库内活跃 **86** 条
- **价格与币种**：EUR: 10.99 ~ 14.9 (2条) | USD: 4 ~ 59 (84条)
- **类目**：`esim_travel`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **真实样本对照（前 3 条）**：
  - `japan:6a86b8d0e3ff1de9b5e829e3` | [japan] Ubigi - Japan 9.8GB 7Days | `USD 14.0` | 质保=`-` | https://esimdb.com/japan
  - `japan:6af4b3aa966cb96e4bb16b91` | [japan] Simbye - Japan 20GB 30Days | `USD 19.99` | 质保=`-` | https://esimdb.com/japan
  - `japan:6a9eaee8790b8f4b89af24e4` | [japan] BambooSIM - Japan Unlimited eSIM | `USD 24.74` | 质保=`-` | https://esimdb.com/japan
- **源头背景说明**：全球 310+ 家 eSIM 供应商实时比价聚合雷达（解析 __NUXT_DATA__）。

### `geopriced` — GeoPriced (geopriced.com)

- **官网**：https://geopriced.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:26+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`27757 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:26+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **208** 条（较上轮 +0），库内活跃 **208** 条
- **价格与币种**：USD: 0.2 ~ 26.45 (208条)
- **类目**：`account_goods`, `ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **真实样本对照（前 3 条）**：
  - `1password:TR` | 1Password (Turkey TR 低价区) | `USD 0.99` | 质保=`-` | https://geopriced.com/cheapest/1password
  - `1password:AR` | 1Password (Argentina AR 低价区) | `USD 1.0` | 质保=`-` | https://geopriced.com/cheapest/1password
  - `1password:EG` | 1Password (Egypt EG 低价区) | `USD 1.03` | 质保=`-` | https://geopriced.com/cheapest/1password
- **源头背景说明**：全球订阅制服务（AI/流媒体/SaaS）跨国定价套利对比雷达（抓 /cheapest/<slug>）。

### `namecheap` — Namecheap (namecheap.com)

- **官网**：https://www.namecheap.com/domains/registration/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:37+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`459 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:37+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `namesilo` — NameSilo (namesilo.com)

- **官网**：https://www.namesilo.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:38+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`391 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:38+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `goingbus` — 环球巴士 (goingbus.com)

- **官网**：https://cn.goingbus.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:26+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`15802 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:26+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **52** 条（较上轮 +0），库内活跃 **52** 条
- **价格与币种**：CNY: 8.88 ~ 999.99 (52条)
- **类目**：`ai_subscription`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过环球巴士 /best/seller + 7 个分类接口获取 52 条实时合租报价
- **真实样本对照（前 3 条）**：
  - `2` | 环球巴士 - Netflix | `CNY 29.99` | 质保=`-` | https://cn.goingbus.com/
  - `39` | 环球巴士 - ChatGPT Plus充值 | `CNY 218.88` | 质保=`-` | https://cn.goingbus.com/
  - `35` | 环球巴士 - Apple ID | `CNY 15.88` | 质保=`-` | https://cn.goingbus.com/
- **源头背景说明**：海外流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。

### `gamsgo` — GamsGo (gamsgo.com)

- **官网**：https://www.gamsgo.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:27+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`1344 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:27+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：全球头部 AI 与流媒体合租平台（直连可正常返回 Nuxt SSR，代理节点易触发 Cloudflare 403）。

### `nf_video` — 银河录像局 (nf.video)

- **官网**：https://nf.video | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:27+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12083 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:27+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **29** 条（较上轮 +0），库内活跃 **29** 条
- **价格与币种**：CNY: 1 ~ 6900 (29条)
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
- **最近拉取**：`2026-12-04T13:19:05+00:00` | **状态**：`unreachable` (HTTP `520`) | **方式**：`json_api` | **耗时**：`6715 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `2026-12-04T08:40:42+00:00` | 最近失败 `2026-12-04T13:19:05+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **191** 条
- **未产出原因**：`http_520` — Unexpected HTTP 520 from https://123456787kelie.top/user/api/index/data
- **源头背景说明**：ACG-Faka 免登 JSON 接口；Grok Plus / 低价 Gmail 与普号源头站。

### `tuzifaka` — 兔子发卡 (tuzifaka.net)

- **官网**：https://tuzifaka.net | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:03+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`12413 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:03+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **80** 条（较上轮 +0），库内活跃 **80** 条
- **价格与币种**：CNY: 2 ~ 4000 (80条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 93.8%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 80 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `381` | 已购小火箭 Shadowrocket｜苹果ID下载（不可改密）·到手即用 | `CNY 46.64` | 质保=`-` | https://tuzifaka.net/buy/381
  - `952` | 苹果ID 协助解锁服务｜违规绑手机/开双重认证/设置里登录导致锁机｜¥200 一次 | `CNY 200.0` | 质保=`-` | https://tuzifaka.net/buy/952
  - `1` | 苹果ID成品号（可改密）| 自带$美金已购小火箭Shadowrocket | 含密保 | 独享｜可改密码·货源不多随时涨价 | `CNY 65.9` | 质保=`-` | https://tuzifaka.net/buy/1
- **源头背景说明**：首页直接输出 170+ AI/苹果ID/代充卡片与人民币报价及库存。

### `qifeng_ai` — 奇风 AI (shop.qifeng-ai.com)

- **官网**：https://shop.qifeng-ai.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-04T13:19:02+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`13686 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-04T13:19:02+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **15** 条（较上轮 +0），库内活跃 **15** 条
- **价格与币种**：CNY: 5 ~ 99999 (15条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 15 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `11` | AI 订阅商城分销代理资格 | `CNY 20.0` | 质保=`-` | https://shop.qifeng-ai.com/products/reseller-access
  - `34` | Gemini Ultra 20x iOS礼品卡｜仅限Free账号充值！ | `CNY 760.0` | 质保=`-` | https://shop.qifeng-ai.com/products/gemini-ultra-20x-ios
  - `32` | Claude KYC Portal 门户验证 | `CNY 200.0` | 质保=`-` | https://shop.qifeng-ai.com/products/claude-portal-verification
- **源头背景说明**：Dujiao-Next 公开接口直连；Claude KYC Persona ¥100 / Portal 门户 ¥200 / 分销代理资格。

### `partnershare` — PartnerShare (partnershare.net)

- **官网**：https://www.partnershare.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-04T13:19:15+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1082 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `8` 次 | 上次成功 `-` | 最近失败 `2026-12-04T13:19:15+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.conversion_token。
- **源头背景说明**：少有支持支付宝结算的国内+出海 SaaS 联盟（含 302.AI/AdsPower/站酷海洛）；完整列表 API 需 conversion_token。

---

## 五、未启用的其余备选/历史探测适配器索引（共 193 个）

| 分区 | `source_id` | 平台名 | 分级 | 说明 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `ai_iq6` | IQ6 AI (ai.iq6.cn) | `core_high_value` | Dujiao-Next 公开接口直连；GPT Go 埃及 ¥28.98 / Plus 菲区 ¥110 / Pro100 智利 ¥620 / Codex 接... |
| 1 | `aibijia` | Aibijia 比价 (aibijia.org) | `core_high_value` | GitHub 开源热门 AI 比价站，单页直出 200+ 条在售卡网报价（含店名/平台/直达链接）。 |
| 1 | `aisou_pro` | Aisou 智充 (aisou.pro) | `core_high_value` | ACG-Faka 免登 JSON 接口；Grok+X+Cursor 三合一 Plus 等 AI 成品与代理发卡。 |
| 1 | `aixuvo` | 云际小铺 (aixuvo.top) | `core_high_value` | Dujiao-Next 公开接口直连；Grok Plus 与 AI 成品号源头站。 |
| 1 | `burstpro` | BurstPro 智选商城 (burstpro.ai.online) | `core_high_value` | Claude Pro/Max 自助直充 CDK ¥140（域名偶发不可达，保持监控以便人工排查）。 |
| 1 | `catcard` | 猫咔 AI (catcard.uk) | `core_high_value` | Claude 过 KYC 独享普号 ¥90 / 代过 ¥100 / Gemini / GPT 源头厂，站内直接支持代理资格开通。 |
| 1 | `cccrad` | CC 卡网 (cccrad.uk) | `core_high_value` | Dujiao-Next 公开接口直连；ChatGPT Plus 菲区 24h 自动官充 ¥109 / Pro 10x / Pro 25x 智利源头厂。 |
| 1 | `ccdawang` | 大王 AI (ccdawang.win) | `core_high_value` | GPT Plus 菲区半价官充 ¥55 / Pro 5x 智利 ¥625（前端有 Cloudflare 盾，仍保留持续监控与失败日志）。 |
| 1 | `dalooai` | DalooAI (dalooai.com) | `core_high_value` | ACG-Faka 免登 JSON 接口；主售 AI 账号与代充，须物理隔离。 |
| 1 | `kaquanjishi` | 卡券集市 (kaquanjishi.com) | `commodity_excluded` | 主营肯德基/麦当劳/咖啡餐饮代下单等日常高频消费品（非高信息差稀缺虚拟品） |
| 1 | `kaquanwang` | 卡券网 (kaquanwang.cn) | `commodity_excluded` | 主营瓶盖发卡、常规视频会员与餐饮券等日常大路货，且含大量 0.01 元引流教程 |
| 1 | `ldxp` | 链动小铺货源广场 (ldxp.cn) | `core_high_value` | 前端受阿里云 WAF 保护且货源广场需商户登录，但后台支持免对接码一键对接进己方店铺。 |
| 1 | `onlyai` | OnlyAI (onlyai.pro) | `core_high_value` | ACG-Faka 免登 JSON 接口；支持 0.01 元开分站代理自动发卡，须物理隔离。 |
| 1 | `tehuio` | 特惠 AI (tehuio.com) | `core_high_value` | ACG-Faka 免登 JSON 接口；虚拟卡 / Codex 号池 / Gemini Ultra 源头站。 |
| 1 | `xxxyan` | 乄杂货小店 (xxxyan.cc) | `core_high_value` | Dujiao-Next 公开接口直连；Midjourney 与 AI 代充杂货小店。 |
| 1 | `zhanghao66` | 张号66 (www.zhanghao66.com) | `core_high_value` | ACG-Faka 免登 JSON 接口；主售 Gemini/GPT/Claude/海外订阅，主域须走 www.zhanghao66.com（裸域可能触发连... |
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
| 4 | `impact` | Impact.com (impact.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `jvzoo` | JVZoo (jvzoo.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `lizhi` | 数码荔枝 (lizhi.shop) | `core_high_value` | 国内头部正版软件商城，union.lizhi.shop 联盟支持 5%~20% CPS（严禁自买返利）。 |
| 4 | `mairuan` | 麦软网 (mairuan.com) | `core_high_value` | 国内老牌正版软件商城；需标准浏览器 UA。 |
| 4 | `paddle` | Paddle (paddle.com) | `commodity_excluded` | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 4 | `partnerstack` | PartnerStack (partnerstack.com) | `core_high_value` | 海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。 |
| 4 | `proton` | Proton (proton.me) | `core_high_value` | Proton VPN / Mail / Drive / Pass 隐私套件官方订阅，高佣 CPS。 |
| 4 | `setapp` | Setapp (setapp.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `shutterstock` | Shutterstock (shutterstock.com) | `core_high_value` | 正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。 |
| 4 | `surfshark` | Surfshark VPN (surfshark.com) | `core_high_value` | 海外高佣 VPN 与隐私安全订阅官方定价。 |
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
| 6 | `bitbrowser` | 比特浏览器 (bitbrowser.cn) | `core_high_value` | 永久分成（价格由前端动态渲染）。 |
| 6 | `brightdata` | Bright Data (brightdata.com) | `core_high_value` | 企业级数据采集代理。 |
| 6 | `bunny_net` | Bunny.net (bunny.net) | `core_high_value` | CDN 与对象存储按量付费。 |
| 6 | `cloudcone` | CloudCone (cloudcone.com) | `core_high_value` | 低价海外 KVM VPS。 |
| 6 | `digitalocean` | DigitalOcean (digitalocean.com) | `core_high_value` | 全球开发者主流 VPS 云（$200/$25 CPS 与官方定价参考）。 |
| 6 | `dolphin_anty` | Dolphin{anty} (dolphin-anty.com) | `core_high_value` | 海外指纹浏览器。 |
| 6 | `hetzner` | Hetzner Cloud (hetzner.com) | `core_high_value` | 欧洲极高性价比 VPS 与独立服务器官方价格目录。 |
| 6 | `holafly` | Holafly eSIM (esim.holafly.com) | `core_high_value` | 不限流量旅游 eSIM。 |
| 6 | `hongshouzhi` | 红手指 (gc.com.cn) | `core_high_value` | 云手机套餐。 |
| 6 | `hostinger` | Hostinger (hostinger.com) | `core_high_value` | 高转化虚拟主机与 VPS。 |
| 6 | `ldcloud` | 雷电云手机 (ldcloud.net) | `core_high_value` | 云手机套餐。 |
| 6 | `linode` | Akamai Linode (linode.com) | `core_high_value` | 老牌海外 VPS 云主机，/v4/linode/types 免登返回全量实例规格与美元月/小时报价。 |
| 6 | `lunaproxy` | LunaProxy (lunaproxy.com) | `core_high_value` | 海外住宅代理。 |
| 6 | `morelogin` | MoreLogin (morelogin.com) | `core_high_value` | 跨境指纹浏览器。 |
| 6 | `oxylabs` | Oxylabs (oxylabs.io) | `core_high_value` | 企业级住宅代理。 |
| 6 | `payoneer` | Payoneer (payoneer.com) | `commodity_excluded` | 跨境收款工具推广（非虚拟商品报价源） |
| 6 | `qiniu` | 七牛云 (qiniu.com) | `commodity_excluded` | 云存储官方按量计费大路服务，非低价稀缺货源 |
| 6 | `rainyun` | 雨云 (rainyun.com) | `core_high_value` | api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。 |
| 6 | `shopify` | Shopify (shopify.com) | `core_high_value` | 独立站建站平台高 CPA。 |
| 6 | `sunlogin` | 向日葵 (sunlogin.oray.com) | `core_high_value` | 远程控制软件。 |
| 6 | `tencent_cloud` | 腾讯云 (cloud.tencent.com) | `commodity_excluded` | 常规大厂云产品首页无结构化折扣价 |
| 6 | `todesk` | ToDesk (todesk.com) | `core_high_value` | 远程控制专业版。 |
| 6 | `tradingview` | TradingView (tradingview.com) | `core_high_value` | $10~$400 CPA。 |
| 6 | `vultr` | Vultr (vultr.com) | `core_high_value` | 官方公开 /v2/plans 无需密钥即可读取全部 VPS 套餐配置与价格。 |
| 6 | `west_cn` | 西部数码 (west.cn) | `core_high_value` | 域名注册表由前端脚本渲染（启用良性 SPA 提取公开首年价）；完整代理价需调 V2/V3 API。 |
| 6 | `wise` | Wise (wise.com) | `commodity_excluded` | 跨境汇款金融工具推广（非虚拟商品报价源） |
| 6 | `ziniao` | 紫鸟浏览器 (ziniao.com) | `core_high_value` | 跨境电商浏览器，首单 ¥30。 |
| 7 | `aliyun_market` | 阿里云云市场 (market.aliyun.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `allkeyshop` | AllKeyShop (allkeyshop.com) | `core_high_value` | 全球数字 Key 全网比价聚合雷达。 |
| 7 | `cheapshark` | CheapShark (cheapshark.com) | `core_high_value` | 免鉴权 /api/1.0/deals 实时聚合 Steam/GOG/GMG/Humble/Fanatical 等 30+ 商店游戏 Key 史低折扣。 |
| 7 | `codashop` | Codashop (codashop.com) | `core_high_value` | 官方直充渠道。 |
| 7 | `codeswholesale` | CodesWholesale (codeswholesale.com) | `core_high_value` | CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。 |
| 7 | `eldorado` | Eldorado.gg (eldorado.gg) | `core_high_value` | 海外数字游戏账号/点卡交易平台，/api/flexibleOffers 免登直接返回实时报价（美元）。 |
| 7 | `eshop_prices` | eShop-Prices (eshop-prices.com) | `core_high_value` | 全球 50+ 国家 Nintendo Switch eShop 跨区低价套利雷达。 |
| 7 | `ezpin` | EZPin (ezpin.com) | `core_high_value` | 强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。 |
| 7 | `fanatical` | Fanatical (fanatical.com) | `core_high_value` | 实测受 Cloudflare 403 拦截。 |
| 7 | `gmg` | Green Man Gaming (greenmangaming.com) | `core_high_value` | 正版 PC 游戏 Key，商业联盟提供 Catalog API。 |
| 7 | `gog` | GOG.com (gog.com) | `core_high_value` | CD Projekt 旗下 DRM-Free 正版 PC 游戏官方商城，catalog.gog.com/v1/catalog 免登返回美元报价。 |
| 7 | `humble` | Humble Bundle (humblebundle.com) | `core_high_value` | 正版游戏特惠商城，启用良性 SPA 渲染尝试抽取。 |
| 7 | `instant_gaming` | Instant Gaming (instant-gaming.com) | `core_high_value` | 全球高折扣正版游戏与充值卡平台，直采 article.item 欧元折扣价。 |
| 7 | `isthereanydeal` | IsThereAnyDeal (isthereanydeal.com) | `core_high_value` | 全球正版数字商店历史最低价与全网打折雷达（良性 SPA 提取）。 |
| 7 | `jisuapi` | 极速数据 (jisuapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `juhe` | 聚合数据 (juhe.cn) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `qiyou_dms` | 奇游 DMS 加速器 (dms.qiyou.cn) | `core_high_value` | 个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。 |
| 7 | `rapidapi` | RapidAPI Hub (rapidapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `reloadly` | Reloadly (reloadly.com) | `core_high_value` | 纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。 |
| 7 | `steam_specials` | Steam 官方特惠基准 (store.steampowered.com) | `core_high_value` | Steam 官方 /api/featuredcategories 美区美元价格基准（final_price 原生单位为美分，需 /100 折算）。 |
| 7 | `tianapi` | 天聚数行 TianAPI (tianapi.com) | `commodity_excluded` | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `z2u` | Z2U (z2u.com) | `core_high_value` | 海外 C2C/B2C 游戏账号与数字商品集市，支持个人注册采购。 |
