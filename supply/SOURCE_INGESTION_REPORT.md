# 上游数据源横向对比与监测档案 (`SOURCE_INGESTION_REPORT.md`)

> **自动更新时间（UTC）**：`2026-12-03T12:52:20+00:00`  
> **数据库**：`virtual_shop`（商品集合 `supply_offers` / 状态集合 `supply_sources` / 运行审计 `supply_runs`）  
> **复盘日志**：`logs/supply_sync.log`（可读摘要，自动滚动） · `logs/supply_runs.jsonl`（逐轮逐源结构化明细）

---

## 一、总体快照与最近拉取复盘

- **已入库活跃商品总数（`supply_offers`, `active=True`）**：**21008** 条（累计含下线 23487 条）
- **已纳入运行监控源数**：**255** 个（已配置 `ENABLED_SOURCES`：**255** 个 | 全库已注册适配器 **260** 个）
- **在库原始类目分布**：`sms_verify`: 4698 / `ai_subscription`: 3844 / `game_giftcard`: 3502 / `ai_api`: 2445 / `digital_goods`: 2251 / `account_goods`: 1287 / `domain_ssl`: 957 / `software`: 618 / `plr_assets`: 424 / `gpu_compute`: 397 / `vps_cloud`: 249 / `esim_travel`: 134 / `streaming_shared`: 117 / `api_tool`: 35 / `cps_promo`: 21 / `knowledge_course`: 15 / `proxy_ip`: 14

### 最近运行批次对比（`supply_runs`）

| Run ID | 开始时间 (UTC) | 源数 | 抓取总数 | 写入数 | 耗时 | 状态统计 | 异常告警源 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| `5f7f4e8bbe88` | `2026-12-03T12:48:28` | 255 | 17524 | 17524 | 231644ms | `auth_required:48, challenge_blocked:37, error:1, no_public_catalog:34, ok:116, partial:8, unreachable:11` | burstpro, ccdawang, geopriced, kelie_faka, ldxp, zhanghaoya, ali1688, bfsup, catfk, chengquan, faka5188, feedov, fulu, kashangyun, kuaifaka, laohugua, lcsup, ofcard, onepvf, quancangyun, qxwjs, supcn, wanmahui, yikequanyi, yiquanyi, alimama, csdn, ctfile, dataoke, fengxiaotui, geektime, haojingke, htknow, imooc, jd_union, jutuike, lingyang, paperyy, pdd_jinbao, qingchuang, rentuibang, tuiquanke, xiaobot, xiaoe, xingzi, yzcps, zsxq, adguard, adobe, appsumo, apsdai, apsgo, artlist, awin, boundlessplr, canva, cj, clickbank, creativemarket, fiverr, gaoding, impact, jvzoo, partnershare, partnerstack, plr_me, resellready, shutterstock, surfshark, systemdigitalstudio, ui8, warriorplus, whop, api2d, closeai, coze, dmxapi, gamma, gamsgo, gpushare, liblib, monica, naifei, sider, synthesia, tensorart, vercel, brightdata, contabo, dmit, esimdb, herosms, hongshouzhi, iproyal, ldcloud, lunaproxy, mobimatter, namecheap, namesilo, oxylabs, racknerd, rainyun, saily, sms_man, sunlogin, tencent_cloud, todesk, aliyun_market, bitrefill, codashop, codeswholesale, coinsbee, eneba, ezpin, fanatical, funpay, g2a, g2g, gamivo, gmg, isthereanydeal, kinguin, mtcgame, offgamers, qiyou_dms, rapidapi, reloadly, royalcdkeys, seagm, tianapi, turgame |
| `7947846f45dd` | `2026-12-03T12:43:50` | 255 | 17524 | 17524 | 225221ms | `auth_required:48, challenge_blocked:38, no_public_catalog:33, ok:117, partial:8, unreachable:11` | burstpro, ccdawang, geopriced, kelie_faka, ldxp, zhanghaoya, ali1688, bfsup, catfk, chengquan, faka5188, feedov, fulu, kashangyun, kuaifaka, laohugua, lcsup, ofcard, onepvf, quancangyun, qxwjs, supcn, wanmahui, yikequanyi, yiquanyi, alimama, csdn, ctfile, dataoke, fengxiaotui, geektime, haojingke, htknow, imooc, jd_union, jutuike, lingyang, paperyy, pdd_jinbao, qingchuang, rentuibang, tuiquanke, xiaobot, xiaoe, xingzi, yzcps, zsxq, adguard, adobe, appsumo, apsdai, apsgo, artlist, awin, boundlessplr, canva, cj, clickbank, creativemarket, fiverr, gaoding, impact, jvzoo, partnershare, partnerstack, plr_me, resellready, shutterstock, surfshark, systemdigitalstudio, ui8, warriorplus, whop, api2d, closeai, coze, dmxapi, gamma, gamsgo, gpushare, liblib, naifei, sider, synthesia, tensorart, vercel, brightdata, contabo, dmit, esimdb, herosms, hongshouzhi, iproyal, ldcloud, lunaproxy, mobimatter, namecheap, namesilo, oxylabs, qiniu, racknerd, saily, sms_man, sunlogin, tencent_cloud, todesk, aliyun_market, bitrefill, codashop, codeswholesale, coinsbee, eneba, ezpin, fanatical, funpay, g2a, g2g, gamivo, gmg, isthereanydeal, kinguin, mtcgame, offgamers, qiyou_dms, rapidapi, reloadly, royalcdkeys, seagm, tianapi, turgame |
| `4ebe234cb909` | `2026-12-03T12:16:28` | 180 | 18442 | 18442 | 260607ms | `auth_required:14, challenge_blocked:24, no_public_catalog:27, ok:101, partial:7, unreachable:7` | burstpro, ccdawang, geopriced, kelie_faka, ldxp, zhanghaoya, onepvf, adobe, appsumo, apsdai, apsgo, artlist, awin, boundlessplr, canva, cj, clickbank, creativemarket, gaoding, impact, jvzoo, partnershare, partnerstack, plr_me, shutterstock, ui8, warriorplus, whop, ai302, aihubmix, api2d, closeai, coze, dmxapi, gamma, gpushare, liblib, naifei, sider, synthesia, tensorart, vercel, brightdata, contabo, dmit, gogetssl, herosms, holafly, hongshouzhi, iproyal, juicysms, ldcloud, lunaproxy, namecheap, namesilo, oxylabs, racknerd, saily, sms_man, smspva, sunlogin, textverified, todesk, west_cn, codashop, coinsbee, eneba, fanatical, funpay, g2a, g2g, gamivo, gmg, isthereanydeal, kinguin, offgamers, qiyou_dms, seagm, turgame |
| `e0cfbf8b6fc2` | `2026-12-03T11:46:46` | 37 | 14236 | 14236 | 86405ms | `challenge_blocked:1, ok:36` | zhanghaoya |
| `edb9cb828c6c` | `2026-12-03T11:40:17` | 37 | 13971 | 13971 | 96275ms | `challenge_blocked:3, ok:34` | zhanghaoya, gamsgo, bitrefill |
| `a9dcdbb0ff3a` | `2026-12-03T11:37:00` | 37 | 13755 | 13755 | 95130ms | `challenge_blocked:3, ok:34` | zhanghaoya, resellready, systemdigitalstudio |
| `e242131efe74` | `2026-12-03T09:38:39` | 37 | 13974 | 13974 | 97876ms | `challenge_blocked:3, ok:34` | zhanghaoya, gamsgo, bitrefill |
| `67a5ac254ced` | `2026-12-03T07:36:48` | 37 | 13994 | 13994 | 111708ms | `challenge_blocked:3, ok:34` | zhanghaoya, gamsgo, bitrefill |

---

## 二、数据源横向对比总表（便于自己横向比较）

| `source_id` | 平台名 | 分区 / 定位 | 采数协议 | 代理 | 最新状态 | 本轮(较上轮) | 在库活跃 | 耗时 | 价格与币种范围 | 异常/备注 |
| :--- | :--- | :--- | :--- | :---: | :--- | ---: | ---: | ---: | :--- | :--- |
| ★ `accsmarket` | [AccsMarket (accsmarket.com)](https://accsmarket.com) | 分区1 · `resale_manual` | `html_parse` | 是 | `ok` | 269 (+0) | 269 | 2688ms | USD: 0.002 ~ 375 (269条) | USD: 0.002 ~ 375 (269条) |
| ★ `ai_iq6` | [IQ6 AI (ai.iq6.cn)](https://ai.iq6.cn) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 10 (+0) | 10 | 13167ms | CNY: 1 ~ 3300 (10条) | CNY: 1 ~ 3300 (10条) |
| ★ `aiapiprice` | [别买贵 (aiapiprice.com)](https://aiapiprice.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 5230 (+0) | 5230 | 15609ms | CNY: 0 ~ 4320 (5223条) | CNY: 0 ~ 4320 (5223条) |
| ★ `aiguangchang` | [AI 广场 (aiguangchang.cn)](https://www.aiguangchang.cn) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 124 (+0) | 127 | 46705ms | CNY: 0.08 ~ 12000 (124条) | CNY: 0.08 ~ 12000 (124条) |
| ★ `aisou_pro` | [Aisou 智充 (aisou.pro)](https://aisou.pro) | 分区1 · `resale_manual` | `json_api` | 是 | `ok` | 32 (+0) | 32 | 39862ms | CNY: 32 ~ 66666 (32条) | CNY: 32 ~ 66666 (32条) |
| ★ `aixuvo` | [云际小铺 (aixuvo.top)](https://aixuvo.top) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 170 (+0) | 170 | 14875ms | CNY: 1.88 ~ 615 (170条) | CNY: 1.88 ~ 615 (170条) |
| ★ `apppricelens` | [AppPriceLens (apppricelens.com)](https://apppricelens.com) | 分区1 · `radar_reference` | `html_parse` | 是 | `ok` | 11 (+0) | 14 | 6193ms | USD: 1.1 ~ 108.47 (11条) | USD: 1.1 ~ 108.47 (11条) |
| ★ `burstpro` | [BurstPro 智选商城 (burstpro.ai.online)](https://burstpro.ai.online) | 分区1 · `resale_manual` | `probe_only` | 否 | `unreachable` | 0 (+0) | 0 | 11079ms | - | 状态异常=unreachable (无HTTP状态): URLError: <urlopen error [Errno 11001] getaddrinfo fai... |
| ★ `catcard` | [猫咔 AI (catcard.uk)](https://catcard.uk) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 23 (+0) | 23 | 12501ms | CNY: 0.01 ~ 3150 (23条) | CNY: 0.01 ~ 3150 (23条) |
| ★ `cccrad` | [CC 卡网 (cccrad.uk)](https://cccrad.uk) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 7 (+0) | 7 | 12758ms | CNY: 29.99 ~ 3100 (7条) | CNY: 29.99 ~ 3100 (7条) |
| ★ `ccdawang` | [大王 AI (ccdawang.win)](https://ccdawang.win) | 分区1 · `resale_manual` | `probe_only` | 否 | `challenge_blocked` | 0 (+0) | 0 | 11439ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `dalooai` | [DalooAI (dalooai.com)](https://dalooai.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 36 (+0) | 36 | 42015ms | CNY: 0.02 ~ 3200 (36条) | CNY: 0.02 ~ 3200 (36条) |
| ★ `darkstore` | [DarkStore (dark.shopping)](https://dark.shopping) | 分区1 · `resale_api` | `html_parse` | 是 | `ok` | 13 (+0) | 13 | 2987ms | RUB: 1.9 ~ 499.99 (13条) | RUB: 1.9 ~ 499.99 (13条) |
| ★ `firstmail` | [FirstMail (firstmail.ltd)](https://firstmail.ltd/shop/) | 分区1 · `resale_api` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 2552ms | EUR: 0.0015 ~ 0.004 (3条) | EUR: 0.0015 ~ 0.004 (3条) |
| ★ `geopriced` | [GeoPriced (geopriced.com)](https://geopriced.com) | 分区1 · `radar_reference` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 3246ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `kaquanjishi` | [卡券集市 (kaquanjishi.com)](https://www.kaquanjishi.com) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 877 (-20) | 908 | 44169ms | CNY: 0.01 ~ 939.675 (877条) | CNY: 0.01 ~ 939.675 (877条) |
| ★ `kaquanwang` | [卡券网 (kaquanwang.cn)](https://www.kaquanwang.cn) | 分区1 · `radar_reference` | `json_api` | 否 | `ok` | 990 (+0) | 1028 | 44633ms | CNY: 0.01 ~ 621.64 (990条) | CNY: 0.01 ~ 621.64 (990条) |
| ★ `kelie_faka` | [可列卡网 (123456787kelie.top)](https://123456787kelie.top) | 分区1 · `resale_manual` | `json_api` | 否 | `unreachable` | 0 (+0) | 0 | 5196ms | - | 状态异常=unreachable (HTTP=520): Unexpected HTTP 520 from https://123456787kelie.top/u... |
| ★ `ldxp` | [链动小铺货源广场 (ldxp.cn)](https://www.ldxp.cn) | 分区1 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 475ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.ldxp.cn），但实时商品价格/库存目录仅对已登... |
| ★ `onlyai` | [OnlyAI (onlyai.pro)](https://onlyai.pro) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 34 (+0) | 34 | 36167ms | CNY: 4.84 ~ 3199 (34条) | CNY: 4.84 ~ 3199 (34条) |
| ★ `openprice` | [OpenPrice (openprice.club)](https://openprice.club) | 分区1 · `radar_reference` | `markdown_feed` | 否 | `ok` | 155 (+0) | 155 | 4868ms | CNY: 0.01 ~ 2930 (155条) | CNY: 0.01 ~ 2930 (155条) |
| ★ `qifeng_ai` | [奇风 AI (shop.qifeng-ai.com)](https://shop.qifeng-ai.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 15 (+0) | 15 | 2180ms | CNY: 5 ~ 99999 (15条) | CNY: 5 ~ 99999 (15条) |
| ★ `tehuio` | [特惠 AI (tehuio.com)](https://tehuio.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 18 (+0) | 18 | 6220ms | CNY: 4 ~ 3000 (18条) | CNY: 4 ~ 3000 (18条) |
| ★ `tuzifaka` | [兔子发卡 (tuzifaka.net)](https://tuzifaka.net) | 分区1 · `resale_manual` | `html_parse` | 否 | `ok` | 87 (+0) | 87 | 1000ms | CNY: 2 ~ 4000 (87条) | CNY: 2 ~ 4000 (87条) |
| ★ `xxxyan` | [乄杂货小店 (xxxyan.cc)](https://xxxyan.cc) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 26 (+0) | 26 | 1268ms | CNY: 2 ~ 670 (26条) | CNY: 2 ~ 670 (26条) |
| ★ `zhanghao66` | [张号66 (www.zhanghao66.com)](https://www.zhanghao66.com) | 分区1 · `resale_manual` | `json_api` | 否 | `ok` | 36 (+0) | 36 | 28782ms | CNY: 0.03 ~ 3080 (36条) | CNY: 0.03 ~ 3080 (36条) |
| ★ `zhanghaoya` | [账号鸭 (zhanghaoya.com)](https://www.zhanghaoya.com) | 分区1 · `resale_api` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 0 | 332ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `ali1688` | [1688 虚拟类目 (1688.com)](https://www.1688.com) | 分区2 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 511ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.1688.com），但实时商品价格/库存目录仅对已... |
| ★ `bfsup` | [半方数卡 (b2b.bfsup.com)](https://b2b.bfsup.com) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 457ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://b2b.bfsup.com），但实时商品价格/库存目录仅对... |
| ★ `catfk` | [云猫寄售 (catfk.com)](https://catfk.com) | 分区2 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 451ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://catfk.com），但实时商品价格/库存目录仅对已登录/... |
| ★ `chengquan` | [橙券 (chengquan.cn)](https://www.chengquan.cn) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1593ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.chengquan.cn），但实时商品价格/库存目... |
| ★ `faka5188` | [数卡5188 (faka.com.cn)](https://www.faka.com.cn) | 分区2 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1401ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.faka.com.cn），但实时商品价格/库存目录... |
| ★ `feedov` | [蜜蜂汇云 (feedov.cn)](https://www.feedov.cn) | 分区2 · `resale_api` | `probe_only` | 否 | `unreachable` | 0 (+0) | 0 | 779ms | - | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate... |
| ★ `fulu` | [福禄开放平台 (fulu.com)](https://www.fulu.com) | 分区2 · `resale_api` | `probe_only` | 否 | `unreachable` | 0 (+0) | 0 | 1098ms | - | 状态异常=unreachable (HTTP=405): Unexpected HTTP 405 from https://www.fulu.com |
| ★ `kashangyun` | [卡商云 (kashangyun.com)](https://www.kashangyun.com) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 11983ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.kashangyun.com），但实时商品价格/库... |
| ★ `kuaifaka` | [快发卡 (kuaifaka.com)](https://www.kuaifaka.com) | 分区2 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 11609ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.kuaifaka.com），但实时商品价格/库存目... |
| ★ `laohugua` | [老虎瓜 (laohugua.com)](https://www.laohugua.com) | 分区2 · `resale_api` | `probe_only` | 否 | `unreachable` | 0 (+0) | 0 | 653ms | - | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate... |
| ★ `lcsup` | [乐辰数卡 (shop.lcsup.com)](https://shop.lcsup.com) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 467ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://shop.lcsup.com），但实时商品价格/库存目录仅... |
| ★ `ofcard` | [欧飞数卡 (ofcard.com)](https://ofcard.com) | 分区2 · `resale_api` | `probe_only` | 否 | `unreachable` | 0 (+0) | 0 | 327ms | - | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate... |
| ★ `onepvf` | [轻舟寄售 (1pvf.com)](https://www.1pvf.com) | 分区2 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 12654ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.1pvf.com），但实时商品价格/库存目录仅对已... |
| ★ `qianxiquan` | [千禧券 (qianxiquan.com)](https://www.qianxiquan.com) | 分区2 · `resale_api` | `html_parse` | 否 | `partial` | 20 (+0) | 20 | 718ms | - | 已从公开页面抓取 20 条展示条目；完整实时后台报价仍需：个人可实名联系 400/微信客服开通商户并预存 ¥500 起解锁实时批发折扣与标准化 API（旧域名 cl... |
| ★ `quancangyun` | [券仓云 (quancangyun.com)](https://www.quancangyun.com) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1007ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.quancangyun.com），但实时商品价格/... |
| ★ `qxwjs` | [千寻网寄售 (qxwjs.com)](https://www.qxwjs.com) | 分区2 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1300ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.qxwjs.com），但实时商品价格/库存目录仅对... |
| ★ `supcn` | [一卡通 (sup.cn)](https://www.sup.cn) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1190ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.sup.cn），但实时商品价格/库存目录仅对已登录... |
| ★ `wanmahui` | [万码惠 / 码速达 (wanmahui.com)](https://www.wanmahui.com) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1250ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.wanmahui.com），但实时商品价格/库存目... |
| ★ `yikequanyi` | [易客权益 (shop.yikequanyi.com)](https://shop.yikequanyi.com) | 分区2 · `resale_api` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 730ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://shop.yikequanyi.com），但实时商品价格/... |
| ★ `yiquanyi` | [亿权益 (shop.yiquanyi.com)](https://shop.yiquanyi.com) | 分区2 · `resale_api` | `probe_only` | 否 | `unreachable` | 0 (+0) | 0 | 4633ms | - | 状态异常=unreachable (HTTP=502): Unexpected HTTP 502 from https://shop.yiquanyi.com |
| ★ `alimama` | [淘宝联盟 (pub.alimama.com)](https://pub.alimama.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 605ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://pub.alimama.com），但实时商品价格/库存目录... |
| ★ `csdn` | [CSDN 学院 (edu.csdn.net)](https://edu.csdn.net) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `challenge_blocked` | 0 (+0) | 0 | 448ms | - | 状态异常=challenge_blocked (HTTP=521): HTTP 521 JavaScript WAF cookie challenge |
| ★ `ctfile` | [诚通网盘 (ctfile.com)](https://www.ctfile.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 378ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.ctfile.com），但实时商品价格/库存目录仅... |
| ★ `dataoke` | [大淘客 (dataoke.com)](https://www.dataoke.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 804ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.dataoke.com），但实时商品价格/库存目录... |
| ★ `fengxiaotui` | [蜂小推 (fengxiaotui.com)](https://www.fengxiaotui.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1084ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.fengxiaotui.com），但实时商品价格/... |
| ★ `geektime` | [极客时间 (time.geekbang.org)](https://time.geekbang.org/serv/v3/product/list) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `unreachable` | 0 (+0) | 0 | 518ms | - | 状态异常=unreachable (HTTP=451): Unexpected HTTP 451 from https://time.geekbang.org/se... |
| ★ `haojingke` | [蚂蚁星球 / 好京客 (haojingke.com)](https://www.haojingke.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1461ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.haojingke.com），但实时商品价格/库存... |
| ★ `htknow` | [海豚知道 (htknow.com)](https://www.htknow.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1203ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.htknow.com），但实时商品价格/库存目录仅... |
| ★ `imooc` | [慕课网 (coding.imooc.com)](https://coding.imooc.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `challenge_blocked` | 0 (+0) | 0 | 623ms | - | 状态异常=challenge_blocked (HTTP=200): Obfuscated JS anti-bot challenge shell |
| ★ `jd_union` | [京东联盟 (union.jd.com)](https://union.jd.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1331ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://union.jd.com），但实时商品价格/库存目录仅对已... |
| ★ `jutuike` | [聚推客联盟 (jutuike.com)](https://www.jutuike.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 2173ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.jutuike.com），但实时商品价格/库存目录... |
| ★ `lingyang` | [羚羊推客 (lingyangtuike.com)](https://www.lingyangtuike.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1508ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.lingyangtuike.com），但实时商品价... |
| ★ `mbd` | [面包多 (mbd.pub)](https://mbd.pub) | 分区3 · `cps_affiliate` | `json_api` | 否 | `partial` | 15 (+0) | 15 | 12979ms | - | 通过公开接口 x.mbd.pub/api/landing_show 获取 15 个首页精选创作者数字作品（样本展示） |
| ★ `paperyy` | [PaperYY 查重 (paperyy.com)](https://www.paperyy.com) | 分区3 · `tool_backend` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 12724ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.paperyy.com），但实时商品价格/库存目录... |
| ★ `pdd_jinbao` | [多多进宝 (jinbao.pinduoduo.com)](https://jinbao.pinduoduo.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 14676ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://jinbao.pinduoduo.com），但实时商品价格... |
| ★ `qingchuang` | [轻创优选 (qingchuangyouxuan.com)](https://www.qingchuangyouxuan.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 11762ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.qingchuangyouxuan.com），但实... |
| ★ `rentuibang` | [任推邦 (rentuibang.app)](https://rentuibang.app) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 427ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://rentuibang.app），但实时商品价格/库存目录仅... |
| ★ `tuiquanke` | [推券客 (tuiquanke.com)](https://www.tuiquanke.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `challenge_blocked` | 0 (+0) | 0 | 2078ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 response from https://www.tuiquanke.com |
| ★ `xiaobot` | [小报童 (xiaobot.net)](https://xiaobot.net) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 722ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://xiaobot.net），但实时商品价格/库存目录仅对已登... |
| ★ `xiaoe` | [小鹅通 (xiaoe-tech.com)](https://www.xiaoe-tech.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1331ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.xiaoe-tech.com），但实时商品价格/库... |
| ★ `xingzi` | [星子助推 (xingziwenhua.com)](https://www.xingziwenhua.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 525ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.xingziwenhua.com），但实时商品价格... |
| ★ `yzcps` | [云瞻开放平台 (yzcps.cn)](https://yzcps.cn) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1469ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.yzcps.cn/），但实时商品价格/库存目录仅对... |
| ★ `zsxq` | [知识星球 (zsxq.com)](https://www.zsxq.com) | 分区3 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 470ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.zsxq.com），但实时商品价格/库存目录仅对已... |
| ★ `adguard` | [AdGuard (adguard.com)](https://adguard.com/en/license.html) | 分区4 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 5254ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `adobe` | [Adobe Creative Cloud (adobe.com)](https://www.adobe.com/creativecloud/plans.html) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 349ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Access Denied / WAF block |
| ★ `affiliate_watch` | [Affiliate.Watch (affiliate.watch)](https://affiliate.watch) | 分区4 · `cps_affiliate` | `browser_render` | 是 | `ok` | 38 (+0) | 38 | 7477ms | EUR: 35 ~ 150 (2条) \| USD: 0.05 ~ 2000 (36条) | EUR: 35 ~ 150 (2条) \| USD: 0.05 ~ 2000 (36条) |
| ★ `aiviy` | [艾维商城 (aiviy.com)](https://www.aiviy.com) | 分区4 · `cps_affiliate` | `html_parse` | 否 | `ok` | 5 (+0) | 5 | 18253ms | CNY: 16 ~ 148 (5条) | CNY: 16 ~ 148 (5条) |
| ★ `anderro` | [Anderro (anderro.com)](https://anderro.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 954ms | USD: 4.2 ~ 100 (3条) | USD: 4.2 ~ 100 (3条) |
| ★ `appsumo` | [AppSumo (appsumo.com)](https://appsumo.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 1388ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `apsdai` | [软代 (apsdai.com)](https://www.apsdai.com) | 分区4 · `resale_manual` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 544ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅... |
| ★ `apsgo` | [软购商城 (apsgo.com)](https://apsgo.com) | 分区4 · `cps_affiliate` | `probe_only` | 否 | `challenge_blocked` | 0 (+0) | 0 | 686ms | - | 状态异常=challenge_blocked (HTTP=200): SHA-256 Proof-of-Work anti-bot challenge |
| ★ `artlist` | [Artlist (artlist.io)](https://artlist.io/pricing) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 629ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `awin` | [Awin (awin.com)](https://www.awin.com) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 827ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.awin.com），但实时商品价格/库存目录仅对已... |
| ★ `bitwarden` | [Bitwarden (bitwarden.com)](https://bitwarden.com/pricing/) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 4 (+0) | 4 | 554ms | USD: 1.65 ~ 6 (4条) | USD: 1.65 ~ 6 (4条) |
| ★ `boundlessplr` | [BoundlessPLR (boundlessplr.com)](https://boundlessplr.com) | 分区4 · `buyout_plr` | `probe_only` | 是 | `unreachable` | 0 (+0) | 0 | 5961ms | - | 状态异常=unreachable (无HTTP状态): RemoteDisconnected: Remote end closed connection witho... |
| ★ `canva` | [Canva (canva.com)](https://www.canva.com/pricing/) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 613ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `cj` | [CJ Affiliate (cj.com)](https://www.cj.com) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 884ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.cj.com），但实时商品价格/库存目录仅对已登录... |
| ★ `clickbank` | [ClickBank (clickbank.com)](https://www.clickbank.com) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 768ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.clickbank.com），但实时商品价格/库存... |
| ★ `codecanyon` | [CodeCanyon (codecanyon.net)](https://codecanyon.net/popular_item/by_category?category=php-scripts) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 30 (+0) | 30 | 871ms | USD: 19 ~ 89 (30条) | USD: 19 ~ 89 (30条) |
| ★ `creativemarket` | [Creative Market (creativemarket.com)](https://creativemarket.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 771ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `dealmirror` | [DealMirror (dealmirror.com)](https://dealmirror.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 11 (+0) | 11 | 2324ms | USD: 7 ~ 199 (11条) | USD: 7 ~ 199 (11条) |
| ★ `digistore24` | [Digistore24 (digistore24.com)](https://www.digistore24.com/en/home) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 2 (+0) | 2 | 3468ms | USD: 5.1 ~ 1e+06 (2条) | USD: 5.1 ~ 1e+06 (2条) |
| ★ `envato` | [Envato Elements (elements.envato.com)](https://elements.envato.com/pricing) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 6 (+0) | 6 | 2057ms | USD: 16.5 ~ 168 (6条) | USD: 16.5 ~ 168 (6条) |
| ★ `epidemic` | [Epidemic Sound (epidemicsound.com)](https://www.epidemicsound.com/pricing/) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 1507ms | USD: 60000 ~ 60000 (1条) | USD: 60000 ~ 60000 (1条) |
| ★ `fiverr` | [Fiverr (fiverr.com)](https://www.fiverr.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 536ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 CAPTCHA gate |
| ★ `gaoding` | [稿定设计 (gaoding.com)](https://www.gaoding.com) | 分区4 · `cps_affiliate` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 0 | 497ms | - | 状态异常=challenge_blocked (HTTP=200): Obfuscated JS anti-bot challenge shell |
| ★ `gumroad` | [Gumroad Discover (gumroad.com)](https://gumroad.com/discover) | 分区4 · `cps_affiliate` | `browser_render` | 是 | `ok` | 13 (+0) | 13 | 6231ms | EUR: 15 ~ 99 (2条) \| USD: 5 ~ 380 (11条) | EUR: 15 ~ 99 (2条) \| USD: 5 ~ 380 (11条) |
| ★ `hellorf` | [站酷海洛 (hellorf.com)](https://www.hellorf.com/pricing) | 分区4 · `cps_affiliate` | `html_parse` | 否 | `ok` | 4 (+0) | 4 | 795ms | CNY: 350 ~ 12900 (4条) | CNY: 350 ~ 12900 (4条) |
| ★ `idplr` | [IDPLR (idplr.com)](https://www.idplr.com) | 分区4 · `buyout_plr` | `html_parse` | 是 | `ok` | 11 (+0) | 11 | 3977ms | USD: 6.9 ~ 47 (11条) | USD: 6.9 ~ 47 (11条) |
| ★ `impact` | [Impact.com (impact.com)](https://impact.com) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 1036ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://impact.com），但实时商品价格/库存目录仅对已登录... |
| ★ `jvzoo` | [JVZoo (jvzoo.com)](https://www.jvzoo.com) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 1903ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.jvzoo.com），但实时商品价格/库存目录仅对... |
| ★ `lizhi` | [数码荔枝 (lizhi.shop)](https://lizhi.shop) | 分区4 · `cps_affiliate` | `html_parse` | 否 | `ok` | 121 (+0) | 121 | 34631ms | CNY: 2 ~ 2409 (121条) | CNY: 2 ~ 2409 (121条) |
| ★ `mairuan` | [麦软网 (mairuan.com)](https://www.mairuan.com) | 分区4 · `cps_affiliate` | `html_parse` | 否 | `ok` | 115 (+0) | 115 | 56897ms | CNY: 19.9 ~ 4999 (115条) | CNY: 19.9 ~ 4999 (115条) |
| ★ `partnershare` | [PartnerShare (partnershare.net)](https://www.partnershare.net) | 分区4 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 1016ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.partnershare.net/saas/），但... |
| ★ `partnerstack` | [PartnerStack (partnerstack.com)](https://partnerstack.com) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 457ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://partnerstack.com），但实时商品价格/库存目... |
| ★ `plr_me` | [PLR.me (plr.me)](https://www.plr.me) | 分区4 · `buyout_plr` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 9857ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `proton` | [Proton (proton.me)](https://proton.me/pricing) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 5 (+0) | 5 | 2008ms | USD: 4.99 ~ 19.99 (5条) | USD: 4.99 ~ 19.99 (5条) |
| ★ `resellready` | [ResellReady PLR (resellready.co)](https://resellready.co) | 分区4 · `buyout_plr` | `json_api` | 是 | `challenge_blocked` | 0 (+0) | 213 | 813ms | - | 状态异常=challenge_blocked (HTTP=429): HTTP 429 Too Many Requests |
| ★ `setapp` | [Setapp (setapp.com)](https://setapp.com/pricing) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 1916ms | USD: 14.99 ~ 14.99 (1条) | USD: 14.99 ~ 14.99 (1条) |
| ★ `shutterstock` | [Shutterstock (shutterstock.com)](https://www.shutterstock.com/pricing) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 1041ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 response from https://www.shutterstock... |
| ★ `stacksocial` | [StackSocial (stacksocial.com)](https://www.stacksocial.com) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 85 (+0) | 87 | 5151ms | USD: 9.97 ~ 1999.99 (85条) | USD: 9.97 ~ 1999.99 (85条) |
| ★ `surfshark` | [Surfshark VPN (surfshark.com)](https://surfshark.com/pricing) | 分区4 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 10504ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `systemdigitalstudio` | [System Digital Studio (systemdigitalstudio.com)](https://systemdigitalstudio.com) | 分区4 · `buyout_plr` | `json_api` | 是 | `challenge_blocked` | 0 (+0) | 200 | 2332ms | - | 状态异常=challenge_blocked (HTTP=429): HTTP 429 Too Many Requests |
| ★ `themeforest` | [ThemeForest (themeforest.net)](https://themeforest.net/popular_item/by_category?category=wordpress) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `ok` | 30 (+0) | 30 | 698ms | USD: 13 ~ 119 (30条) | USD: 13 ~ 119 (30条) |
| ★ `ui8` | [UI8 (ui8.net)](https://ui8.net) | 分区4 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 348ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `warriorplus` | [WarriorPlus (warriorplus.com)](https://warriorplus.com) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `challenge_blocked` | 0 (+0) | 0 | 353ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `whop` | [Whop Marketplace (whop.com)](https://whop.com/discover/) | 分区4 · `cps_affiliate` | `probe_only` | 是 | `no_public_catalog` | 0 (+0) | 0 | 17257ms | - | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口... |
| ★ `ai302` | [302.AI (302.ai)](https://302.ai/pricing/) | 分区5 · `tool_backend` | `browser_render` | 是 | `partial` | 9 (+0) | 9 | 13316ms | USD: 0.0712 ~ 0.4 (9条) | USD: 0.0712 ~ 0.4 (9条) |
| ★ `aihubmix` | [AIHubMix (aihubmix.com)](https://aihubmix.com/models) | 分区5 · `tool_backend` | `html_parse` | 是 | `partial` | 19 (+0) | 19 | 540ms | USD: 0.023 ~ 8 (19条) | USD: 0.023 ~ 8 (19条) |
| ★ `aliyun_bailian` | [阿里云百炼 (bailian.console.aliyun.com)](https://www.aliyun.com/product/bailian) | 分区5 · `cps_affiliate` | `browser_render` | 否 | `ok` | 4 (+0) | 4 | 23378ms | CNY: 38 ~ 200 (4条) | CNY: 38 ~ 200 (4条) |
| ★ `api2d` | [API2D (api2d.com)](https://api2d.com) | 分区5 · `tool_backend` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 23419ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://api2d.com），但实时商品价格/库存目录仅对已登录/... |
| ★ `apify` | [Apify (apify.com)](https://apify.com/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 1358ms | USD: 0.6 ~ 5 (3条) | USD: 0.6 ~ 5 (3条) |
| ★ `baidu_cloud` | [百度智能云千帆 (cloud.baidu.com)](https://cloud.baidu.com/product/wenxinworkshop) | 分区5 · `cps_affiliate` | `html_parse` | 否 | `ok` | 15 (+0) | 15 | 14441ms | CNY: 0.7 ~ 299.9 (15条) | CNY: 0.7 ~ 299.9 (15条) |
| ★ `closeai` | [CloseAI (closeai-asia.com)](https://www.closeai-asia.com) | 分区5 · `tool_backend` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 22769ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.closeai-asia.com），但实时商品价格... |
| ★ `coze` | [扣子 Coze (coze.cn)](https://www.coze.cn) | 分区5 · `tool_backend` | `browser_render` | 否 | `no_public_catalog` | 0 (+0) | 0 | 26180ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `deepinfra` | [DeepInfra (deepinfra.com)](https://deepinfra.com/models) | 分区5 · `tool_backend` | `json_api` | 是 | `ok` | 407 (+0) | 407 | 1751ms | USD: 0.0002 ~ 120 (407条) | USD: 0.0002 ~ 120 (407条) |
| ★ `deepseek_api` | [DeepSeek 官方开放平台 (api-docs.deepseek.com)](https://api-docs.deepseek.com/quick_start/pricing) | 分区5 · `tool_backend` | `html_parse` | 否 | `ok` | 9 (+0) | 9 | 1273ms | USD: 0.003 ~ 0.75 (9条) | USD: 0.003 ~ 0.75 (9条) |
| ★ `descript` | [Descript (descript.com)](https://www.descript.com/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 2603ms | USD: 16 ~ 50 (3条) | USD: 16 ~ 50 (3条) |
| ★ `dify` | [Dify (dify.ai)](https://dify.ai/pricing) | 分区5 · `tool_backend` | `browser_render` | 是 | `ok` | 2 (+0) | 2 | 18949ms | USD: 590 ~ 1590 (2条) | USD: 590 ~ 1590 (2条) |
| ★ `dmxapi` | [DMXAPI (dmxapi.cn)](https://www.dmxapi.cn) | 分区5 · `tool_backend` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 27178ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.dmxapi.cn），但实时商品价格/库存目录仅对... |
| ★ `elevenlabs` | [ElevenLabs (elevenlabs.io)](https://elevenlabs.io/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 5 (+0) | 5 | 1457ms | USD: 1 ~ 990 (5条) | USD: 1 ~ 990 (5条) |
| ★ `fal_ai` | [fal.ai (fal.ai)](https://fal.ai/pricing) | 分区5 · `tool_backend` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 1893ms | USD: 1.89 ~ 1.89 (1条) | USD: 1.89 ~ 1.89 (1条) |
| ★ `fireworks_ai` | [Fireworks AI (fireworks.ai)](https://fireworks.ai/pricing) | 分区5 · `tool_backend` | `html_parse` | 是 | `ok` | 5 (+0) | 5 | 1691ms | USD: 0.05 ~ 10 (5条) | USD: 0.05 ~ 10 (5条) |
| ★ `framer` | [Framer (framer.com)](https://www.framer.com/pricing/) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 2 (+0) | 2 | 2572ms | USD: 10 ~ 30 (2条) | USD: 10 ~ 30 (2条) |
| ★ `gamma` | [Gamma (gamma.app)](https://gamma.app/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 1046ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `gamsgo` | [GamsGo (gamsgo.com)](https://www.gamsgo.com) | 分区5 · `cps_affiliate` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 40 | 1293ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `goingbus` | [环球巴士 (goingbus.com)](https://cn.goingbus.com) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 52 (+0) | 52 | 36432ms | CNY: 8.88 ~ 999.99 (52条) | CNY: 8.88 ~ 999.99 (52条) |
| ★ `gpushare` | [恒源云 (gpushare.com)](https://www.gpushare.com) | 分区5 · `cps_affiliate` | `browser_render` | 否 | `no_public_catalog` | 0 (+0) | 0 | 33938ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `groq` | [Groq Cloud (groq.com)](https://groq.com/pricing/) | 分区5 · `tool_backend` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 2018ms | USD: 1 ~ 1 (1条) | USD: 1 ~ 1 (1条) |
| ★ `happyapi` | [Happy API (happyapi.org)](https://happyapi.org) | 分区5 · `resale_api` | `json_api` | 否 | `ok` | 343 (+0) | 343 | 12499ms | CNY: 0.005 ~ 15 (343条) | CNY: 0.005 ~ 15 (343条) |
| ★ `heygen` | [HeyGen (heygen.com)](https://www.heygen.com/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 2 (+0) | 2 | 573ms | USD: 29 ~ 149 (2条) | USD: 29 ~ 149 (2条) |
| ★ `invideo` | [InVideo AI (invideo.io)](https://invideo.io/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 5 (+0) | 5 | 3019ms | USD: 10 ~ 10000 (5条) | USD: 10 ~ 10000 (5条) |
| ★ `liblib` | [LiblibAI 哩布 (liblib.art)](https://www.liblib.art) | 分区5 · `tool_backend` | `browser_render` | 否 | `no_public_catalog` | 0 (+0) | 0 | 12155ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `lovable` | [Lovable (lovable.dev)](https://lovable.dev/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 2 (+0) | 2 | 950ms | USD: 25 ~ 50 (2条) | USD: 25 ~ 50 (2条) |
| ★ `monica` | [Monica AI (monica.im)](https://monica.im/pricing) | 分区5 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (-1) | 1 | 17111ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `n8n` | [n8n (n8n.io)](https://n8n.io/pricing/) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 669ms | EUR: 20 ~ 667 (3条) | EUR: 20 ~ 667 (3条) |
| ★ `naifei` | [奈飞小铺 (naifei.net)](https://naifei.net) | 分区5 · `cps_affiliate` | `probe_only` | 否 | `no_public_catalog` | 0 (+0) | 0 | 12214ms | - | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://naifei.net），官网仅展示品牌介绍或跳转入... |
| ★ `nf_video` | [银河录像局 (nf.video)](https://nf.video) | 分区5 · `cps_affiliate` | `json_api` | 否 | `ok` | 29 (+0) | 29 | 16654ms | CNY: 1 ~ 6900 (29条) | CNY: 1 ~ 6900 (29条) |
| ★ `openrouter` | [OpenRouter (openrouter.ai)](https://openrouter.ai/models) | 分区5 · `tool_backend` | `json_api` | 是 | `ok` | 444 (+0) | 444 | 537ms | USD: 0.007 ~ 30 (444条) | USD: 0.007 ~ 30 (444条) |
| ★ `opus` | [OpusClip (opus.pro)](https://www.opus.pro/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 2 (+0) | 2 | 1489ms | USD: 15 ~ 29 (2条) | USD: 15 ~ 29 (2条) |
| ★ `replicate` | [Replicate (replicate.com)](https://replicate.com/pricing) | 分区5 · `tool_backend` | `html_parse` | 是 | `ok` | 18 (+0) | 18 | 1437ms | USD: 0.0001 ~ 0.0122 (18条) | USD: 0.0001 ~ 0.0122 (18条) |
| ★ `runninghub` | [RunningHub AI (runninghub.ai)](https://www.runninghub.ai) | 分区5 · `tool_backend` | `browser_render` | 否 | `ok` | 1 (+0) | 1 | 20021ms | USD: 0.016 ~ 0.016 (1条) | USD: 0.016 ~ 0.016 (1条) |
| ★ `runpod` | [RunPod GPU 云 (runpod.io)](https://www.runpod.io) | 分区5 · `radar_reference` | `json_api` | 是 | `ok` | 47 (+0) | 47 | 632ms | USD: 0.12 ~ 6.94 (47条) | USD: 0.12 ~ 6.94 (47条) |
| ★ `runwayml` | [Runway (runwayml.com)](https://runwayml.com/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 1725ms | USD: 15 ~ 95 (3条) | USD: 15 ~ 95 (3条) |
| ★ `salad` | [SaladCloud (salad.com)](https://salad.com/pricing) | 分区5 · `tool_backend` | `html_parse` | 是 | `ok` | 28 (+0) | 28 | 2011ms | USD: 0.006 ~ 0.25 (28条) | USD: 0.006 ~ 0.25 (28条) |
| ★ `shadeform` | [Shadeform (shadeform.ai)](https://www.shadeform.ai) | 分区5 · `tool_backend` | `json_api` | 是 | `ok` | 284 (+0) | 284 | 1215ms | USD: 0.12 ~ 102.93 (284条) | USD: 0.12 ~ 102.93 (284条) |
| ★ `sider` | [Sider AI (sider.ai)](https://sider.ai/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 300ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `siliconflow` | [硅基流动 (siliconflow.cn)](https://siliconflow.cn/pricing) | 分区5 · `tool_backend` | `html_parse` | 否 | `ok` | 51 (+0) | 51 | 16507ms | CNY: 0 ~ 12 (51条) | CNY: 0 ~ 12 (51条) |
| ★ `spliiit` | [Spliiit (spliiit.com)](https://www.spliiit.com/en) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 570ms | EUR: 3.62 ~ 3.62 (1条) | EUR: 3.62 ~ 3.62 (1条) |
| ★ `suno` | [Suno AI (suno.com)](https://suno.com/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 2117ms | USD: 10 ~ 120 (3条) | USD: 10 ~ 120 (3条) |
| ★ `synthesia` | [Synthesia (synthesia.io)](https://www.synthesia.io/pricing) | 分区5 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 21426ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `tensorart` | [Tensor.Art (tensor.art)](https://tensor.art) | 分区5 · `tool_backend` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 1402ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `together_ai` | [Together AI (together.ai)](https://www.together.ai/pricing) | 分区5 · `tool_backend` | `html_parse` | 是 | `ok` | 97 (+0) | 97 | 1016ms | USD: 0.0015 ~ 65 (97条) | USD: 0.0015 ~ 65 (97条) |
| ★ `vast_ai` | [Vast.ai GPU 算力市场 (vast.ai)](https://vast.ai) | 分区5 · `cps_affiliate` | `json_api` | 是 | `ok` | 38 (-1) | 38 | 3198ms | USD: 0.0801 ~ 6.9356 (38条) | USD: 0.0801 ~ 6.9356 (38条) |
| ★ `vercel` | [Vercel (vercel.com)](https://vercel.com/pricing) | 分区5 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 16958ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `volcengine` | [火山引擎方舟 (volcengine.com)](https://www.volcengine.com/product/ark) | 分区5 · `cps_affiliate` | `browser_render` | 否 | `ok` | 2 (+0) | 2 | 23390ms | CNY: 9.9 ~ 9.9 (2条) | CNY: 9.9 ~ 9.9 (2条) |
| ★ `webflow` | [Webflow (webflow.com)](https://webflow.com/pricing) | 分区5 · `cps_affiliate` | `html_parse` | 是 | `ok` | 19 (+0) | 19 | 2534ms | USD: 2 ~ 2500 (19条) | USD: 2 ~ 2500 (19条) |
| ★ `adspower` | [AdsPower (adspower.net)](https://www.adspower.net/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 否 | `ok` | 3 (+0) | 3 | 1364ms | USD: 1 ~ 10 (3条) | USD: 1 ~ 10 (3条) |
| ★ `airalo` | [Airalo eSIM (airalo.com)](https://www.airalo.com) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 120 (+0) | 132 | 4628ms | USD: 4 ~ 69 (120条) | USD: 4 ~ 69 (120条) |
| ★ `aliyun` | [阿里云 (aliyun.com)](https://www.aliyun.com/product/ecs) | 分区6 · `cps_affiliate` | `browser_render` | 否 | `ok` | 4 (+0) | 4 | 22506ms | CNY: 38 ~ 200 (4条) | CNY: 38 ~ 200 (4条) |
| ★ `bandwagonhost` | [搬瓦工 BandwagonHost (bwh81.net)](https://bwh81.net/cart.php) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 51 (+0) | 51 | 1943ms | USD: 19.99 ~ 1889.99 (51条) | USD: 19.99 ~ 1889.99 (51条) |
| ★ `bitbrowser` | [比特浏览器 (bitbrowser.cn)](https://www.bitbrowser.cn/price) | 分区6 · `cps_affiliate` | `html_parse` | 否 | `ok` | 1 (+0) | 1 | 725ms | CNY: 50 ~ 50 (1条) | CNY: 50 ~ 50 (1条) |
| ★ `brightdata` | [Bright Data (brightdata.com)](https://brightdata.com/pricing) | 分区6 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 23421ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `bunny_net` | [Bunny.net (bunny.net)](https://bunny.net/pricing/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 477ms | USD: 0.005 ~ 1 (3条) | USD: 0.005 ~ 1 (3条) |
| ★ `cloudcone` | [CloudCone (cloudcone.com)](https://cloudcone.com/vps/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 6 (+0) | 6 | 2678ms | USD: 1 ~ 6 (6条) | USD: 1 ~ 6 (6条) |
| ★ `contabo` | [Contabo (contabo.com)](https://contabo.com/en/vps/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 400ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `decodo` | [Decodo 原Smartproxy (decodo.com)](https://decodo.com/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 8 (+0) | 8 | 2965ms | USD: 2 ~ 4 (8条) | USD: 2 ~ 4 (8条) |
| ★ `digitalocean` | [DigitalOcean (digitalocean.com)](https://www.digitalocean.com/pricing/droplets) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 11 (+0) | 11 | 2487ms | USD: 0.00595 ~ 0.36 (11条) | USD: 0.00595 ~ 0.36 (11条) |
| ★ `dmit` | [DMIT (dmit.io)](https://www.dmit.io/pages/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 919ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `dolphin_anty` | [Dolphin{anty} (dolphin-anty.com)](https://dolphin-anty.com/en/pricing/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 3735ms | USD: 10 ~ 159 (3条) | USD: 10 ~ 159 (3条) |
| ★ `esimdb` | [eSIMDB (esimdb.com)](https://esimdb.com) | 分区6 · `radar_reference` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 18506ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `fivesim` | [5sim 接码 (5sim.net)](https://5sim.net) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 2500 (+0) | 2500 | 3773ms | USD: 0.0096 ~ 8.5 (2500条) | USD: 0.0096 ~ 8.5 (2500条) |
| ★ `gogetssl` | [GoGetSSL (gogetssl.com)](https://www.gogetssl.com/ssl-certificates/) | 分区6 · `resale_api` | `html_parse` | 是 | `ok` | 56 (+0) | 56 | 10756ms | USD: 1 ~ 982.24 (56条) | USD: 1 ~ 982.24 (56条) |
| ★ `grizzlysms` | [GrizzlySMS (grizzlysms.com)](https://grizzlysms.com) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 2000 (+0) | 2000 | 3394ms | USD: 0.0056 ~ 22.5 (2000条) | USD: 0.0056 ~ 22.5 (2000条) |
| ★ `herosms` | [HeroSMS (hero-sms.com)](https://hero-sms.com) | 分区6 · `resale_api` | `probe_only` | 是 | `challenge_blocked` | 0 (+0) | 5 | 1456ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `hetzner` | [Hetzner Cloud (hetzner.com)](https://www.hetzner.com/cloud) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 2 (+0) | 2 | 3445ms | EUR: 5.99 ~ 36.99 (2条) | EUR: 5.99 ~ 36.99 (2条) |
| ★ `holafly` | [Holafly eSIM (esim.holafly.com)](https://esim.holafly.com) | 分区6 · `cps_affiliate` | `browser_render` | 是 | `ok` | 2 (+0) | 2 | 22415ms | EUR: 45.9 ~ 45.9 (2条) | EUR: 45.9 ~ 45.9 (2条) |
| ★ `hongshouzhi` | [红手指 (gc.com.cn)](https://www.gc.com.cn) | 分区6 · `cps_affiliate` | `browser_render` | 否 | `no_public_catalog` | 0 (+0) | 0 | 35678ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `hostinger` | [Hostinger (hostinger.com)](https://www.hostinger.com/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 3653ms | USD: 69 ~ 69 (1条) | USD: 69 ~ 69 (1条) |
| ★ `iproyal` | [IPRoyal (iproyal.com)](https://iproyal.com/pricing/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 455ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `juicysms` | [JuicySMS (juicysms.com)](https://juicysms.com) | 分区6 · `resale_api` | `html_parse` | 是 | `partial` | 1 (+0) | 1 | 456ms | EUR: 0.5 ~ 0.5 (1条) | EUR: 0.5 ~ 0.5 (1条) |
| ★ `ldcloud` | [雷电云手机 (ldcloud.net)](https://www.ldcloud.net) | 分区6 · `cps_affiliate` | `browser_render` | 否 | `no_public_catalog` | 0 (+0) | 0 | 20540ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `linode` | [Akamai Linode (linode.com)](https://www.linode.com/pricing/) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 45 (+0) | 45 | 1191ms | USD: 5 ~ 2816 (45条) | USD: 5 ~ 2816 (45条) |
| ★ `lunaproxy` | [LunaProxy (lunaproxy.com)](https://www.lunaproxy.com/pricing/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `unreachable` | 0 (+0) | 0 | 3464ms | - | 状态异常=unreachable (无HTTP状态): URLError: <urlopen error [WinError 10054] 远程主机强迫关闭了一个现... |
| ★ `mobimatter` | [MobiMatter eSIM (mobimatter.com)](https://mobimatter.com) | 分区6 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 37691ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `morelogin` | [MoreLogin (morelogin.com)](https://www.morelogin.com/pricing/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 3 (+0) | 3 | 1010ms | USD: 0.006 ~ 7 (3条) | USD: 0.006 ~ 7 (3条) |
| ★ `namecheap` | [Namecheap (namecheap.com)](https://www.namecheap.com/domains/registration/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 386ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `namesilo` | [NameSilo (namesilo.com)](https://www.namesilo.com/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 348ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `onlinesim` | [OnlineSim (onlinesim.io)](https://onlinesim.io) | 分区6 · `resale_api` | `json_api` | 是 | `ok` | 120 (+0) | 120 | 4053ms | USD: 0.08 ~ 5.73 (120条) | USD: 0.08 ~ 5.73 (120条) |
| ★ `oxylabs` | [Oxylabs (oxylabs.io)](https://oxylabs.io/pricing) | 分区6 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 21106ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `porkbun` | [Porkbun 域名 (porkbun.com)](https://porkbun.com) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 900 (+0) | 900 | 9111ms | USD: 1.03 ~ 516.22 (900条) | USD: 1.03 ~ 516.22 (900条) |
| ★ `proxy_seller` | [Proxy-Seller (proxy-seller.com)](https://proxy-seller.com/pricing/) | 分区6 · `resale_api` | `html_parse` | 是 | `ok` | 5 (+0) | 5 | 2385ms | USD: 0.02 ~ 10 (5条) | USD: 0.02 ~ 10 (5条) |
| ★ `qiniu` | [七牛云 (qiniu.com)](https://www.qiniu.com/prices) | 分区6 · `cps_affiliate` | `browser_render` | 否 | `ok` | 23 (+23) | 23 | 24910ms | CNY: 0.01 ~ 6 (23条) | CNY: 0.01 ~ 6 (23条) |
| ★ `racknerd` | [RackNerd (racknerd.com)](https://www.racknerd.com/BlackFriday/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 328ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `rainyun` | [雨云 (rainyun.com)](https://www.rainyun.com) | 分区6 · `cps_affiliate` | `browser_render` | 否 | `no_public_catalog` | 0 (-1) | 1 | 34755ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `saily` | [Saily eSIM (saily.com)](https://saily.com) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 496ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `shopify` | [Shopify (shopify.com)](https://www.shopify.com/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 2 (+0) | 2 | 1884ms | USD: 48 ~ 220 (2条) | USD: 48 ~ 220 (2条) |
| ★ `sms_man` | [SMS-Man (sms-man.com)](https://sms-man.com) | 分区6 · `resale_api` | `probe_only` | 是 | `challenge_blocked` | 0 (+0) | 0 | 1398ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `smspva` | [SMSPVA (smspva.com)](https://smspva.com) | 分区6 · `resale_api` | `html_parse` | 是 | `partial` | 69 (+0) | 69 | 2395ms | USD: 0.01 ~ 0.65 (69条) | USD: 0.01 ~ 0.65 (69条) |
| ★ `sunlogin` | [向日葵 (sunlogin.oray.com)](https://sunlogin.oray.com/price) | 分区6 · `cps_affiliate` | `browser_render` | 否 | `no_public_catalog` | 0 (+0) | 0 | 31804ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `tencent_cloud` | [腾讯云 (cloud.tencent.com)](https://cloud.tencent.com/product/cvm) | 分区6 · `cps_affiliate` | `html_parse` | 否 | `challenge_blocked` | 0 (+0) | 0 | 550ms | - | 状态异常=challenge_blocked (HTTP=200): Obfuscated JS anti-bot challenge shell |
| ★ `textverified` | [TextVerified (textverified.com)](https://www.textverified.com) | 分区6 · `resale_api` | `html_parse` | 是 | `partial` | 3 (+0) | 3 | 981ms | USD: 0.1 ~ 3 (3条) | USD: 0.1 ~ 3 (3条) |
| ★ `todesk` | [ToDesk (todesk.com)](https://www.todesk.com/price.html) | 分区6 · `cps_affiliate` | `browser_render` | 否 | `no_public_catalog` | 0 (+0) | 0 | 34836ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `tradingview` | [TradingView (tradingview.com)](https://www.tradingview.com/pricing/) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 5 (+0) | 5 | 1193ms | USD: 14.95 ~ 239.95 (5条) | USD: 14.95 ~ 239.95 (5条) |
| ★ `vultr` | [Vultr (vultr.com)](https://www.vultr.com) | 分区6 · `cps_affiliate` | `json_api` | 是 | `ok` | 100 (+0) | 100 | 1277ms | USD: 0 ~ 45696 (100条) | USD: 0 ~ 45696 (100条) |
| ★ `webshare` | [Webshare (webshare.io)](https://www.webshare.io/pricing) | 分区6 · `cps_affiliate` | `html_parse` | 是 | `ok` | 1 (+0) | 1 | 1441ms | USD: 3.5 ~ 3.5 (1条) | USD: 3.5 ~ 3.5 (1条) |
| ★ `west_cn` | [西部数码 (west.cn)](https://www.west.cn/services/domain/) | 分区6 · `resale_api` | `html_parse` | 否 | `partial` | 1 (+0) | 1 | 12265ms | CNY: 19 ~ 19 (1条) | CNY: 19 ~ 19 (1条) |
| ★ `ziniao` | [紫鸟浏览器 (ziniao.com)](https://www.ziniao.com) | 分区6 · `cps_affiliate` | `html_parse` | 否 | `ok` | 1 (+0) | 1 | 14453ms | CNY: 76 ~ 76 (1条) | CNY: 76 ~ 76 (1条) |
| ★ `aliyun_market` | [阿里云云市场 (market.aliyun.com)](https://market.aliyun.com) | 分区7 · `tool_backend` | `html_parse` | 否 | `no_public_catalog` | 0 (+0) | 0 | 833ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `allkeyshop` | [AllKeyShop (allkeyshop.com)](https://www.allkeyshop.com/blog/) | 分区7 · `radar_reference` | `html_parse` | 是 | `ok` | 80 (+0) | 80 | 2509ms | EUR: 1.89 ~ 63.72 (80条) | EUR: 1.89 ~ 63.72 (80条) |
| ★ `bitrefill` | [Bitrefill (bitrefill.com)](https://www.bitrefill.com) | 分区7 · `resale_manual` | `json_api` | 是 | `challenge_blocked` | 0 (+0) | 203 | 472ms | - | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge |
| ★ `cheapshark` | [CheapShark (cheapshark.com)](https://www.cheapshark.com/browse) | 分区7 · `radar_reference` | `json_api` | 是 | `ok` | 58 (+0) | 58 | 765ms | USD: 0.99 ~ 20 (58条) | USD: 0.99 ~ 20 (58条) |
| ★ `codashop` | [Codashop (codashop.com)](https://www.codashop.com) | 分区7 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 29046ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `codeswholesale` | [CodesWholesale (codeswholesale.com)](https://codeswholesale.com) | 分区7 · `resale_api` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 1066ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://codeswholesale.com），但实时商品价格/库... |
| ★ `coinsbee` | [Coinsbee (coinsbee.com)](https://www.coinsbee.com/en/shop) | 分区7 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 33016ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `driffle` | [Driffle (driffle.com)](https://driffle.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 110 (-1) | 183 | 23050ms | USD: 0.29 ~ 578.73 (109条) | USD: 0.29 ~ 578.73 (109条) |
| ★ `eldorado` | [Eldorado.gg (eldorado.gg)](https://www.eldorado.gg) | 分区7 · `resale_manual` | `json_api` | 是 | `ok` | 100 (+0) | 148 | 3311ms | USD: 0.5 ~ 399.9 (100条) | USD: 0.5 ~ 399.9 (100条) |
| ★ `eneba` | [Eneba (eneba.com)](https://www.eneba.com) | 分区7 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 26829ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `eshop_prices` | [eShop-Prices (eshop-prices.com)](https://eshop-prices.com) | 分区7 · `radar_reference` | `html_parse` | 是 | `ok` | 27 (+0) | 27 | 1568ms | EUR: 12.83 ~ 85 (5条) \| JPY: 85 ~ 7980 (11条) ... | EUR: 12.83 ~ 85 (5条) \| JPY: 85 ~ 7980 (11条) \| USD: 1.65 ~ 1339 (11条) |
| ★ `ezpin` | [EZPin (ezpin.com)](https://ezpin.com) | 分区7 · `resale_api` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 1215ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://ezpin.com），但实时商品价格/库存目录仅对已登录/... |
| ★ `fanatical` | [Fanatical (fanatical.com)](https://www.fanatical.com/api/algolia/trending) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 343ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `funpay` | [FunPay (funpay.com)](https://funpay.com/en/) | 分区7 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 32450ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `g2a` | [G2A (g2a.com)](https://www.g2a.com) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `unreachable` | 0 (+0) | 0 | 63053ms | - | 状态异常=unreachable (无HTTP状态): TimeoutError: The read operation timed out |
| ★ `g2g` | [G2G (g2g.com)](https://www.g2g.com) | 分区7 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 30587ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `gamivo` | [Gamivo (gamivo.com)](https://www.gamivo.com) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 312ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page |
| ★ `ggsel` | [GGsel (ggsel.net)](https://ggsel.net/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 36 (+0) | 36 | 5726ms | USD: 0.03 ~ 107 (36条) | USD: 0.03 ~ 107 (36条) |
| ★ `gmg` | [Green Man Gaming (greenmangaming.com)](https://www.greenmangaming.com) | 分区7 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 31624ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `gog` | [GOG.com (gog.com)](https://www.gog.com/en/games) | 分区7 · `cps_affiliate` | `json_api` | 是 | `ok` | 48 (+0) | 48 | 1007ms | USD: 0.75 ~ 87.95 (48条) | USD: 0.75 ~ 87.95 (48条) |
| ★ `humble` | [Humble Bundle (humblebundle.com)](https://www.humblebundle.com/store) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `ok` | 4 (+0) | 4 | 2345ms | USD: 7.5 ~ 39.99 (4条) | USD: 7.5 ~ 39.99 (4条) |
| ★ `instant_gaming` | [Instant Gaming (instant-gaming.com)](https://www.instant-gaming.com) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `ok` | 22 (+0) | 22 | 2626ms | EUR: 0.99 ~ 78.99 (22条) | EUR: 0.99 ~ 78.99 (22条) |
| ★ `isthereanydeal` | [IsThereAnyDeal (isthereanydeal.com)](https://isthereanydeal.com/deals/) | 分区7 · `radar_reference` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 27152ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `jisuapi` | [极速数据 (jisuapi.com)](https://www.jisuapi.com/api/) | 分区7 · `tool_backend` | `html_parse` | 否 | `ok` | 16 (+0) | 16 | 11568ms | CNY: 0 ~ 750 (16条) | CNY: 0 ~ 750 (16条) |
| ★ `juhe` | [聚合数据 (juhe.cn)](https://www.juhe.cn/docs) | 分区7 · `tool_backend` | `html_parse` | 否 | `ok` | 18 (+0) | 18 | 12005ms | CNY: 0.01 ~ 1 (18条) | CNY: 0.01 ~ 1 (18条) |
| ★ `k4g` | [K4G (k4g.com)](https://k4g.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 12 (+0) | 12 | 1429ms | USD: 1.37 ~ 67.66 (12条) | USD: 1.37 ~ 67.66 (12条) |
| ★ `kinguin` | [Kinguin (kinguin.net)](https://www.kinguin.net) | 分区7 · `cps_affiliate` | `html_parse` | 是 | `challenge_blocked` | 0 (+0) | 0 | 361ms | - | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Access Denied / WAF block |
| ★ `mtcgame` | [MTCGame (mtcgame.com)](https://www.mtcgame.com/itunes-gift-cards) | 分区7 · `resale_manual` | `error` | 否 | `error` | 0 (+0) | 2 | 21739ms | - | 状态异常=error (无HTTP状态): TimeoutError: The read operation timed out |
| ★ `offgamers` | [OffGamers (offgamers.com)](https://www.offgamers.com) | 分区7 · `cps_affiliate` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 25269ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `plati_market` | [Plati.market / Digiseller (plati.io)](https://plati.market) | 分区7 · `resale_manual` | `json_api` | 是 | `ok` | 174 (+1) | 283 | 17954ms | USD: 0.04 ~ 198.79 (174条) | USD: 0.04 ~ 198.79 (174条) |
| ★ `qiyou_dms` | [奇游 DMS 加速器 (dms.qiyou.cn)](https://dms.qiyou.cn) | 分区7 · `cps_affiliate` | `probe_only` | 否 | `auth_required` | 0 (+0) | 0 | 2906ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://dms.qiyou.cn），但实时商品价格/库存目录仅对已... |
| ★ `rapidapi` | [RapidAPI Hub (rapidapi.com)](https://rapidapi.com/hub) | 分区7 · `tool_backend` | `html_parse` | 是 | `no_public_catalog` | 0 (+0) | 0 | 3542ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `reloadly` | [Reloadly (reloadly.com)](https://www.reloadly.com) | 分区7 · `resale_api` | `probe_only` | 是 | `auth_required` | 0 (+0) | 0 | 1730ms | - | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.reloadly.com），但实时商品价格/库存目... |
| ★ `royalcdkeys` | [RoyalCDKeys (royalcdkeys.com)](https://royalcdkeys.com) | 分区7 · `resale_manual` | `json_api` | 是 | `challenge_blocked` | 0 (+0) | 2500 | 1424ms | - | 状态异常=challenge_blocked (HTTP=429): HTTP 429 Too Many Requests |
| ★ `seagm` | [SEAGM (seagm.com)](https://www.seagm.com/card?code=gift-card) | 分区7 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 14666ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `steam_specials` | [Steam 官方特惠基准 (store.steampowered.com)](https://store.steampowered.com/specials/) | 分区7 · `radar_reference` | `json_api` | 是 | `ok` | 16 (+0) | 16 | 821ms | USD: 6.39 ~ 1049 (16条) | USD: 6.39 ~ 1049 (16条) |
| ★ `tianapi` | [天聚数行 TianAPI (tianapi.com)](https://www.tianapi.com) | 分区7 · `tool_backend` | `html_parse` | 否 | `no_public_catalog` | 0 (+0) | 0 | 713ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `turgame` | [Turgame (turgame.com)](https://www.turgame.com) | 分区7 · `resale_manual` | `browser_render` | 是 | `no_public_catalog` | 0 (+0) | 0 | 22364ms | - | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后... |
| ★ `wmcentre` | [WMCentre (wmcentre.net)](https://wmcentre.net/en/) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 68 (+0) | 68 | 3710ms | USD: 0.53 ~ 25.83 (68条) | USD: 0.53 ~ 25.83 (68条) |
| ★ `z2u` | [Z2U (z2u.com)](https://www.z2u.com) | 分区7 · `resale_manual` | `html_parse` | 是 | `ok` | 40 (+0) | 40 | 1089ms | USD: 0.0164 ~ 199 (40条) | USD: 0.0164 ~ 199 (40条) |

---

## 三、未成功拉取 / 异常拦截源头排查清单

| `source_id` | 平台与原站链接 | 原始网址 | 最新状态 | 失败 / 拦截原因 | 手动排查与解锁参考 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `burstpro` | [BurstPro 智选商城 (burstpro.ai.online)](https://burstpro.ai.online) | `https://burstpro.ai.online` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: <urlopen error [Errno 11001] getaddrinfo failed> | 遇 WAF/断连时按日志排查节点或人工访问原站确认。 |
| `ccdawang` | [大王 AI (ccdawang.win)](https://ccdawang.win) | `https://ccdawang.win` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 遇 WAF/断连时按日志排查节点或人工访问原站确认。 |
| `geopriced` | [GeoPriced (geopriced.com)](https://geopriced.com) | `https://geopriced.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球订阅制服务（AI/流媒体/SaaS）跨国定价套利对比雷达。 |
| `kelie_faka` | [可列卡网 (123456787kelie.top)](https://123456787kelie.top) | `https://123456787kelie.top` | `unreachable` | 状态异常=unreachable (HTTP=520): Unexpected HTTP 520 from https://123456787kelie.top/user/api/index/data | 人工打开原站核实商品页面与接口状态 |
| `ldxp` | [链动小铺货源广场 (ldxp.cn)](https://www.ldxp.cn) | `https://www.ldxp.cn` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.ldxp.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需人工登录 https://www.ldxp.cn 商户后台并复制有效会话 cookie 至 config.local.json -> supply.sources.ldxp.cookie（或在后台直接操作一键对接）。 |
| `zhanghaoya` | [账号鸭 (zhanghaoya.com)](https://www.zhanghaoya.com) | `https://www.zhanghaoya.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `ali1688` | [1688 虚拟类目 (1688.com)](https://www.1688.com) | `https://www.1688.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.1688.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 须个人买家账号登录 1688 网页/App 搜索「虚拟一件代发 / 卡密自动发货」并与实力商家旺旺询价；开放平台交易 API 须开发者权限审核。 |
| `bfsup` | [半方数卡 (b2b.bfsup.com)](https://b2b.bfsup.com) | `https://b2b.bfsup.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://b2b.bfsup.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 在 https://b2b.bfsup.com 免费注册并完成个人实名（永久免保证金），登录后台查看供应商比价与开放 API 密钥。 |
| `catfk` | [云猫寄售 (catfk.com)](https://catfk.com) | `https://catfk.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://catfk.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注意：www.catfk.com DNS 解析失败，须访问根域名 https://catfk.com；主定位为 1.8% 费率发卡收银 SaaS，分销/商户库存须注册登录后查看。 |
| `chengquan` | [橙券 (chengquan.cn)](https://www.chengquan.cn) | `https://www.chengquan.cn` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.chengquan.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需个体工商户或企业营业执照注册审核通过后，开通 B2B OpenAPI 获取实时批发价与自动下单回调。 |
| `faka5188` | [数卡5188 (faka.com.cn)](https://www.faka.com.cn) | `https://www.faka.com.cn` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.faka.com.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需登录 https://www.faka.com.cn 商户端查看分销/供货库。 |
| `feedov` | [蜜蜂汇云 (feedov.cn)](https://www.feedov.cn) | `https://www.feedov.cn` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: certificate has exp... | 注意：实测 www.feedov.cn TLS 证书已过期导致严格 HTTPS 校验失败；须待站方续期证书后，个人 0 代理费实名入驻并从 Apifox 文档获取 API 密钥。 |
| `fulu` | [福禄开放平台 (fulu.com)](https://www.fulu.com) | `https://www.fulu.com` | `unreachable` | 状态异常=unreachable (HTTP=405): Unexpected HTTP 405 from https://www.fulu.com | 福禄官网对非浏览器 GET 返回 405/WAF，且正式接入须企业资质签约审核获取 OpenAPI AppKey。 |
| `kashangyun` | [卡商云 (kashangyun.com)](https://www.kashangyun.com) | `https://www.kashangyun.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.kashangyun.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需企业/个体户资质注册商户并完成 API 对接审核。 |
| `kuaifaka` | [快发卡 (kuaifaka.com)](https://www.kuaifaka.com) | `https://www.kuaifaka.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.kuaifaka.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 登录 https://www.kuaifaka.com 商户后台查看供货/寄售商品及商户 API。 |
| `laohugua` | [老虎瓜 (laohugua.com)](https://www.laohugua.com) | `https://www.laohugua.com` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, ... | 需个体户/企业营业执照注册审核通过后开通开放平台 API。 |
| `lcsup` | [乐辰数卡 (shop.lcsup.com)](https://shop.lcsup.com) | `https://shop.lcsup.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://shop.lcsup.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 在 https://shop.lcsup.com 注册并完成个人实名后登录商城看 6000+ 权益报价，在开发者后台领取免费 API 密钥。 |
| `ofcard` | [欧飞数卡 (ofcard.com)](https://ofcard.com) | `https://ofcard.com` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, ... | 注意：实测 ofcard.com 与 www.ofcard.com 均存在 TLS 证书域名不匹配；同时欧飞面向企业/个体户商户审核开放 API。 |
| `onepvf` | [轻舟寄售 (1pvf.com)](https://www.1pvf.com) | `https://www.1pvf.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.1pvf.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册商户登录 https://www.1pvf.com 后台即可查看内嵌「代理/分销商品库」及商户 API 文档。 |
| `quancangyun` | [券仓云 (quancangyun.com)](https://www.quancangyun.com) | `https://www.quancangyun.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.quancangyun.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需个体户/企业营业执照注册商户审核通过后获取 B2B OpenAPI 密钥与实时报价。 |
| `qxwjs` | [千寻网寄售 (qxwjs.com)](https://www.qxwjs.com) | `https://www.qxwjs.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.qxwjs.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需登录 https://www.qxwjs.com 商户后台查看代理商品库与接口文档。 |
| `supcn` | [一卡通 (sup.cn)](https://www.sup.cn) | `https://www.sup.cn` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.sup.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需商户注册及个体户/企业资质审核后方能拉取实时商品池与下单。 |
| `wanmahui` | [万码惠 / 码速达 (wanmahui.com)](https://www.wanmahui.com) | `https://www.wanmahui.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.wanmahui.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 免费注册个人/商户账号进入「数卡供货中心」，并在开放平台 https://supplier-api.wanmahui.com/ 申请 app_key 与 app_secret。 |
| `yikequanyi` | [易客权益 (shop.yikequanyi.com)](https://shop.yikequanyi.com) | `https://shop.yikequanyi.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://shop.yikequanyi.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 在 https://shop.yikequanyi.com/login 注册并认证账号、预充余额后，进入开发者中心领取商品同步 API 密钥。 |
| `yiquanyi` | [亿权益 (shop.yiquanyi.com)](https://shop.yiquanyi.com) | `https://shop.yiquanyi.com` | `unreachable` | 状态异常=unreachable (HTTP=502): Unexpected HTTP 502 from https://shop.yiquanyi.com | 注册时邀请码点击「跳过」即可免费登录后台看 3200+ 商品，在 ucenter/account?type=Tab3 获取测试 API 密钥（高权限通常需执照）。 |
| `alimama` | [淘宝联盟 (pub.alimama.com)](https://pub.alimama.com) | `https://pub.alimama.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://pub.alimama.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 个人身份证+淘宝号注册阿里妈妈并创建推广位/应用，审核通过后调用官方淘宝客 OpenAPI。 |
| `csdn` | [CSDN 学院 (edu.csdn.net)](https://edu.csdn.net) | `https://edu.csdn.net` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=521): HTTP 521 JavaScript WAF cookie challenge | 实测返回 HTTP 521 混淆 JS 反爬挑战（setTimeout/cookie 校验）；按安全规则不绕过，需官方合作或正常浏览器人工查看。 |
| `ctfile` | [诚通网盘 (ctfile.com)](https://www.ctfile.com) | `https://www.ctfile.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.ctfile.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 官网首页仅为极简 SPA 登录壳，须注册个人账号进入后台查看 VIP 分成与下载收益规则。 |
| `dataoke` | [大淘客 (dataoke.com)](https://www.dataoke.com) | `https://www.dataoke.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.dataoke.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册大淘客账号并完成淘宝联盟媒体备案后申请 /kfpt/openapi.html AppKey/AppSecret（其 /qlist/ 接口实测返回 502/需登录态）。 |
| `fengxiaotui` | [蜂小推 (fengxiaotui.com)](https://www.fengxiaotui.com) | `https://www.fengxiaotui.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.fengxiaotui.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 须注册登录（常用码 60823458）后查看任务列表；部分网络环境域名解析或连接不稳定。 |
| `geektime` | [极客时间 (time.geekbang.org)](https://time.geekbang.org/serv/v3/product/list) | `https://time.geekbang.org/serv/v3/product/list` | `unreachable` | 状态异常=unreachable (HTTP=451): Unexpected HTTP 451 from https://time.geekbang.org/serv/v3/product/list | 实测直连 API 接口返回 HTTP 451（合规/风控校验），需使用浏览器/App 登录后查看课程与分销返现。 |
| `haojingke` | [蚂蚁星球 / 好京客 (haojingke.com)](https://www.haojingke.com) | `https://www.haojingke.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.haojingke.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 手机号注册 https://www.haojingke.com 并在开放平台领取 apikey，写入 config.local.json -> supply.sources.haojingke.api_key。 |
| `htknow` | [海豚知道 (htknow.com)](https://www.htknow.com) | `https://www.htknow.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.htknow.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 官网主要展示 SaaS 版本介绍；真实课程选品中心与分账 API 须注册成为达人/机构合作方后登录查看。 |
| `imooc` | [慕课网 (coding.imooc.com)](https://coding.imooc.com) | `https://coding.imooc.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=200): Obfuscated JS anti-bot challenge shell | 实测返回混淆 JS 反爬挑战壳（_0x... 混淆）；按安全规则不绕过，需官方合作或正常浏览器访问。 |
| `jd_union` | [京东联盟 (union.jd.com)](https://union.jd.com) | `https://union.jd.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://union.jd.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 个人京东号实名注册京东联盟并创建应用密钥调用 jd.union.open.*。 |
| `jutuike` | [聚推客联盟 (jutuike.com)](https://www.jutuike.com) | `https://www.jutuike.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.jutuike.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 微信扫码免费注册 https://www.jutuike.com 获取 apikey，写入 config.local.json -> supply.sources.jutuike.api_key。 |
| `lingyang` | [羚羊推客 (lingyangtuike.com)](https://www.lingyangtuike.com) | `https://www.lingyangtuike.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.lingyangtuike.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 使用公开码 000002 / 632045 注册登录后在后台查看拉新与短剧分销报价。 |
| `paperyy` | [PaperYY 查重 (paperyy.com)](https://www.paperyy.com) | `https://www.paperyy.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.paperyy.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 官网可解析免费/基础查重入口，完整 OEM 分站独立定价及查重 API 须联系开通独立代理账户。 |
| `pdd_jinbao` | [多多进宝 (jinbao.pinduoduo.com)](https://jinbao.pinduoduo.com) | `https://jinbao.pinduoduo.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://jinbao.pinduoduo.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册多多进宝与拼多多开放平台应用获取 client_id/client_secret。 |
| `qingchuang` | [轻创优选 (qingchuangyouxuan.com)](https://www.qingchuangyouxuan.com) | `https://www.qingchuangyouxuan.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.qingchuangyouxuan.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 使用公开首码 88888 / 888111 注册登录后进入任务大厅查看网盘/拉新单价。 |
| `rentuibang` | [任推邦 (rentuibang.app)](https://rentuibang.app) | `https://rentuibang.app` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://rentuibang.app），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 需下载 App 使用官方邀请码 100001 或 188188 注册并完成身份证+人脸实名，方可查看任务大厅各网盘/短剧佣金单价。 |
| `tuiquanke` | [推券客 (tuiquanke.com)](https://www.tuiquanke.com) | `https://www.tuiquanke.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 response from https://www.tuiquanke.com | 注册推券客并绑定淘宝联盟 PID 获取开放 API 密钥。 |
| `xiaobot` | [小报童 (xiaobot.net)](https://xiaobot.net) | `https://xiaobot.net` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://xiaobot.net），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 实测访问 /explore 会跳转至 /subscribed（登录态拦截），无公开无认证目录 API；须登录后浏览分销专栏（最高 60% CPS）。 |
| `xiaoe` | [小鹅通 (xiaoe-tech.com)](https://www.xiaoe-tech.com) | `https://www.xiaoe-tech.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.xiaoe-tech.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 非公开大市场，须逐家联系使用小鹅通的开课商家申请成为推广员或由商家授权 client_id。 |
| `xingzi` | [星子助推 (xingziwenhua.com)](https://www.xingziwenhua.com) | `https://www.xingziwenhua.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.xingziwenhua.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 须通过微信小程序填邀请码 8x25k 注册登录后查看任务佣金。 |
| `yzcps` | [云瞻开放平台 (yzcps.cn)](https://yzcps.cn) | `https://yzcps.cn` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.yzcps.cn/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 通过官方免求人入口 https://pub.yunzhanxinxi.com/login?inviteId=29 注册获取 apikey。 |
| `zsxq` | [知识星球 (zsxq.com)](https://www.zsxq.com) | `https://www.zsxq.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.zsxq.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 官方「分享有赏」分销列表仅在登录 App/网页后对满 30 天且 ≥50 人的星球开放。 |
| `adguard` | [AdGuard (adguard.com)](https://adguard.com/en/license.html) | `https://adguard.com/en/license.html` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | AdGuard 广告拦截与 VPN 年度/终身买断授权。 |
| `adobe` | [Adobe Creative Cloud (adobe.com)](https://www.adobe.com/creativecloud/plans.html) | `https://www.adobe.com/creativecloud/plans.html` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Access Denied / WAF block | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `appsumo` | [AppSumo (appsumo.com)](https://appsumo.com) | `https://appsumo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `apsdai` | [软代 (apsdai.com)](https://www.apsdai.com) | `https://www.apsdai.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。 |
| `apsgo` | [软购商城 (apsgo.com)](https://apsgo.com) | `https://apsgo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=200): SHA-256 Proof-of-Work anti-bot challenge | apsgo.com 启用了前端 SHA-256 PoW 反爬验证；遵循规则不破解/绕过验证，需在正常浏览器人工浏览或联系申请 ?id= 联盟合作。 |
| `artlist` | [Artlist (artlist.io)](https://artlist.io/pricing) | `https://artlist.io/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `awin` | [Awin (awin.com)](https://www.awin.com) | `https://www.awin.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.awin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册 Awin Publisher（新号通常需 $1/$5 验证金可退），通过广告主审核后使用 Publisher API。 |
| `boundlessplr` | [BoundlessPLR (boundlessplr.com)](https://boundlessplr.com) | `https://boundlessplr.com` | `unreachable` | 状态异常=unreachable (无HTTP状态): RemoteDisconnected: Remote end closed connection without response | 更换海外节点或在正常浏览器访问 boundlessplr.com 核实站点实时可用性。 |
| `canva` | [Canva (canva.com)](https://www.canva.com/pricing/) | `https://www.canva.com/pricing/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `cj` | [CJ Affiliate (cj.com)](https://www.cj.com) | `https://www.cj.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.cj.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册 CJ Publisher 并通过广告主审核后，调用 CJ Product Search / Link Search GraphQL API。 |
| `clickbank` | [ClickBank (clickbank.com)](https://www.clickbank.com) | `https://www.clickbank.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.clickbank.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册 ClickBank 账号并进入 Affiliate Marketplace 查看高佣数字产品与 HopLink。 |
| `creativemarket` | [Creative Market (creativemarket.com)](https://creativemarket.com) | `https://creativemarket.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `fiverr` | [Fiverr (fiverr.com)](https://www.fiverr.com) | `https://www.fiverr.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 CAPTCHA gate | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `gaoding` | [稿定设计 (gaoding.com)](https://www.gaoding.com) | `https://www.gaoding.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=200): Obfuscated JS anti-bot challenge shell | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `impact` | [Impact.com (impact.com)](https://impact.com) | `https://impact.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://impact.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册 Impact 媒体账号（需填网站/社媒流量载体），审核通过后可在后台开通 Catalog/Products API。 |
| `jvzoo` | [JVZoo (jvzoo.com)](https://www.jvzoo.com) | `https://www.jvzoo.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.jvzoo.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册 JVZoo Affiliate 账号并逐款向卖家申请推广审批。 |
| `partnershare` | [PartnerShare (partnershare.net)](https://www.partnershare.net) | `https://www.partnershare.net` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.co... |
| `partnerstack` | [PartnerStack (partnerstack.com)](https://partnerstack.com) | `https://partnerstack.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://partnerstack.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 注册 PartnerStack 推广者账号并完成资料审核后，在 Marketplace 查看各 SaaS 佣金并申请合作。 |
| `plr_me` | [PLR.me (plr.me)](https://www.plr.me) | `https://www.plr.me` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 海外教练/内容营销 PLR 资源库，按点数计费（支持良性 SPA 渲染读取定价）。 |
| `resellready` | [ResellReady PLR (resellready.co)](https://resellready.co) | `https://resellready.co` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=429): HTTP 429 Too Many Requests | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `shutterstock` | [Shutterstock (shutterstock.com)](https://www.shutterstock.com/pricing) | `https://www.shutterstock.com/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 response from https://www.shutterstock.com/pricing | 需要有效登录 Cookie 或 API 凭证（可在 config.local.json 的 supply.sources.<id> 中配置）。 |
| `surfshark` | [Surfshark VPN (surfshark.com)](https://surfshark.com/pricing) | `https://surfshark.com/pricing` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 海外高佣 VPN 与隐私安全订阅官方定价。 |
| `systemdigitalstudio` | [System Digital Studio (systemdigitalstudio.com)](https://systemdigitalstudio.com) | `https://systemdigitalstudio.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=429): HTTP 429 Too Many Requests | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `ui8` | [UI8 (ui8.net)](https://ui8.net) | `https://ui8.net` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `warriorplus` | [WarriorPlus (warriorplus.com)](https://warriorplus.com) | `https://warriorplus.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 注册 WarriorPlus 账号并在 Offers 后台查看佣金与申请推广权限。 |
| `whop` | [Whop Marketplace (whop.com)](https://whop.com/discover/) | `https://whop.com/discover/` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 | 需在 https://whop.com/discover/ 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。 |
| `api2d` | [API2D (api2d.com)](https://api2d.com) | `https://api2d.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://api2d.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 前端为 SPA 壳；支持良性 SPA 读取公开价格，或配 ForwardKey 调用 /v1/models。 |
| `closeai` | [CloseAI (closeai-asia.com)](https://www.closeai-asia.com) | `https://www.closeai-asia.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.closeai-asia.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 企业级 AI 中转；支持官网 SPA 读取公开报价，或配 api_key 调 /v1/models。 |
| `coze` | [扣子 Coze (coze.cn)](https://www.coze.cn) | `https://www.coze.cn` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 支持封装智能体/插件收费；启用良性 SPA 读取官方公开计费方案。 |
| `dmxapi` | [DMXAPI (dmxapi.cn)](https://www.dmxapi.cn) | `https://www.dmxapi.cn` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.dmxapi.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 实测 /api/pricing 返回 403；需配置 api_key 调用 /v1/models 或通过官网 SPA 读取公开价。 |
| `gamma` | [Gamma (gamma.app)](https://gamma.app/pricing) | `https://gamma.app/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `gamsgo` | [GamsGo (gamsgo.com)](https://www.gamsgo.com) | `https://www.gamsgo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `gpushare` | [恒源云 (gpushare.com)](https://www.gpushare.com) | `https://www.gpushare.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。 |
| `liblib` | [LiblibAI 哩布 (liblib.art)](https://www.liblib.art) | `https://www.liblib.art` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。 |
| `monica` | [Monica AI (monica.im)](https://monica.im/pricing) | `https://monica.im/pricing` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 海外高佣 AI SaaS 官网定价（境外访问 AI 助手）。 |
| `naifei` | [奈飞小铺 (naifei.net)](https://naifei.net) | `https://naifei.net` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 站点可达（HTTP 200，https://naifei.net），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 | 在 naifei.net 获取其实际发卡下单落地页 URL 或注册联盟推广后台。 |
| `sider` | [Sider AI (sider.ai)](https://sider.ai/pricing) | `https://sider.ai/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `synthesia` | [Synthesia (synthesia.io)](https://www.synthesia.io/pricing) | `https://www.synthesia.io/pricing` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 海外高佣 AI SaaS 官网定价（海外数字人视频）。 |
| `tensorart` | [Tensor.Art (tensor.art)](https://tensor.art) | `https://tensor.art` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `vercel` | [Vercel (vercel.com)](https://vercel.com/pricing) | `https://vercel.com/pricing` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 海外高佣 AI SaaS 官网定价（前端部署云）。 |
| `brightdata` | [Bright Data (brightdata.com)](https://brightdata.com/pricing) | `https://brightdata.com/pricing` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 企业级数据采集代理。 |
| `contabo` | [Contabo (contabo.com)](https://contabo.com/en/vps/) | `https://contabo.com/en/vps/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `dmit` | [DMIT (dmit.io)](https://www.dmit.io/pages/pricing) | `https://www.dmit.io/pages/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `esimdb` | [eSIMDB (esimdb.com)](https://esimdb.com) | `https://esimdb.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球上千家 eSIM 套餐实时比价聚合雷达。 |
| `herosms` | [HeroSMS (hero-sms.com)](https://hero-sms.com) | `https://hero-sms.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 注册 HeroSMS 账户领取 API Key 并调用标准 action=getPrices/getNumber 接口（已先抓首页公开起价）。 |
| `hongshouzhi` | [红手指 (gc.com.cn)](https://www.gc.com.cn) | `https://www.gc.com.cn` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 云手机套餐。 |
| `iproyal` | [IPRoyal (iproyal.com)](https://iproyal.com/pricing/) | `https://iproyal.com/pricing/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `ldcloud` | [雷电云手机 (ldcloud.net)](https://www.ldcloud.net) | `https://www.ldcloud.net` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 云手机套餐。 |
| `lunaproxy` | [LunaProxy (lunaproxy.com)](https://www.lunaproxy.com/pricing/) | `https://www.lunaproxy.com/pricing/` | `unreachable` | 状态异常=unreachable (无HTTP状态): URLError: <urlopen error [WinError 10054] 远程主机强迫关闭了一个现有的连接。> | 检查本地代理/网络连通性或核实目标站点最新可用域名。 |
| `mobimatter` | [MobiMatter eSIM (mobimatter.com)](https://mobimatter.com) | `https://mobimatter.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球超低价 eSIM 卡聚合成交市场（含香港/美日欧大流量卡）。 |
| `namecheap` | [Namecheap (namecheap.com)](https://www.namecheap.com/domains/registration/) | `https://www.namecheap.com/domains/registration/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `namesilo` | [NameSilo (namesilo.com)](https://www.namesilo.com/pricing) | `https://www.namesilo.com/pricing` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `oxylabs` | [Oxylabs (oxylabs.io)](https://oxylabs.io/pricing) | `https://oxylabs.io/pricing` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 企业级住宅代理。 |
| `racknerd` | [RackNerd (racknerd.com)](https://www.racknerd.com/BlackFriday/) | `https://www.racknerd.com/BlackFriday/` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `rainyun` | [雨云 (rainyun.com)](https://www.rainyun.com) | `https://www.rainyun.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。 |
| `saily` | [Saily eSIM (saily.com)](https://saily.com) | `https://saily.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `sms_man` | [SMS-Man (sms-man.com)](https://sms-man.com) | `https://sms-man.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 在 SMS-Man 注册获取 token 后调用 /control/get-prices。 |
| `sunlogin` | [向日葵 (sunlogin.oray.com)](https://sunlogin.oray.com/price) | `https://sunlogin.oray.com/price` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 远程控制软件。 |
| `tencent_cloud` | [腾讯云 (cloud.tencent.com)](https://cloud.tencent.com/product/cvm) | `https://cloud.tencent.com/product/cvm` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=200): Obfuscated JS anti-bot challenge shell | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `todesk` | [ToDesk (todesk.com)](https://www.todesk.com/price.html) | `https://www.todesk.com/price.html` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 远程控制专业版。 |
| `aliyun_market` | [阿里云云市场 (market.aliyun.com)](https://market.aliyun.com) | `https://market.aliyun.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 仅当需要为工具站采购底层接口时手动启用。 |
| `bitrefill` | [Bitrefill (bitrefill.com)](https://www.bitrefill.com) | `https://www.bitrefill.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): Header cf-mitigated=challenge | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `codashop` | [Codashop (codashop.com)](https://www.codashop.com) | `https://www.codashop.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 官方直充渠道。 |
| `codeswholesale` | [CodesWholesale (codeswholesale.com)](https://codeswholesale.com) | `https://codeswholesale.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://codeswholesale.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。 |
| `coinsbee` | [Coinsbee (coinsbee.com)](https://www.coinsbee.com/en/shop) | `https://www.coinsbee.com/en/shop` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。 |
| `eneba` | [Eneba (eneba.com)](https://www.eneba.com) | `https://www.eneba.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。 |
| `ezpin` | [EZPin (ezpin.com)](https://ezpin.com) | `https://ezpin.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://ezpin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。 |
| `fanatical` | [Fanatical (fanatical.com)](https://www.fanatical.com/api/algolia/trending) | `https://www.fanatical.com/api/algolia/trending` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `funpay` | [FunPay (funpay.com)](https://funpay.com/en/) | `https://funpay.com/en/` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 俄罗斯最大 C2C 游戏/AI/订阅交易集市（良性 SPA 提取）。 |
| `g2a` | [G2A (g2a.com)](https://www.g2a.com) | `https://www.g2a.com` | `unreachable` | 状态异常=unreachable (无HTTP状态): TimeoutError: The read operation timed out | 检查本地代理/网络连通性或核实目标站点最新可用域名。 |
| `g2g` | [G2G (g2g.com)](https://www.g2g.com) | `https://www.g2g.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球最大英文游戏/AI 账号/订阅/礼品卡托管交易市场（良性 SPA 提取）。 |
| `gamivo` | [Gamivo (gamivo.com)](https://www.gamivo.com) | `https://www.gamivo.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Cloudflare challenge page | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `gmg` | [Green Man Gaming (greenmangaming.com)](https://www.greenmangaming.com) | `https://www.greenmangaming.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 正版 PC 游戏 Key，商业联盟提供 Catalog API。 |
| `isthereanydeal` | [IsThereAnyDeal (isthereanydeal.com)](https://isthereanydeal.com/deals/) | `https://isthereanydeal.com/deals/` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 全球正版数字商店历史最低价与全网打折雷达（良性 SPA 提取）。 |
| `kinguin` | [Kinguin (kinguin.net)](https://www.kinguin.net) | `https://www.kinguin.net` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=403): HTTP 403 Access Denied / WAF block | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `mtcgame` | [MTCGame (mtcgame.com)](https://www.mtcgame.com/itunes-gift-cards) | `https://www.mtcgame.com/itunes-gift-cards` | `error` | 状态异常=error (无HTTP状态): TimeoutError: The read operation timed out | 检查适配器解析逻辑或上游接口变更。 |
| `offgamers` | [OffGamers (offgamers.com)](https://www.offgamers.com) | `https://www.offgamers.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | API 采购需企业 KYB/AML。 |
| `qiyou_dms` | [奇游 DMS 加速器 (dms.qiyou.cn)](https://dms.qiyou.cn) | `https://dms.qiyou.cn` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://dms.qiyou.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。 |
| `rapidapi` | [RapidAPI Hub (rapidapi.com)](https://rapidapi.com/hub) | `https://rapidapi.com/hub` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 仅当需要为工具站采购底层接口时手动启用。 |
| `reloadly` | [Reloadly (reloadly.com)](https://www.reloadly.com) | `https://www.reloadly.com` | `auth_required` | 状态异常=auth_required (HTTP=200): 站点可达（HTTP 200，https://www.reloadly.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 | 纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。 |
| `royalcdkeys` | [RoyalCDKeys (royalcdkeys.com)](https://royalcdkeys.com) | `https://royalcdkeys.com` | `challenge_blocked` | 状态异常=challenge_blocked (HTTP=429): HTTP 429 Too Many Requests | 目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。 |
| `seagm` | [SEAGM (seagm.com)](https://www.seagm.com/card?code=gift-card) | `https://www.seagm.com/card?code=gift-card` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 官网分类列表可见具体卡品链接，实时面额价格在二级商品页动态加载。 |
| `tianapi` | [天聚数行 TianAPI (tianapi.com)](https://www.tianapi.com) | `https://www.tianapi.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 仅当需要为工具站采购底层接口时手动启用。 |
| `turgame` | [Turgame (turgame.com)](https://www.turgame.com) | `https://www.turgame.com` | `no_public_catalog` | 状态异常=no_public_catalog (HTTP=200): 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） | 官网公开浏览目录，JSON API 须通过 Reseller 独立站审核。 |

---

## 四、各已接入源详细档案（字段覆盖率与真实样本对照）

### `accsmarket` — AccsMarket (accsmarket.com)

- **官网**：https://accsmarket.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2688 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **269** 条（较上轮 +0），库内活跃 **269** 条
- **价格与币种**：USD: 0.002 ~ 375 (269条)
- **类目**：`account_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 269 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `37203` | GMail accounts | mix. May require confirmation via SMS. Email not included. 2fa is included in set. Registered with MIX ip. | `USD 0.139` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-may-require-confirmation-via-sms-email-not-included-2fa-is-included-in-set-registered-with-mix-ip-37203
  - `31418` | GMail accounts | mix. Email included without password. Registered with MIX ip. | `USD 0.278` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-confirm-email-included-without-password-registered-with-mix-ip-31418
  - `37200` | GMail accounts | mix. May require confirmation via SMS. Email included, may not work (does not affect the operation of the main account). Registered with MIX i… | `USD 0.278` | 质保=`-` | https://www.accsmarket.com/en/item/gmail-accounts--mix-may-require-confirmation-via-sms-email-included-may-not-work-does-not-affect-the-operation-of-the-main-account-registered-with-mix-ip
- **源头背景说明**：全球老牌社媒/邮箱/AI 账号批量采购市场，公开价格与库存目录（260+ SKU）。

### `ai_iq6` — IQ6 AI (ai.iq6.cn)

- **官网**：https://ai.iq6.cn | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`13167 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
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

### `aiapiprice` — 别买贵 (aiapiprice.com)

- **官网**：https://aiapiprice.com | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`15609 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5230** 条（较上轮 +0），库内活跃 **5230** 条
- **价格与币种**：CNY: 0 ~ 4320 (5223条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 99.9%, `currency` 99.9%, `url` 100.0%, `in_stock` 99.3%, `warranty` 33.8%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：抓取 59 个干净品类 JSON + 561 家 API 中转站，共 5230 条实时报价（失败 SKU: 0）
- **真实样本对照（前 3 条）**：
  - `sku:antigravity:906ec6df9a9dafbd` | 反重力资格号带RT | 高权重 | 有真实痕迹 | 已过反重力验证 |可直接激活Pro | `CNY 45.5` | 质保=`-` | https://pay.ldxp.cn/shop/GU3XQH61
  - `sku:antigravity:38a37f8cb8edeba0` | Gemini AI pro 20刀 独享三个月美区成品号 包反重力【质保6小时内首登】 | `CNY 68.2` | 质保=`6小时` | https://www.16688.com.cn/shop/S545395
  - `sku:antigravity:7cfc67b50c4842f9` | Antigravity反重力 pro 3个月成品号 【保1H首登】 | `CNY 71.5` | 质保=`-` | https://www.16688.com.cn/shop/S545395
- **源头背景说明**：官方提供 /api/index.json、/data/<sku>.json（48 个干净品类）与 /api/relays.json（568 家中转站）。

### `aiguangchang` — AI 广场 (aiguangchang.cn)

- **官网**：https://www.aiguangchang.cn | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`46705 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **124** 条（较上轮 +0），库内活跃 **127** 条
- **价格与币种**：CNY: 0.08 ~ 12000 (124条)
- **类目**：`ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /price-check/query 实测 5 组关键词 + /sites 站点目录，去重入库 124 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）
- **真实样本对照（前 3 条）**：
  - `9dc1bd85ca853c8c` | Chatgpt Free 普号(hotmail 含快捷取件) | `CNY 0.3` | 质保=`-` | https://www.aiguangchang.cn/site/20
  - `f9b9cbbdd17fd79f` | GPT UPI提链 ⚠️ 無掃碼渠道請勿下單！ | `CNY 3.0` | 质保=`-` | https://www.aiguangchang.cn/site/45
  - `1e487d4ea7c8efea` | ChatGPT普号 高质量手工注册老号 | `CNY 10.0` | 质保=`-` | https://www.aiguangchang.cn/site/12
- **源头背景说明**：32 个 AI 代充/账号卡网实时比价 + 收录站点导航。

### `aisou_pro` — Aisou 智充 (aisou.pro)

- **官网**：https://aisou.pro | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`39862 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **32** 条（较上轮 +0），库内活跃 **32** 条
- **价格与币种**：CNY: 32 ~ 66666 (32条)
- **类目**：`ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 9 个分类、去重后 32 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `30` | GPT PLUS 充值卡密(IOS美区质保) | `CNY 122.0` | 质保=`-` | https://aisou.pro/item/30
  - `63` | GPT Go 充值月卡卡密(IOS印区质保) | `CNY 35.0` | 质保=`-` | https://aisou.pro/item/63
  - `29` | GPT Go 充值月卡卡密(卡付) | `CNY 32.0` | 质保=`-` | https://aisou.pro/item/29
- **源头背景说明**：ACG-Faka 免登 JSON 接口；Grok+X+Cursor 三合一 Plus 等 AI 成品与代理发卡。

### `aixuvo` — 云际小铺 (aixuvo.top)

- **官网**：https://aixuvo.top | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`14875 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **170** 条（较上轮 +0），库内活跃 **170** 条
- **价格与币种**：CNY: 1.88 ~ 615 (170条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 170 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `461` | X账号购买 X成品号购买 | 附带邮箱使用权 | 首登保30分钟 | `CNY 1.88` | 质保=`-` | https://aixuvo.top/products/yunji-xxinpin
  - `612` | Instagram 账号 | 混合IP | 混合性别 | 部分资料已填 | 邮箱已验(不含邮箱) + 手机已验 | 已开启2FA | `CNY 3.0` | 质保=`-` | https://aixuvo.top/products/instagram-2fa-account
  - `179` | +57 哥伦比亚 Telegram账号 API接码登录 注册满7天以上 | `CNY 4.0` | 质保=`-` | https://aixuvo.top/products/didipifa-595
- **源头背景说明**：Dujiao-Next 公开接口直连；Grok Plus 与 AI 成品号源头站。

### `apppricelens` — AppPriceLens (apppricelens.com)

- **官网**：https://apppricelens.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`6193 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 +0），库内活跃 **14** 条
- **价格与币种**：USD: 1.1 ~ 108.47 (11条)
- **类目**：`ai_subscription`, `digital_goods`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 AppPriceLens 解析 11 款核心 AI/效率工具的全球最低官方区与折合美元价
- **真实样本对照（前 3 条）**：
  - `chatgpt-6448311069` | ChatGPT（全球最低 🇮🇩 Indonesia Asia） | `USD 4.07` | 质保=`-` | https://apppricelens.com/app/chatgpt-6448311069
  - `claude-by-anthropic-6473753684` | Claude by Anthropic（全球最低 🇮🇩 Indonesia Asia） | `USD 108.47` | 质保=`-` | https://apppricelens.com/app/claude-by-anthropic-6473753684
  - `google-gemini-6477489729` | Google Gemini（全球最低 🇰🇷 South Korea Asia） | `USD 1.51` | 质保=`-` | https://apppricelens.com/app/google-gemini-6477489729
- **源头背景说明**：全球 50+ 国家 App Store 订阅真实最低价区对照基准，自动识别 ChatGPT/Claude/Grok/Notion/Shadowrocket 最便宜国家。

### `burstpro` — BurstPro 智选商城 (burstpro.ai.online)

- **官网**：https://burstpro.ai.online | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:40+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`probe_only` | **耗时**：`11079 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:40+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`dns_error` — URLError: <urlopen error [Errno 11001] getaddrinfo failed>
- **处理建议**：遇 WAF/断连时按日志排查节点或人工访问原站确认。
- **源头背景说明**：Claude Pro/Max 自助直充 CDK ¥140（域名偶发不可达，保持监控以便人工排查）。

### `catcard` — 猫咔 AI (catcard.uk)

- **官网**：https://catcard.uk | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12501 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **23** 条（较上轮 +0），库内活跃 **23** 条
- **价格与币种**：CNY: 0.01 ~ 3150 (23条)
- **类目**：`account_goods`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 26.1%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 catcard.uk /api/products 拉取 23 个现货 AI 商品与代理资格
- **真实样本对照（前 3 条）**：
  - `44` | 【人机邮箱】普号22-24年（需申诉） | `CNY 1.5` | 质保=`-` | https://catcard.uk/products/44
  - `46` | 【GPT】Plus 一个月官方直充（质保订阅） | `CNY 125.0` | 质保=`-` | https://catcard.uk/products/46
  - `60` | 【短效接码】OpenAI Codex 接码 | `CNY 1.5` | 质保=`无售后` | https://catcard.uk/products/60
- **源头背景说明**：Claude 过 KYC 独享普号 ¥90 / 代过 ¥100 / Gemini / GPT 源头厂，站内直接支持代理资格开通。

### `cccrad` — CC 卡网 (cccrad.uk)

- **官网**：https://cccrad.uk | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12758 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:29+00:00` | 最近失败 `-`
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

### `ccdawang` — 大王 AI (ccdawang.win)

- **官网**：https://ccdawang.win | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:43+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`probe_only` | **耗时**：`11439 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:43+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：遇 WAF/断连时按日志排查节点或人工访问原站确认。
- **源头背景说明**：GPT Plus 菲区半价官充 ¥55 / Pro 5x 智利 ¥625（前端有 Cloudflare 盾，仍保留持续监控与失败日志）。

### `dalooai` — DalooAI (dalooai.com)

- **官网**：https://dalooai.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:35+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`42015 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:35+00:00` | 最近失败 `-`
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

### `darkstore` — DarkStore (dark.shopping)

- **官网**：https://dark.shopping | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:40+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2987 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:40+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **13** 条（较上轮 +0），库内活跃 **13** 条
- **价格与币种**：RUB: 1.9 ~ 499.99 (13条)
- **类目**：`account_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 13 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `603f22648cb196d2` | Gmail | USED SELFREG | `RUB 7.25` | 质保=`-` | https://darkstore.bz/product/gmail-with-submail-used-full-valid-100-garanty-4-hour-live-4-24
  - `5d2a824f2ece73ad` | АВТОРЕГИ gmail | Подтверждены по смс | Не требуют смс при входе | Отлежка mix | Premium качество | 24-48h live | `RUB 24.65` | 质保=`-` | https://darkstore.bz/product/avtoregi-gmail-podtverzdeny-po-sms-ne-trebuut-sms-pri-vhode-otlezka-do-2h-mesacev-premium-kacestvo
  - `f22131da84b78a1f` | OUTLOOK ACCOUNTS | 1 MONTH AGED | WEB LOGIN | OAUTH2 TOKEN | POP3, IMAP, SMTP ACTIVATED | `RUB 1.9` | 质保=`-` | https://darkstore.bz/product/akkaunty-outlook-akkaunty-vida-poctaoutlookcom-pol-mix-aktivirovany-pop3-smtp-imap
- **源头背景说明**：俄区自动化批量账号发卡大市，公开卢布报价与库存。

### `firstmail` — FirstMail (firstmail.ltd)

- **官网**：https://firstmail.ltd/shop/ | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:41+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2552 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:41+00:00` | 最近失败 `-`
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

### `geopriced` — GeoPriced (geopriced.com)

- **官网**：https://geopriced.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:41+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`3246 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:41+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球订阅制服务（AI/流媒体/SaaS）跨国定价套利对比雷达。
- **源头背景说明**：全球订阅制服务（AI/流媒体/SaaS）跨国定价套利对比雷达。

### `kaquanjishi` — 卡券集市 (kaquanjishi.com)

- **官网**：https://www.kaquanjishi.com | **定位**：`radar_reference` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:42+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`44169 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:42+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **877** 条（较上轮 -20），库内活跃 **908** 条
- **价格与币种**：CNY: 0.01 ~ 939.675 (877条)
- **类目**：`digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /price-check/query 实测 5 组关键词 + /sites 站点目录，去重入库 877 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）
- **真实样本对照（前 3 条）**：
  - `81b7266e2b85309d` | 闲鱼发布肯德基商品代下单目月入1W+，小白店铺当天出单【课程项目解析】 | `CNY 0.01` | 质保=`-` | https://www.kaquanjishi.com/site/26
  - `03b820fb6b5800f6` | 【官方CDK】肯德基-代金券 | 到店5元 ·面值 |『二维码』 | `CNY 3.262` | 质保=`-` | https://www.kaquanjishi.com/site/24
  - `cc09a8ec1b5507de` | 【自动充值】肯德基礼品卡5元『直冲手机号』 | `CNY 4.8` | 质保=`-` | https://www.kaquanjishi.com/site/11
- **源头背景说明**：聚合餐饮代下与权益卡网。

### `kaquanwang` — 卡券网 (kaquanwang.cn)

- **官网**：https://www.kaquanwang.cn | **定位**：`radar_reference` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:43+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`44633 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:43+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **990** 条（较上轮 +0），库内活跃 **1028** 条
- **价格与币种**：CNY: 0.01 ~ 621.64 (990条)
- **类目**：`digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 /price-check/query 实测 5 组关键词 + /sites 站点目录，去重入库 990 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）
- **真实样本对照（前 3 条）**：
  - `3059f0f64aeebd2a` | 免费领取腾讯视频会员教程 | `CNY 0.01` | 质保=`-` | https://www.kaquanwang.cn/site/11
  - `489903a57ee4afb4` | 2026腾讯AI龙虾WorkBuddy全套教程，从安装配置到功能拆解，零基础学懂AI办公自动化工具 | `CNY 0.01` | 质保=`-` | https://www.kaquanwang.cn/site/26
  - `81182814347f0c8c` | 腾讯WorkBuddy实战课-零代码AI办公：安装部署×远程控制×提示词技巧×文件处理×文档生成×数据分析 | `CNY 0.01` | 质保=`-` | https://www.kaquanwang.cn/site/26
- **源头背景说明**：聚合权益/卡券/瓶盖货源站实时比价与导航。

### `kelie_faka` — 可列卡网 (123456787kelie.top)

- **官网**：https://123456787kelie.top | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:48+00:00` | **状态**：`unreachable` (HTTP `520`) | **方式**：`json_api` | **耗时**：`5196 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:48+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`http_520` — Unexpected HTTP 520 from https://123456787kelie.top/user/api/index/data
- **源头背景说明**：ACG-Faka 免登 JSON 接口；Grok Plus / 低价 Gmail 与普号源头站。

### `ldxp` — 链动小铺货源广场 (ldxp.cn)

- **官网**：https://www.ldxp.cn | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:43+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`475 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:43+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.ldxp.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需人工登录 https://www.ldxp.cn 商户后台并复制有效会话 cookie 至 config.local.json -> supply.sources.ldxp.cookie（或在后台直接操作一键对接）。
- **源头背景说明**：前端受阿里云 WAF 保护且货源广场需商户登录，但后台支持免对接码一键对接进己方店铺。

### `onlyai` — OnlyAI (onlyai.pro)

- **官网**：https://onlyai.pro | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:44+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`36167 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:44+00:00` | 最近失败 `-`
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

### `openprice` — OpenPrice (openprice.club)

- **官网**：https://openprice.club | **定位**：`radar_reference` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:44+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`markdown_feed` | **耗时**：`4868 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:44+00:00` | 最近失败 `-`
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

### `qifeng_ai` — 奇风 AI (shop.qifeng-ai.com)

- **官网**：https://shop.qifeng-ai.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:44+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`2180 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:44+00:00` | 最近失败 `-`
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

### `tehuio` — 特惠 AI (tehuio.com)

- **官网**：https://tehuio.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:45+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`6220 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:45+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **18** 条（较上轮 +0），库内活跃 **18** 条
- **价格与币种**：CNY: 4 ~ 3000 (18条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 4 个分类、去重后 18 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `46` | ChatGPT Go一个月 CDK 自助激活 | `CNY 34.0` | 质保=`-` | https://tehuio.com/item/46
  - `30` | 【秒冲】GPT续费一个月卡密《质保订阅不质保封号》可囤 安卓ios均支持 | `CNY 140.0` | 质保=`-` | https://tehuio.com/item/30
  - `8` | 1个月GPT Plus 成品账号（质保订阅） | `CNY 68.0` | 质保=`-` | https://tehuio.com/item/8
- **源头背景说明**：ACG-Faka 免登 JSON 接口；虚拟卡 / Codex 号池 / Gemini Ultra 源头站。

### `tuzifaka` — 兔子发卡 (tuzifaka.net)

- **官网**：https://tuzifaka.net | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:46+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1000 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:46+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **87** 条（较上轮 +0），库内活跃 **87** 条
- **价格与币种**：CNY: 2 ~ 4000 (87条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 96.6%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 87 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `381` | 已购小火箭 Shadowrocket｜苹果ID下载（不可改密）·到手即用 | `CNY 46.64` | 质保=`-` | https://tuzifaka.net/buy/381
  - `952` | 苹果ID 协助解锁服务｜违规绑手机/开双重认证/设置里登录导致锁机｜¥200 一次 | `CNY 200.0` | 质保=`-` | https://tuzifaka.net/buy/952
  - `1` | 苹果ID成品号（可改密）| 自带$美金已购小火箭Shadowrocket | 含密保 | 独享｜可改密码·货源不多随时涨价 | `CNY 65.9` | 质保=`-` | https://tuzifaka.net/buy/1
- **源头背景说明**：首页直接输出 170+ AI/苹果ID/代充卡片与人民币报价及库存。

### `xxxyan` — 乄杂货小店 (xxxyan.cc)

- **官网**：https://xxxyan.cc | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:47+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1268 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:47+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **26** 条（较上轮 +0），库内活跃 **26** 条
- **价格与币种**：CNY: 2 ~ 670 (26条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Dujiao-Next /api/v1/public/products 抓取 26 个商品（币种 CNY）
- **真实样本对照（前 3 条）**：
  - `2` | Google voice | `CNY 35.0` | 质保=`-` | https://xxxyan.cc/products/Googlevoice-account
  - `20` | Gmail(美国）2FA一年以上 | `CNY 10.0` | 质保=`-` | https://xxxyan.cc/products/Old-Gmail-Account-Usa
  - `1` | Gmail(随机)一年以上 | `CNY 7.5` | 质保=`-` | https://xxxyan.cc/products/Google-account
- **源头背景说明**：Dujiao-Next 公开接口直连；Midjourney 与 AI 代充杂货小店。

### `zhanghao66` — 张号66 (www.zhanghao66.com)

- **官网**：https://www.zhanghao66.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:48+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`28782 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:48:48+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **36** 条（较上轮 +0），库内活跃 **36** 条
- **价格与币种**：CNY: 0.03 ~ 3080 (36条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：成功抓取 15 个分类、去重后 36 条商品（已用 commodityDetail 校验真实标价与预定状态）（完整快照）
- **真实样本对照（前 3 条）**：
  - `513` | 🔥Gemini正规充值pro1个月成品账号（ 本店唯一100%可用 Gemini4） | `CNY 50.0` | 质保=`-` | https://www.zhanghao66.com/item/513
  - `515` | CapCut（国际剪映）个人版 pro 账号 1 个月会员 | `CNY 10.0` | 质保=`-` | https://www.zhanghao66.com/item/515
  - `16` | Gemini Pro【成品账号｜基本不可使用反重力/基本能用最新模型/不承诺会员时长，只承诺有 Gemini pro标识】 | `CNY 26.0` | 质保=`-` | https://www.zhanghao66.com/item/16
- **源头背景说明**：ACG-Faka 免登 JSON 接口；主售 Gemini/GPT/Claude/海外订阅，主域须走 www.zhanghao66.com（裸域可能触发连接重置），须物理隔离。

### `zhanghaoya` — 账号鸭 (zhanghaoya.com)

- **官网**：https://www.zhanghaoya.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:48:49+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`332 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `13` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:49+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：主售海外社媒/邮箱/Google/Apple ID，属高敏灰区；有卡密提取 API (/store/ga/account)。

### `ali1688` — 1688 虚拟类目 (1688.com)

- **官网**：https://www.1688.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:49+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`511 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:49+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.1688.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：须个人买家账号登录 1688 网页/App 搜索「虚拟一件代发 / 卡密自动发货」并与实力商家旺旺询价；开放平台交易 API 须开发者权限审核。
- **源头背景说明**：未登录搜索常触发滑块/登录拦截，不可自动化裸爬。

### `bfsup` — 半方数卡 (b2b.bfsup.com)

- **官网**：https://b2b.bfsup.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:49+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`457 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:49+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://b2b.bfsup.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：在 https://b2b.bfsup.com 免费注册并完成个人实名（永久免保证金），登录后台查看供应商比价与开放 API 密钥。
- **源头背景说明**：纯 SPA 后台鉴权；引入平安银行资金监管，采购端永久免费。

### `catfk` — 云猫寄售 (catfk.com)

- **官网**：https://catfk.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:49+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`451 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:49+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://catfk.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注意：www.catfk.com DNS 解析失败，须访问根域名 https://catfk.com；主定位为 1.8% 费率发卡收银 SaaS，分销/商户库存须注册登录后查看。
- **源头背景说明**：不建议重仓压款，适合轻量发卡或对照查价。

### `chengquan` — 橙券 (chengquan.cn)

- **官网**：https://www.chengquan.cn | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:49+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1593 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:49+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.chengquan.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需个体工商户或企业营业执照注册审核通过后，开通 B2B OpenAPI 获取实时批发价与自动下单回调。
- **源头背景说明**：企业级数字权益 API 池。

### `faka5188` — 数卡5188 (faka.com.cn)

- **官网**：https://www.faka.com.cn | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:50+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1401 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:50+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.faka.com.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需登录 https://www.faka.com.cn 商户端查看分销/供货库。
- **源头背景说明**：前端为 Vite SPA（仅返回极简壳）。

### `feedov` — 蜜蜂汇云 (feedov.cn)

- **官网**：https://www.feedov.cn | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:52+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`probe_only` | **耗时**：`779 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:52+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`ssl_error` — URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: certificate has expired (_ssl.c:1010)
- **处理建议**：注意：实测 www.feedov.cn TLS 证书已过期导致严格 HTTPS 校验失败；须待站方续期证书后，个人 0 代理费实名入驻并从 Apifox 文档获取 API 密钥。
- **源头背景说明**：旧域名 feedov.com 超时；当前 feedov.cn 证书过期，按安全规则不关闭 verify=True。

### `fulu` — 福禄开放平台 (fulu.com)

- **官网**：https://www.fulu.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:52+00:00` | **状态**：`unreachable` (HTTP `405`) | **方式**：`probe_only` | **耗时**：`1098 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:52+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`http_405` — Unexpected HTTP 405 from https://www.fulu.com
- **处理建议**：福禄官网对非浏览器 GET 返回 405/WAF，且正式接入须企业资质签约审核获取 OpenAPI AppKey。
- **源头背景说明**：头部企业级数字权益供应商。

### `kashangyun` — 卡商云 (kashangyun.com)

- **官网**：https://www.kashangyun.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:51+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`11983 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:51+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.kashangyun.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需企业/个体户资质注册商户并完成 API 对接审核。
- **源头背景说明**：企业级数字权益 API 池。

### `kuaifaka` — 快发卡 (kuaifaka.com)

- **官网**：https://www.kuaifaka.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:52+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`11609 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:52+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.kuaifaka.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：登录 https://www.kuaifaka.com 商户后台查看供货/寄售商品及商户 API。
- **源头背景说明**：主打帮卖家收款发卡的 SaaS 平台。

### `laohugua` — 老虎瓜 (laohugua.com)

- **官网**：https://www.laohugua.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:53+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`probe_only` | **耗时**：`653 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:53+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`ssl_error` — URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, certificate is not valid for 'www.laohugua.com'. (_ssl.c:1010)
- **处理建议**：需个体户/企业营业执照注册审核通过后开通开放平台 API。
- **源头背景说明**：企业级数字权益 API 池。

### `lcsup` — 乐辰数卡 (shop.lcsup.com)

- **官网**：https://shop.lcsup.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:53+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`467 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:53+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://shop.lcsup.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：在 https://shop.lcsup.com 注册并完成个人实名后登录商城看 6000+ 权益报价，在开发者后台领取免费 API 密钥。
- **源头背景说明**：支持单张起批、API 直充/提卡与人工单采。

### `ofcard` — 欧飞数卡 (ofcard.com)

- **官网**：https://ofcard.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:54+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`probe_only` | **耗时**：`327 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:54+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`ssl_error` — URLError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, certificate is not valid for 'ofcard.com'. (_ssl.c:1010)
- **处理建议**：注意：实测 ofcard.com 与 www.ofcard.com 均存在 TLS 证书域名不匹配；同时欧飞面向企业/个体户商户审核开放 API。
- **源头背景说明**：企业级数字权益 API 池；证书异常需向官方核对最新接口域名。

### `onepvf` — 轻舟寄售 (1pvf.com)

- **官网**：https://www.1pvf.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:48:54+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`12654 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:48:54+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.1pvf.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册商户登录 https://www.1pvf.com 后台即可查看内嵌「代理/分销商品库」及商户 API 文档。
- **源头背景说明**：定位为 SaaS 寄售收银 + 内嵌部分分销货源。

### `qianxiquan` — 千禧券 (qianxiquan.com)

- **官网**：https://www.qianxiquan.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:03+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`718 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:03+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **20** 条（较上轮 +0），库内活跃 **20** 条
- **价格与币种**：-
- **类目**：`digital_goods`
- **字段真实覆盖率**：`price` 0.0%, `currency` 0.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：已从公开页面抓取 20 条展示条目；完整实时后台报价仍需：个人可实名联系 400/微信客服开通商户并预存 ¥500 起解锁实时批发折扣与标准化 API（旧域名 client.qianxiquan.com DNS 已失效）。
- **真实样本对照（前 3 条）**：
  - `8fa6e5dac1111a00` | 千禧券供应品类：盒马鲜生礼品卡 盒马鲜生礼品卡 | `未标价` | 质保=`-` | https://www.qianxiquan.com/productlist/5.html
  - `c0e5d05f391b7e9e` | 千禧券供应品类：网易严选超级会员 网易严选超级会员 | `未标价` | 质保=`-` | https://www.qianxiquan.com/productlist/9.html
  - `638703d74dca451d` | 千禧券供应品类：唯品会礼品卡 唯品会礼品卡 | `未标价` | 质保=`-` | https://www.qianxiquan.com/productlist/89.html
- **源头背景说明**：官网公开展示大类，实际拿货价与 API 须预存开通。

### `quancangyun` — 券仓云 (quancangyun.com)

- **官网**：https://www.quancangyun.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:03+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1007 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:03+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.quancangyun.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需个体户/企业营业执照注册商户审核通过后获取 B2B OpenAPI 密钥与实时报价。
- **源头背景说明**：企业级数字权益 API 池。

### `qxwjs` — 千寻网寄售 (qxwjs.com)

- **官网**：https://www.qxwjs.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:04+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1300 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:04+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.qxwjs.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需登录 https://www.qxwjs.com 商户后台查看代理商品库与接口文档。
- **源头背景说明**：与轻舟同系 SaaS 寄售界面。

### `supcn` — 一卡通 (sup.cn)

- **官网**：https://www.sup.cn | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:04+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1190 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:04+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.sup.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需商户注册及个体户/企业资质审核后方能拉取实时商品池与下单。
- **源头背景说明**：企业级数字权益 API 池。

### `wanmahui` — 万码惠 / 码速达 (wanmahui.com)

- **官网**：https://www.wanmahui.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:05+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1250 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:05+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.wanmahui.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：免费注册个人/商户账号进入「数卡供货中心」，并在开放平台 https://supplier-api.wanmahui.com/ 申请 app_key 与 app_secret。
- **源头背景说明**：1000+ 商品，支持云卡库自动发货与闲管家/淘宝/抖店对接。

### `yikequanyi` — 易客权益 (shop.yikequanyi.com)

- **官网**：https://shop.yikequanyi.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:05+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`730 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:05+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://shop.yikequanyi.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：在 https://shop.yikequanyi.com/login 注册并认证账号、预充余额后，进入开发者中心领取商品同步 API 密钥。
- **源头背景说明**：基于 KSS 系统的 Vue SPA，未登录访客会被重定向到 /login。

### `yiquanyi` — 亿权益 (shop.yiquanyi.com)

- **官网**：https://shop.yiquanyi.com | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:11+00:00` | **状态**：`unreachable` (HTTP `502`) | **方式**：`probe_only` | **耗时**：`4633 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:11+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`http_502` — Unexpected HTTP 502 from https://shop.yiquanyi.com
- **处理建议**：注册时邀请码点击「跳过」即可免费登录后台看 3200+ 商品，在 ucenter/account?type=Tab3 获取测试 API 密钥（高权限通常需执照）。
- **源头背景说明**：官网 https://www.yiquanyi.com；商城端实测未登录 SPA 时存在 504/登录态约束。

### `alimama` — 淘宝联盟 (pub.alimama.com)

- **官网**：https://pub.alimama.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:06+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`605 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:06+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://pub.alimama.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：个人身份证+淘宝号注册阿里妈妈并创建推广位/应用，审核通过后调用官方淘宝客 OpenAPI。
- **源头背景说明**：全站带佣商品；平台代扣个税。

### `csdn` — CSDN 学院 (edu.csdn.net)

- **官网**：https://edu.csdn.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:07+00:00` | **状态**：`challenge_blocked` (HTTP `521`) | **方式**：`probe_only` | **耗时**：`448 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:07+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`js_waf_521` — HTTP 521 JavaScript WAF cookie challenge
- **处理建议**：实测返回 HTTP 521 混淆 JS 反爬挑战（setTimeout/cookie 校验）；按安全规则不绕过，需官方合作或正常浏览器人工查看。
- **源头背景说明**：技术课程/电子书。

### `ctfile` — 诚通网盘 (ctfile.com)

- **官网**：https://www.ctfile.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:07+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`378 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:07+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.ctfile.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：官网首页仅为极简 SPA 登录壳，须注册个人账号进入后台查看 VIP 分成与下载收益规则。
- **源头背景说明**：文件下载 CPA/CPS。

### `dataoke` — 大淘客 (dataoke.com)

- **官网**：https://www.dataoke.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:07+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`804 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:07+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.dataoke.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册大淘客账号并完成淘宝联盟媒体备案后申请 /kfpt/openapi.html AppKey/AppSecret（其 /qlist/ 接口实测返回 502/需登录态）。
- **源头背景说明**：淘客选品库。

### `fengxiaotui` — 蜂小推 (fengxiaotui.com)

- **官网**：https://www.fengxiaotui.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:07+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1084 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:07+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.fengxiaotui.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：须注册登录（常用码 60823458）后查看任务列表；部分网络环境域名解析或连接不稳定。
- **源头背景说明**：网盘/应用拉新。

### `geektime` — 极客时间 (time.geekbang.org)

- **官网**：https://time.geekbang.org/serv/v3/product/list | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:08+00:00` | **状态**：`unreachable` (HTTP `451`) | **方式**：`probe_only` | **耗时**：`518 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:08+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`http_451` — Unexpected HTTP 451 from https://time.geekbang.org/serv/v3/product/list
- **处理建议**：实测直连 API 接口返回 HTTP 451（合规/风控校验），需使用浏览器/App 登录后查看课程与分销返现。
- **源头背景说明**：IT 技术课程。

### `haojingke` — 蚂蚁星球 / 好京客 (haojingke.com)

- **官网**：https://www.haojingke.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:08+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1461 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:08+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.haojingke.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：手机号注册 https://www.haojingke.com 并在开放平台领取 apikey，写入 config.local.json -> supply.sources.haojingke.api_key。
- **源头背景说明**：个人手机号免邀请码注册，开放平台免费领 1 个 apikey；需配合淘宝/京东联盟授权。

### `htknow` — 海豚知道 (htknow.com)

- **官网**：https://www.htknow.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:08+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1203 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:08+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.htknow.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：官网主要展示 SaaS 版本介绍；真实课程选品中心与分账 API 须注册成为达人/机构合作方后登录查看。
- **源头背景说明**：知识付费分销平台。

### `imooc` — 慕课网 (coding.imooc.com)

- **官网**：https://coding.imooc.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:09+00:00` | **状态**：`challenge_blocked` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`623 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:09+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`js_obfuscated_challenge` — Obfuscated JS anti-bot challenge shell
- **处理建议**：实测返回混淆 JS 反爬挑战壳（_0x... 混淆）；按安全规则不绕过，需官方合作或正常浏览器访问。
- **源头背景说明**：实战编程课。

### `jd_union` — 京东联盟 (union.jd.com)

- **官网**：https://union.jd.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:09+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1331 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:09+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://union.jd.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：个人京东号实名注册京东联盟并创建应用密钥调用 jd.union.open.*。
- **源头背景说明**：京东全站虚拟/实物 CPS。

### `jutuike` — 聚推客联盟 (jutuike.com)

- **官网**：https://www.jutuike.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:09+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`2173 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:09+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.jutuike.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：微信扫码免费注册 https://www.jutuike.com 获取 apikey，写入 config.local.json -> supply.sources.jutuike.api_key。
- **源头背景说明**：0 门槛无需邀请码/执照；个人微信扫码注册领 apikey 即可通过 POST /union/act 拉取美团/饿了么/电影/餐饮 CPS。

### `lingyang` — 羚羊推客 (lingyangtuike.com)

- **官网**：https://www.lingyangtuike.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:10+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1508 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:10+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.lingyangtuike.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：使用公开码 000002 / 632045 注册登录后在后台查看拉新与短剧分销报价。
- **源头背景说明**：无免登公开 API。

### `mbd` — 面包多 (mbd.pub)

- **官网**：https://mbd.pub | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:10+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12979 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:10+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **15** 条（较上轮 +0），库内活跃 **15** 条
- **价格与币种**：-
- **类目**：`knowledge_course`
- **字段真实覆盖率**：`price` 0.0%, `currency` 0.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过公开接口 x.mbd.pub/api/landing_show 获取 15 个首页精选创作者数字作品（样本展示）
- **真实样本对照（前 3 条）**：
  - `8489` | 扳手小动物（苏亚+罗伦） | `未标价` | 质保=`-` | https://mbd.pub/o/bread/aJmbmw==
  - `8496` | 扳手少年 第01话 | `未标价` | 质保=`-` | https://mbd.pub/o/bread/aJmcmA==
  - `8551` | 扳手少年 第002话 | `未标价` | 质保=`-` | https://mbd.pub/o/bread/aJqYkw==
- **源头背景说明**：创作者数字作品自定义 20%~50% CPS 分销。

### `paperyy` — PaperYY 查重 (paperyy.com)

- **官网**：https://www.paperyy.com | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:11+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`12724 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:11+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.paperyy.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：官网可解析免费/基础查重入口，完整 OEM 分站独立定价及查重 API 须联系开通独立代理账户。
- **源头背景说明**：严格禁止论文代写。

### `pdd_jinbao` — 多多进宝 (jinbao.pinduoduo.com)

- **官网**：https://jinbao.pinduoduo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:11+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`14676 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:11+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://jinbao.pinduoduo.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册多多进宝与拼多多开放平台应用获取 client_id/client_secret。
- **源头背景说明**：拼多多 CPS（注意虚拟卡券风控）。

### `qingchuang` — 轻创优选 (qingchuangyouxuan.com)

- **官网**：https://www.qingchuangyouxuan.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:12+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`11762 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:12+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.qingchuangyouxuan.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：使用公开首码 88888 / 888111 注册登录后进入任务大厅查看网盘/拉新单价。
- **源头背景说明**：无免登公开任务列表。

### `rentuibang` — 任推邦 (rentuibang.app)

- **官网**：https://rentuibang.app | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:15+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`427 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:15+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://rentuibang.app），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：需下载 App 使用官方邀请码 100001 或 188188 注册并完成身份证+人脸实名，方可查看任务大厅各网盘/短剧佣金单价。
- **源头背景说明**：满 ¥10 T+1 提现。

### `tuiquanke` — 推券客 (tuiquanke.com)

- **官网**：https://www.tuiquanke.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:18+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`probe_only` | **耗时**：`2078 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:18+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`http_403` — HTTP 403 response from https://www.tuiquanke.com
- **处理建议**：注册推券客并绑定淘宝联盟 PID 获取开放 API 密钥。
- **源头背景说明**：淘客 CPS 选品库。

### `xiaobot` — 小报童 (xiaobot.net)

- **官网**：https://xiaobot.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:17+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`722 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:17+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://xiaobot.net），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：实测访问 /explore 会跳转至 /subscribed（登录态拦截），无公开无认证目录 API；须登录后浏览分销专栏（最高 60% CPS）。
- **源头背景说明**：专栏质量高但必须登录。

### `xiaoe` — 小鹅通 (xiaoe-tech.com)

- **官网**：https://www.xiaoe-tech.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:17+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1331 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:17+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.xiaoe-tech.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：非公开大市场，须逐家联系使用小鹅通的开课商家申请成为推广员或由商家授权 client_id。
- **源头背景说明**：知识店铺 SaaS。

### `xingzi` — 星子助推 (xingziwenhua.com)

- **官网**：https://www.xingziwenhua.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:17+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`525 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:17+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.xingziwenhua.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：须通过微信小程序填邀请码 8x25k 注册登录后查看任务佣金。
- **源头背景说明**：主打短剧/小说/网盘推客。

### `yzcps` — 云瞻开放平台 (yzcps.cn)

- **官网**：https://yzcps.cn | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:18+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1469 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:18+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.yzcps.cn/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：通过官方免求人入口 https://pub.yunzhanxinxi.com/login?inviteId=29 注册获取 apikey。
- **源头背景说明**：覆盖霸王餐/电影/点餐/外卖/拉新。

### `zsxq` — 知识星球 (zsxq.com)

- **官网**：https://www.zsxq.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:18+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`470 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:18+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.zsxq.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：官方「分享有赏」分销列表仅在登录 App/网页后对满 30 天且 ≥50 人的星球开放。
- **源头背景说明**：5%~24%+ 分成。

### `adguard` — AdGuard (adguard.com)

- **官网**：https://adguard.com/en/license.html | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:18+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`5254 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:18+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：AdGuard 广告拦截与 VPN 年度/终身买断授权。
- **源头背景说明**：AdGuard 广告拦截与 VPN 年度/终身买断授权。

### `adobe` — Adobe Creative Cloud (adobe.com)

- **官网**：https://www.adobe.com/creativecloud/plans.html | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:19+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`349 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:19+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`waf_403` — HTTP 403 Access Denied / WAF block
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `affiliate_watch` — Affiliate.Watch (affiliate.watch)

- **官网**：https://affiliate.watch | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`7477 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **38** 条（较上轮 +0），库内活跃 **38** 条
- **价格与币种**：EUR: 35 ~ 150 (2条) | USD: 0.05 ~ 2000 (36条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 38 条展示条目；
- **真实样本对照（前 3 条）**：
  - `4a91d702b8979bff` | Affiliate.Watch (affiliate.watch) - NordVPN | `USD 50.0` | 质保=`-` | https://affiliate.watch/affiliate/nordvpn
  - `8363b7df21299cc3` | Affiliate.Watch (affiliate.watch) - Semrush | `USD 200.0` | 质保=`-` | https://affiliate.watch/affiliate/semrush
  - `418b74e778515dff` | Affiliate.Watch (affiliate.watch) - Exness | `USD 1850.0` | 质保=`-` | https://affiliate.watch/affiliate/exness
- **源头背景说明**：前端 SPA 动态加载联盟目录，启用良性 SPA 只读渲染尝试抓取。

### `aiviy` — 艾维商城 (aiviy.com)

- **官网**：https://www.aiviy.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`18253 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5** 条（较上轮 +0），库内活跃 **5** 条
- **价格与币种**：CNY: 16 ~ 148 (5条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从艾维商城首页精准提取 5 款正版软件并补齐详情介绍
- **真实样本对照（前 3 条）**：
  - `baimiao` | 白描 - OCR文字识别与文件扫描全能处理 | `CNY 16.0` | 质保=`-` | https://www.aiviy.com/item/baimiao
  - `todesk` | ToDesk 专业版 远程访问 远程控制 工具 | `CNY 148.0` | 质保=`-` | https://www.aiviy.com/item/todesk
  - `avg-ultimate` | AVG Ultimate 终极安全套件 杀毒软件 | `CNY 129.0` | 质保=`-` | https://www.aiviy.com/item/avg-ultimate
- **源头背景说明**：需联系官网在线客服申请 pid= 后走 CPS；注意强制直连(不走代理)避免切换成美元报价。

### `anderro` — Anderro (anderro.com)

- **官网**：https://anderro.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:20+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`954 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:20+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 4.2 ~ 100 (3条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 3 条展示条目；
- **真实样本对照（前 3 条）**：
  - `b7adcc866733ffc9` | Anderro (anderro.com) - Recruit affiliates. Earn on their sales. | `USD 100.0` | 质保=`-` | https://anderro.com
  - `fcb61d553469e706` | Anderro (anderro.com) - Everything you need. | `USD 4.2` | 质保=`-` | https://anderro.com
  - `700eefaf7af35dd1` | Anderro (anderro.com) - Real-time tracking | `USD 4.2` | 质保=`-` | https://anderro.com
- **源头背景说明**：首页展示商家入驻与目录入口，启用良性 SPA/通用卡片解析。

### `appsumo` — AppSumo (appsumo.com)

- **官网**：https://appsumo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:22+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`1388 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:22+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `apsdai` — 软代 (apsdai.com)

- **官网**：https://www.apsdai.com | **定位**：`resale_manual` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:22+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`544 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:22+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。
- **源头背景说明**：需注册软代分销账号登录查看正版软件代销拿货价。

### `apsgo` — 软购商城 (apsgo.com)

- **官网**：https://apsgo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:23+00:00` | **状态**：`challenge_blocked` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`686 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:23+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`js_pow_challenge` — SHA-256 Proof-of-Work anti-bot challenge
- **处理建议**：apsgo.com 启用了前端 SHA-256 PoW 反爬验证；遵循规则不破解/绕过验证，需在正常浏览器人工浏览或联系申请 ?id= 联盟合作。
- **源头背景说明**：原域名 iruan.cn 已失效；apsgo.com 首页返回 SHA-256 工作量证明 (PoW) 反爬拦截。

### `artlist` — Artlist (artlist.io)

- **官网**：https://artlist.io/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:24+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`629 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:24+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `awin` — Awin (awin.com)

- **官网**：https://www.awin.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:23+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`827 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:23+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.awin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册 Awin Publisher（新号通常需 $1/$5 验证金可退），通过广告主审核后使用 Publisher API。
- **源头背景说明**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

### `bitwarden` — Bitwarden (bitwarden.com)

- **官网**：https://bitwarden.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:23+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`554 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:23+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4** 条（较上轮 +0），库内活跃 **4** 条
- **价格与币种**：USD: 1.65 ~ 6 (4条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 4 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `1cf677282ec0997b` | Bitwarden (bitwarden.com) - Premium | `USD 1.65` | 质保=`-` | https://bitwarden.com/pricing/
  - `07741aeedf99dbf5` | Bitwarden (bitwarden.com) - Families | `USD 3.99` | 质保=`-` | https://bitwarden.com/pricing/
  - `c0d7be671cb58005` | Bitwarden (bitwarden.com) - Teams | `USD 4.0` | 质保=`-` | https://bitwarden.com/pricing/
- **源头背景说明**：开源密码管理器官方个人与团队付费方案。

### `boundlessplr` — BoundlessPLR (boundlessplr.com)

- **官网**：https://boundlessplr.com | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:29+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`probe_only` | **耗时**：`5961 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:29+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`http_error` — RemoteDisconnected: Remote end closed connection without response
- **处理建议**：更换海外节点或在正常浏览器访问 boundlessplr.com 核实站点实时可用性。
- **源头背景说明**：实测通过当前出口返回 RemoteProtocolError (服务器主动断开连接)。

### `canva` — Canva (canva.com)

- **官网**：https://www.canva.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:24+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`613 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:24+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `cj` — CJ Affiliate (cj.com)

- **官网**：https://www.cj.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:24+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`884 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:24+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.cj.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册 CJ Publisher 并通过广告主审核后，调用 CJ Product Search / Link Search GraphQL API。
- **源头背景说明**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

### `clickbank` — ClickBank (clickbank.com)

- **官网**：https://www.clickbank.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:24+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`768 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:24+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.clickbank.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册 ClickBank 账号并进入 Affiliate Marketplace 查看高佣数字产品与 HopLink。
- **源头背景说明**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

### `codecanyon` — CodeCanyon (codecanyon.net)

- **官网**：https://codecanyon.net/popular_item/by_category?category=php-scripts | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:24+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`871 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:24+00:00` | 最近失败 `-`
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

### `creativemarket` — Creative Market (creativemarket.com)

- **官网**：https://creativemarket.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:25+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`771 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:25+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `dealmirror` — DealMirror (dealmirror.com)

- **官网**：https://dealmirror.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:25+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2324 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:25+00:00` | 最近失败 `-`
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

### `digistore24` — Digistore24 (digistore24.com)

- **官网**：https://www.digistore24.com/en/home | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:25+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3468 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:25+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：USD: 5.1 ~ 1e+06 (2条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 2 条展示条目；
- **真实样本对照（前 3 条）**：
  - `f533abf3d5b3ec39` | Digistore24 (digistore24.com) - $5.1B+ | `USD 5.1` | 质保=`-` | https://www.digistore24.com/
  - `732374517667d9e7` | Digistore24 (digistore24.com) - Join the Top 1% of Digital Entrepreneurs | `USD 1000000.0` | 质保=`-` | https://www.digistore24.com/
- **源头背景说明**：具体商品与 50%~100% 佣金清单主要位于推广后台，官网支持通用提取尝试。

### `envato` — Envato Elements (elements.envato.com)

- **官网**：https://elements.envato.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:25+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2057 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:25+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **6** 条（较上轮 +0），库内活跃 **6** 条
- **价格与币种**：USD: 16.5 ~ 168 (6条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 6 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `61a11437336ed9a5` | Envato Elements - Core | `USD 16.5` | 质保=`-` | https://elements.envato.com/pricing
  - `bd5d0c526b1233c9` | Envato Elements - $16.50 | `USD 16.5` | 质保=`-` | https://elements.envato.com/pricing
  - `869d4fc2662f759a` | Envato Elements - Plus | `USD 39.0` | 质保=`-` | https://elements.envato.com/pricing
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `epidemic` — Epidemic Sound (epidemicsound.com)

- **官网**：https://www.epidemicsound.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:25+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1507 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:25+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 60000 ~ 60000 (1条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `42e7cfe18abe1e76` | Epidemic Sound (epidemicsound.com) - Where does your music come from? | `USD 60000.0` | 质保=`-` | https://www.epidemicsound.com/pricing/
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `fiverr` — Fiverr (fiverr.com)

- **官网**：https://www.fiverr.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:26+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`536 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:26+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`captcha_gate` — HTTP 403 CAPTCHA gate
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `gaoding` — 稿定设计 (gaoding.com)

- **官网**：https://www.gaoding.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:26+00:00` | **状态**：`challenge_blocked` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`497 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:26+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`js_obfuscated_challenge` — Obfuscated JS anti-bot challenge shell
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `gumroad` — Gumroad Discover (gumroad.com)

- **官网**：https://gumroad.com/discover | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:26+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`6231 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:26+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **13** 条（较上轮 +0），库内活跃 **13** 条
- **价格与币种**：EUR: 15 ~ 99 (2条) | USD: 5 ~ 380 (11条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 13 条展示条目；
- **真实样本对照（前 3 条）**：
  - `f3fdb578c94cd169` | Gumroad Discover (gumroad.com) - FC 27 Trading Group | 0 to 10M coins | `EUR 99.0` | 质保=`-` | https://gumroad.com/discover
  - `63fcb0cf430d08b1` | Gumroad Discover (gumroad.com) - No Code Flow [Webflow Components] | `USD 150.0` | 质保=`-` | https://gumroad.com/discover
  - `96a4678be71bdc4f` | Gumroad Discover (gumroad.com) - RED-E Society | `USD 125.0` | 质保=`-` | https://gumroad.com/discover
- **源头背景说明**：Discover 列表由前端动态加载，启用良性 SPA 只读渲染提取公开带价商品。

### `hellorf` — 站酷海洛 (hellorf.com)

- **官网**：https://www.hellorf.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:26+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`795 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:26+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4** 条（较上轮 +0），库内活跃 **4** 条
- **价格与币种**：CNY: 350 ~ 12900 (4条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 4 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `fb112922a4b44966` | 站酷海洛 (hellorf.com) - 新媒体授权 | `CNY 450.0` | 质保=`-` | https://www.hellorf.com/pricing
  - `6bb7829624700238` | 站酷海洛 (hellorf.com) - 标准授权 推荐 | `CNY 350.0` | 质保=`-` | https://www.hellorf.com/pricing
  - `1566261e15655f17` | 站酷海洛 (hellorf.com) - 扩展授权 | `CNY 5900.0` | 质保=`-` | https://www.hellorf.com/pricing
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `idplr` — IDPLR (idplr.com)

- **官网**：https://www.idplr.com | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:26+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3977 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:26+00:00` | 最近失败 `-`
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

### `impact` — Impact.com (impact.com)

- **官网**：https://impact.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:26+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1036 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:26+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://impact.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册 Impact 媒体账号（需填网站/社媒流量载体），审核通过后可在后台开通 Catalog/Products API。
- **源头背景说明**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

### `jvzoo` — JVZoo (jvzoo.com)

- **官网**：https://www.jvzoo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:27+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1903 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:27+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.jvzoo.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册 JVZoo Affiliate 账号并逐款向卖家申请推广审批。
- **源头背景说明**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

### `lizhi` — 数码荔枝 (lizhi.shop)

- **官网**：https://lizhi.shop | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:27+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`34631 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:27+00:00` | 最近失败 `-`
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
- **最近拉取**：`2026-12-03T12:49:27+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`56897 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:27+00:00` | 最近失败 `-`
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

### `partnershare` — PartnerShare (partnershare.net)

- **官网**：https://www.partnershare.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:27+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1016 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:27+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.conversion_token。
- **源头背景说明**：少有支持支付宝结算的国内+出海 SaaS 联盟（含 302.AI/AdsPower/站酷海洛）；完整列表 API 需 conversion_token。

### `partnerstack` — PartnerStack (partnerstack.com)

- **官网**：https://partnerstack.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:27+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`457 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:27+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://partnerstack.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：注册 PartnerStack 推广者账号并完成资料审核后，在 Marketplace 查看各 SaaS 佣金并申请合作。
- **源头背景说明**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

### `plr_me` — PLR.me (plr.me)

- **官网**：https://www.plr.me | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:28+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`9857 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:28+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：海外教练/内容营销 PLR 资源库，按点数计费（支持良性 SPA 渲染读取定价）。
- **源头背景说明**：海外教练/内容营销 PLR 资源库，按点数计费（支持良性 SPA 渲染读取定价）。

### `proton` — Proton (proton.me)

- **官网**：https://proton.me/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:28+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2008 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:28+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5** 条（较上轮 +0），库内活跃 **5** 条
- **价格与币种**：USD: 4.99 ~ 19.99 (5条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 5 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `c8c6ea2abe2beb8a` | Proton (proton.me) - Unlimited | `USD 12.99` | 质保=`-` | https://proton.me/pricing
  - `1c4ff38bfe77c313` | Proton (proton.me) - Duo | `USD 19.99` | 质保=`-` | https://proton.me/pricing
  - `97175497b43a5a71` | Proton (proton.me) - Drive Plus | `USD 4.99` | 质保=`-` | https://proton.me/pricing
- **源头背景说明**：Proton VPN / Mail / Drive / Pass 隐私套件官方订阅，高佣 CPS。

### `resellready` — ResellReady PLR (resellready.co)

- **官网**：https://resellready.co | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:29+00:00` | **状态**：`challenge_blocked` (HTTP `429`) | **方式**：`json_api` | **耗时**：`813 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `2026-12-03T12:17:16+00:00` | 最近失败 `2026-12-03T12:49:29+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **213** 条
- **未产出原因**：`rate_limited` — HTTP 429 Too Many Requests
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：海外 PLR/MRR 数字模板商店，原生支持 Shopify /products.json 全量拉取。

### `setapp` — Setapp (setapp.com)

- **官网**：https://setapp.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1916 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 14.99 ~ 14.99 (1条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `bcbb92618f1a8ec6` | Setapp Membership | `USD 14.99` | 质保=`-` | https://setapp.com/pricing
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `shutterstock` — Shutterstock (shutterstock.com)

- **官网**：https://www.shutterstock.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:30+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`1041 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:30+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`http_403` — HTTP 403 response from https://www.shutterstock.com/pricing
- **处理建议**：需要有效登录 Cookie 或 API 凭证（可在 config.local.json 的 supply.sources.<id> 中配置）。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `stacksocial` — StackSocial (stacksocial.com)

- **官网**：https://www.stacksocial.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`5151 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **85** 条（较上轮 +0），库内活跃 **87** 条
- **价格与币种**：USD: 9.97 ~ 1999.99 (85条)
- **类目**：`ai_subscription`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 StackSocial 首页及 Software/AI 栏目解析 85 款正版特惠/买断商品
- **真实样本对照（前 3 条）**：
  - `microsoft-windows-11-pro-7` | Microsoft Windows 11 Pro | `USD 9.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-windows-11-pro-7
  - `microsoft-office-2024-professional-plus` | Microsoft Office 2024 Professional Plus for Windows: Lifetime License | `USD 39.97` | 质保=`-` | https://www.stacksocial.com/sales/microsoft-office-2024-professional-plus
  - `adguard-family-plan-lifetime-subscription` | AdGuard Family Plan: Lifetime Subscription | `USD 14.97` | 质保=`-` | https://www.stacksocial.com/sales/adguard-family-plan-lifetime-subscription
- **源头背景说明**：欧美正版软件/VPN/AI 工具 1~2 折终身买断官方合作平台，信息差大且带 CPS 联盟。

### `surfshark` — Surfshark VPN (surfshark.com)

- **官网**：https://surfshark.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:30+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`10504 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:30+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：海外高佣 VPN 与隐私安全订阅官方定价。
- **源头背景说明**：海外高佣 VPN 与隐私安全订阅官方定价。

### `systemdigitalstudio` — System Digital Studio (systemdigitalstudio.com)

- **官网**：https://systemdigitalstudio.com | **定位**：`buyout_plr` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:33+00:00` | **状态**：`challenge_blocked` (HTTP `429`) | **方式**：`json_api` | **耗时**：`2332 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `2026-12-03T12:17:18+00:00` | 最近失败 `2026-12-03T12:49:33+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **200** 条
- **未产出原因**：`rate_limited` — HTTP 429 Too Many Requests
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：海外 PLR/MRR 模板商店，原生支持 Shopify /products.json 全量拉取。

### `themeforest` — ThemeForest (themeforest.net)

- **官网**：https://themeforest.net/popular_item/by_category?category=wordpress | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:30+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`698 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:30+00:00` | 最近失败 `-`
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

### `ui8` — UI8 (ui8.net)

- **官网**：https://ui8.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:31+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`348 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:31+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

### `warriorplus` — WarriorPlus (warriorplus.com)

- **官网**：https://warriorplus.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:31+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`probe_only` | **耗时**：`353 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:31+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：注册 WarriorPlus 账号并在 Offers 后台查看佣金与申请推广权限。
- **源头背景说明**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

### `whop` — Whop Marketplace (whop.com)

- **官网**：https://whop.com/discover/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:31+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`17257 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:31+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_public_catalog` — 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **处理建议**：需在 https://whop.com/discover/ 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **源头背景说明**：Marketplace 列表由客户端加载，启用良性 SPA 只读渲染提取公开带价商品。

### `ai302` — 302.AI (302.ai)

- **官网**：https://302.ai/pricing/ | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:31+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`13316 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:31+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **9** 条（较上轮 +0），库内活跃 **9** 条
- **价格与币种**：USD: 0.0712 ~ 0.4 (9条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 9 条展示条目；完整实时后台报价仍需：302.AI 走 PartnerShare 支持现金提现；无 Key 时通过良性 SPA 读公开定价，配 Key 调 /v1/models。
- **真实样本对照（前 3 条）**：
  - `35a5b77692d5e3dd` | 302.AI (302.ai) - sale/claude-fable-5-2 语言大模型 1M 上下文 | `USD 0.17` | 质保=`-` | https://302.ai/pricing/
  - `275875d3fcb3a15f` | 302.AI (302.ai) - sale/kimi-k3.1-pro 语言大模型 1M 上下文 | `USD 0.17` | 质保=`-` | https://302.ai/pricing/
  - `70a76982074da26e` | 302.AI (302.ai) - gemini-4-neon 语言大模型 1M 上下文 | `USD 0.0833` | 质保=`-` | https://302.ai/pricing/
- **源头背景说明**：302.AI 走 PartnerShare 支持现金提现；无 Key 时通过良性 SPA 读公开定价，配 Key 调 /v1/models。

### `aihubmix` — AIHubMix (aihubmix.com)

- **官网**：https://aihubmix.com/models | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:32+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`540 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:32+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **19** 条（较上轮 +0），库内活跃 **19** 条
- **价格与币种**：USD: 0.023 ~ 8 (19条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：已从公开页面抓取 19 条展示条目；完整实时后台报价仍需：公开 /models 页可解析主力模型 $/M 单价；配置 api_key 可拉取全量 /v1/models。
- **真实样本对照（前 3 条）**：
  - `2d58388e731d1bdc` | GLM 5.4 (AIHubMix) | `USD 1.1765` | 质保=`-` | https://aihubmix.com/model/glm-5.4
  - `4885d1d01c005309` | Coding GLM 5.4 (AIHubMix) | `USD 0.12` | 质保=`-` | https://aihubmix.com/model/coding-glm-5.4
  - `42de387a23f4ae7a` | Gemini 4 Neon (AIHubMix) | `USD 3.3` | 质保=`-` | https://aihubmix.com/model/gemini-4-neon
- **源头背景说明**：公开 /models 页可解析主力模型 $/M 单价；配置 api_key 可拉取全量 /v1/models。

### `aliyun_bailian` — 阿里云百炼 (bailian.console.aliyun.com)

- **官网**：https://www.aliyun.com/product/bailian | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:33+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`23378 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:33+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4** 条（较上轮 +0），库内活跃 **4** 条
- **价格与币种**：CNY: 38 ~ 200 (4条)
- **类目**：`cps_promo`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 4 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `f91a84dbafdae149` | 阿里云百炼 (bailian.console.aliyun.com) - 普惠上云 | `CNY 38.0` | 质保=`-` | https://www.aliyun.com/product/bailian
  - `8629384b1ea8ba05` | 阿里云百炼 (bailian.console.aliyun.com) - 免费试用 | `CNY 200.0` | 质保=`-` | https://www.aliyun.com/product/bailian
  - `5f5a064eca5602a0` | 阿里云百炼 (bailian.console.aliyun.com) - AI 特惠 | `CNY 39.0` | 质保=`-` | https://www.aliyun.com/product/bailian
- **源头背景说明**：国内最稳合规 CPS（云大使最高 35%~45% 现金提现）；官网控制台动态渲染定价。

### `api2d` — API2D (api2d.com)

- **官网**：https://api2d.com | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:33+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`23419 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:33+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://api2d.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：前端为 SPA 壳；支持良性 SPA 读取公开价格，或配 ForwardKey 调用 /v1/models。
- **源头背景说明**：前端为 SPA 壳；支持良性 SPA 读取公开价格，或配 ForwardKey 调用 /v1/models。

### `apify` — Apify (apify.com)

- **官网**：https://apify.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:34+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1358 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:34+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 0.6 ~ 5 (3条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `b0f1f6c5122e63fd` | Apify (apify.com) - Be flexible with add-ons | `USD 5.0` | 质保=`-` | https://apify.com/pricing
  - `892341ccc049442b` | Apify (apify.com) - Concurrent runs | `USD 5.0` | 质保=`-` | https://apify.com/pricing
  - `4ddecd9be1b467f9` | Apify (apify.com) - Datacenter proxy | `USD 0.6` | 质保=`-` | https://apify.com/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（20%~30% 终身 CPS）。

### `baidu_cloud` — 百度智能云千帆 (cloud.baidu.com)

- **官网**：https://cloud.baidu.com/product/wenxinworkshop | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:36+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`14441 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **15** 条（较上轮 +0），库内活跃 **15** 条
- **价格与币种**：CNY: 0.7 ~ 299.9 (15条)
- **类目**：`cps_promo`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 15 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `dfd9c697b01ef28a` | 百度智能云千帆 (cloud.baidu.com) - 高效价比的模型服务 | `CNY 1.0` | 质保=`-` | https://cloud.baidu.com/product/qianfan.html
  - `9396503d84473d21` | 百度智能云千帆 (cloud.baidu.com) - ERNIE-5.5-Flash-Preview | `CNY 1.0` | 质保=`-` | https://cloud.baidu.com/product/qianfan.html
  - `3d04133558ca4456` | 百度智能云千帆 (cloud.baidu.com) - ERNIE-Light-DT-1.0 | `CNY 8.0` | 质保=`-` | https://cloud.baidu.com/product/qianfan.html
- **源头背景说明**：百度智能云 CPS 推广返佣 25%~35%；模型计量报价。

### `closeai` — CloseAI (closeai-asia.com)

- **官网**：https://www.closeai-asia.com | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:37+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`22769 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:37+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.closeai-asia.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：企业级 AI 中转；支持官网 SPA 读取公开报价，或配 api_key 调 /v1/models。
- **源头背景说明**：企业级 AI 中转；支持官网 SPA 读取公开报价，或配 api_key 调 /v1/models。

### `coze` — 扣子 Coze (coze.cn)

- **官网**：https://www.coze.cn | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:38+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`26180 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:38+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：支持封装智能体/插件收费；启用良性 SPA 读取官方公开计费方案。
- **源头背景说明**：支持封装智能体/插件收费；启用良性 SPA 读取官方公开计费方案。

### `deepinfra` — DeepInfra (deepinfra.com)

- **官网**：https://deepinfra.com/models | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:41+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1751 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:41+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **407** 条（较上轮 +0），库内活跃 **407** 条
- **价格与币种**：USD: 0.0002 ~ 120 (407条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 DeepInfra /models/list 完整拉取 407 个付费模型多模态单价
- **真实样本对照（前 3 条）**：
  - `ByteDance/Seedance-2.5` | ByteDance/Seedance-2.5 (DeepInfra) | `USD 7.36` | 质保=`-` | https://deepinfra.com/ByteDance/Seedance-2.5
  - `Qwen/Qwen2-7B-Instruct` | Qwen/Qwen2-7B-Instruct (DeepInfra) | `USD 0.055` | 质保=`-` | https://deepinfra.com/Qwen/Qwen2-7B-Instruct
  - `sentence-transformers/paraphrase-MiniLM-L6-v2` | sentence-transformers/paraphrase-MiniLM-L6-v2 (DeepInfra) | `USD 0.005` | 质保=`-` | https://deepinfra.com/sentence-transformers/paraphrase-MiniLM-L6-v2
- **源头背景说明**：全球低价开源大模型（Qwen/DeepSeek/Llama/FLUX/Whisper）推理 API，/models/list 公开全量单价与规格。

### `deepseek_api` — DeepSeek 官方开放平台 (api-docs.deepseek.com)

- **官网**：https://api-docs.deepseek.com/quick_start/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:42+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1273 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:42+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **9** 条（较上轮 +0），库内活跃 **9** 条
- **价格与币种**：USD: 0.003 ~ 0.75 (9条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 9 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `301f59eda70d104e` | DeepSeek 官方开放平台 (api-docs.deepseek.com) - PRICING (2) | `USD 0.003` | 质保=`-` | https://api-docs.deepseek.com/quick_start/pricing/
  - `53fba77eee444700` | DeepSeek 官方开放平台 (api-docs.deepseek.com) - PEAK | `USD 0.006` | 质保=`-` | https://api-docs.deepseek.com/quick_start/pricing/
  - `d815598714574b08` | DeepSeek 官方开放平台 (api-docs.deepseek.com) - 1M INPUT TOKENS (CACHE MISS) | `USD 0.15` | 质保=`-` | https://api-docs.deepseek.com/quick_start/pricing/
- **源头背景说明**：DeepSeek 官方 API 阶梯计价表（全网大模型底价标杆）。

### `descript` — Descript (descript.com)

- **官网**：https://www.descript.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:44+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2603 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:44+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 16 ~ 50 (3条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `95bb29fe6930a06f` | Descript (descript.com) - Hobbyist | `USD 16.0` | 质保=`-` | https://www.descript.com/pricing
  - `8e4678bc770e7f48` | Descript (descript.com) - Creator | `USD 24.0` | 质保=`-` | https://www.descript.com/pricing
  - `cfcf1ee55ffee56e` | Descript (descript.com) - Business | `USD 50.0` | 质保=`-` | https://www.descript.com/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（音视频剪辑 AI）。

### `dify` — Dify (dify.ai)

- **官网**：https://dify.ai/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:45+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`18949 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:45+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：USD: 590 ~ 1590 (2条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `d93d4f52cdb0833e` | Dify (dify.ai) - Professional | `USD 590.0` | 质保=`-` | https://dify.ai/zh/pricing
  - `1d8d24ebd261a8d5` | Dify (dify.ai) - Team | `USD 1590.0` | 质保=`-` | https://dify.ai/zh/pricing
- **源头背景说明**：开源 LLMOps 平台云版本公开 SaaS 套餐价。

### `dmxapi` — DMXAPI (dmxapi.cn)

- **官网**：https://www.dmxapi.cn | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:49:46+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`27178 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:46+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.dmxapi.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：实测 /api/pricing 返回 403；需配置 api_key 调用 /v1/models 或通过官网 SPA 读取公开价。
- **源头背景说明**：实测 /api/pricing 返回 403；需配置 api_key 调用 /v1/models 或通过官网 SPA 读取公开价。

### `elevenlabs` — ElevenLabs (elevenlabs.io)

- **官网**：https://elevenlabs.io/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:48+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1457 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:48+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5** 条（较上轮 +0），库内活跃 **5** 条
- **价格与币种**：USD: 1 ~ 990 (5条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 5 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `b3ed688b6546dcd1` | ElevenLabs (elevenlabs.io) - Starter | `USD 1.0` | 质保=`-` | https://elevenlabs.io/pricing
  - `0b22534cc70b7164` | ElevenLabs (elevenlabs.io) - Creator | `USD 11.0` | 质保=`-` | https://elevenlabs.io/pricing
  - `bf67dc4306ec175d` | ElevenLabs (elevenlabs.io) - Pro | `USD 99.0` | 质保=`-` | https://elevenlabs.io/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（22% 循环 CPS）。

### `fal_ai` — fal.ai (fal.ai)

- **官网**：https://fal.ai/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:50+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1893 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:50+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 1.89 ~ 1.89 (1条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `763c9437946845d5` | fal | `USD 1.89` | 质保=`-` | https://fal.ai/
- **源头背景说明**：Flux / 视频生成多模态实时推理 API 平台。

### `fireworks_ai` — Fireworks AI (fireworks.ai)

- **官网**：https://fireworks.ai/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:50+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1691 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:50+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5** 条（较上轮 +0），库内活跃 **5** 条
- **价格与币种**：USD: 0.05 ~ 10 (5条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 5 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `7d622ca673837b6c` | Fireworks AI (fireworks.ai) - Deploy on your terms. | `USD 0.05` | 质保=`-` | https://fireworks.ai/pricing
  - `cc94f77cab02ce5c` | Fireworks AI (fireworks.ai) - Serverless Training API | `USD 8.0` | 质保=`-` | https://fireworks.ai/pricing
  - `e4bcde28154bae63` | Fireworks AI (fireworks.ai) - GPU rates | `USD 0.134` | 质保=`-` | https://fireworks.ai/pricing
- **源头背景说明**：Fireworks AI 高性价比无服务器 LLM 与微调模型官方定价。

### `framer` — Framer (framer.com)

- **官网**：https://www.framer.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:52+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2572 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:52+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：USD: 10 ~ 30 (2条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `9737a1b49f6abd7e` | Framer (framer.com) - Basic | `USD 10.0` | 质保=`-` | https://www.framer.com/pricing
  - `185d998bd06ac54b` | Framer (framer.com) - Pro | `USD 30.0` | 质保=`-` | https://www.framer.com/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（最高 50% CPS）。

### `gamma` — Gamma (gamma.app)

- **官网**：https://gamma.app/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:53+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`1046 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:53+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：海外高佣 AI SaaS 官网定价（AI PPT 生成）。

### `gamsgo` — GamsGo (gamsgo.com)

- **官网**：https://www.gamsgo.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:54+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`1293 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `2026-12-03T12:17:47+00:00` | 最近失败 `2026-12-03T12:49:54+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **40** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：全球头部 AI 与流媒体合租平台（直连可正常返回 Nuxt SSR，代理节点易触发 Cloudflare 403）。

### `goingbus` — 环球巴士 (goingbus.com)

- **官网**：https://cn.goingbus.com | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:54+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`36432 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:54+00:00` | 最近失败 `-`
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

### `gpushare` — 恒源云 (gpushare.com)

- **官网**：https://www.gpushare.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:54+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`33938 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:49:54+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。
- **源头背景说明**：国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。

### `groq` — Groq Cloud (groq.com)

- **官网**：https://groq.com/pricing/ | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:56+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2018 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:56+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 1 ~ 1 (1条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `e033203dda4fb080` | Groq Cloud (groq.com) - Fast | `USD 1.0` | 质保=`-` | https://groq.com/
- **源头背景说明**：Groq LPU 超高速 LLM 推理官方每百万 Token 定价基准。

### `happyapi` — Happy API (happyapi.org)

- **官网**：https://happyapi.org | **定位**：`resale_api` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:56+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`12499 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:56+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **343** 条（较上轮 +0），库内活跃 **343** 条
- **价格与币种**：CNY: 0.005 ~ 15 (343条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已结合充值系数 ¥0.2/$1 拉取 HappyAPI 343 个模型真实人民币调用价
- **真实样本对照（前 3 条）**：
  - `gpt-5.6-sol-high` | gpt-5.6-sol-high (HappyAPI) | `CNY 1.0` | 质保=`-` | https://happyapi.org/pricing
  - `gpt-5.6-sol-medium` | gpt-5.6-sol-medium (HappyAPI) | `CNY 1.0` | 质保=`-` | https://happyapi.org/pricing
  - `gpt-5.6-sol-ultra` | gpt-5.6-sol-ultra (HappyAPI) | `CNY 1.0` | 质保=`-` | https://happyapi.org/pricing
- **源头背景说明**：站龄 817 天老牌 AI API 中转站，兼容 OpenAI 接口；须小额充测稳定性后再规模调用。

### `heygen` — HeyGen (heygen.com)

- **官网**：https://www.heygen.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`573 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：USD: 29 ~ 149 (2条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `13a5609c07c16841` | HeyGen - Creator | `USD 29.0` | 质保=`-` | https://www.heygen.com/pricing
  - `1c4bae9a34a0a037` | HeyGen - Business | `USD 149.0` | 质保=`-` | https://www.heygen.com/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（需 5K+ 原创视频号审）。

### `invideo` — InVideo AI (invideo.io)

- **官网**：https://invideo.io/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:49:59+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3019 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:49:59+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5** 条（较上轮 +0），库内活跃 **5** 条
- **价格与币种**：USD: 10 ~ 10000 (5条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 5 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `9c3cf54e5ffeb97f` | InVideo AI (invideo.io) - Starter | `USD 20.0` | 质保=`-` | https://invideo.io/pricing/
  - `b651a8bd9215a0ed` | InVideo AI (invideo.io) - Plus | `USD 60.0` | 质保=`-` | https://invideo.io/pricing/
  - `0fe7fe74d32e5bec` | InVideo AI (invideo.io) - Max | `USD 10000.0` | 质保=`-` | https://invideo.io/pricing/
- **源头背景说明**：海外高佣 AI SaaS 官网定价（最高 50% CPS）。

### `liblib` — LiblibAI 哩布 (liblib.art)

- **官网**：https://www.liblib.art | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:00+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`12155 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:00+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。
- **源头背景说明**：国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。

### `lovable` — Lovable (lovable.dev)

- **官网**：https://lovable.dev/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:02+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`950 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:02+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：USD: 25 ~ 50 (2条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `f8c22805da8d86ae` | Lovable (lovable.dev) - Pro | `USD 25.0` | 质保=`-` | https://lovable.dev/pricing
  - `e0a59c3f55fef1a2` | Lovable (lovable.dev) - Business | `USD 50.0` | 质保=`-` | https://lovable.dev/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（$100/单 CPA）。

### `monica` — Monica AI (monica.im)

- **官网**：https://monica.im/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:02+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`17111 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `1` 次 | 上次成功 `2026-12-03T12:45:17+00:00` | 最近失败 `2026-12-03T12:50:02+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 -1），库内活跃 **1** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：海外高佣 AI SaaS 官网定价（境外访问 AI 助手）。
- **源头背景说明**：海外高佣 AI SaaS 官网定价（境外访问 AI 助手）。

### `n8n` — n8n (n8n.io)

- **官网**：https://n8n.io/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:03+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`669 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:03+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：EUR: 20 ~ 667 (3条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `4b850eb9e39aa21e` | n8n (n8n.io) - Starter | `EUR 20.0` | 质保=`-` | https://n8n.io/pricing/
  - `e2492c9f1c1728b1` | n8n (n8n.io) - Pro | `EUR 50.0` | 质保=`-` | https://n8n.io/pricing/
  - `43e6f4c46cc2c7e9` | n8n (n8n.io) - Business | `EUR 667.0` | 质保=`-` | https://n8n.io/pricing/
- **源头背景说明**：海外高佣 AI SaaS 官网定价（30% 循环 CPS）。

### `naifei` — 奈飞小铺 (naifei.net)

- **官网**：https://naifei.net | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:03+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`12214 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:03+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_public_catalog` — 站点可达（HTTP 200，https://naifei.net），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **处理建议**：在 naifei.net 获取其实际发卡下单落地页 URL 或注册联盟推广后台。
- **源头背景说明**：主域 naifei.net 实测为 WordPress 导购博客站点，真实 SKU 价格托管于独立商城跳转页；暂不混入博客文章。

### `nf_video` — 银河录像局 (nf.video)

- **官网**：https://nf.video | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:04+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`16654 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:04+00:00` | 最近失败 `-`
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

### `openrouter` — OpenRouter (openrouter.ai)

- **官网**：https://openrouter.ai/models | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:04+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`537 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:04+00:00` | 最近失败 `-`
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

### `opus` — OpusClip (opus.pro)

- **官网**：https://www.opus.pro/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:04+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1489 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:04+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：USD: 15 ~ 29 (2条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `dd1205ce53e87b26` | OpusClip (opus.pro) - Starter | `USD 15.0` | 质保=`-` | https://www.opus.pro/pricing
  - `ff794de704177fcc` | OpusClip (opus.pro) - Pro | `USD 29.0` | 质保=`-` | https://www.opus.pro/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（短视频切片 AI）。

### `replicate` — Replicate (replicate.com)

- **官网**：https://replicate.com/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:06+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1437 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:06+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **18** 条（较上轮 +0），库内活跃 **18** 条
- **价格与币种**：USD: 0.0001 ~ 0.0122 (18条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 18 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `cf6cbd55b7aebff3` | Replicate (replicate.com) - CPU cpu | `USD 0.0001` | 质保=`-` | https://replicate.com/pricing
  - `792f7dece8855f20` | Replicate (replicate.com) - Nvidia A100 (80GB) GPU gpu-a100-large | `USD 0.0014` | 质保=`-` | https://replicate.com/pricing
  - `abdbdde989608637` | Replicate (replicate.com) - 2x Nvidia A100 (80GB) GPU gpu-a100-large-2x | `USD 0.0028` | 质保=`-` | https://replicate.com/pricing
- **源头背景说明**：开源生图/视频/音频模型按算力秒计费平台。

### `runninghub` — RunningHub AI (runninghub.ai)

- **官网**：https://www.runninghub.ai | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:07+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`20021 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:07+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 0.016 ~ 0.016 (1条)
- **类目**：`api_tool`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `66147e60e2d5d2b9` | RunningHub AI (runninghub.ai) - 黑五创作狂欢季！ Seedance 2.5 Flash低至 $0.016/秒 | `USD 0.016` | 质保=`-` | https://www.runninghub.ai/zh-cn
- **源头背景说明**：ComfyUI 工作流按次运行，返佣主要为站内 RH 算力币；API 需开发者密钥。

### `runpod` — RunPod GPU 云 (runpod.io)

- **官网**：https://www.runpod.io | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:09+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`632 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:09+00:00` | 最近失败 `-`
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

### `runwayml` — Runway (runwayml.com)

- **官网**：https://runwayml.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:09+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1725 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:09+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 15 ~ 95 (3条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `ac5604ebc19d23b4` | Runway Standard | `USD 15.0` | 质保=`-` | https://runway.com/pricing
  - `a953aff051d7ac49` | Runway Pro | `USD 35.0` | 质保=`-` | https://runway.com/pricing
  - `1c1cae7369c77f55` | Runway Max | `USD 95.0` | 质保=`-` | https://runway.com/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（AI 视频生成）。

### `salad` — SaladCloud (salad.com)

- **官网**：https://salad.com/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:11+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2011 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:11+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **28** 条（较上轮 +0），库内活跃 **28** 条
- **价格与币种**：USD: 0.006 ~ 0.25 (28条)
- **类目**：`gpu_compute`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 28 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `cbccc108f8e5699d` | SaladCloud - RTX 5090 (32 GB) | `USD 0.25` | 质保=`-` | https://salad.com/pricing
  - `924d8dbc396041ab` | SaladCloud - RTX 4090 (24 GB) | `USD 0.16` | 质保=`-` | https://salad.com/pricing
  - `d37e90a20cc4cb77` | SaladCloud - RTX 5080 (16 GB) | `USD 0.15` | 质保=`-` | https://salad.com/pricing
- **源头背景说明**：全球分布式消费级 GPU 算力云，直采按档位小时单价。

### `shadeform` — Shadeform (shadeform.ai)

- **官网**：https://www.shadeform.ai | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:12+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1215 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:12+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **284** 条（较上轮 +0），库内活跃 **284** 条
- **价格与币种**：USD: 0.12 ~ 102.93 (284条)
- **类目**：`gpu_compute`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Shadeform /v1/instances/types 拉取 284 款多云 GPU 实例小时价
- **真实样本对照（前 3 条）**：
  - `imwt:A6000x8` | 8x A6000 48GB - imwt | `USD 4.24` | 质保=`-` | https://www.shadeform.ai
  - `imwt:A6000` | 1x A6000 48GB - imwt | `USD 0.53` | 质保=`-` | https://www.shadeform.ai
  - `massedcompute:A6000x8` | 8x A6000 48GB - massedcompute | `USD 4.24` | 质保=`-` | https://www.shadeform.ai
- **源头背景说明**：多云 GPU 算力聚合比价，hourly_price 原生以美分/小时计价（需 /100 折算美元）。

### `sider` — Sider AI (sider.ai)

- **官网**：https://sider.ai/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:14+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`300 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:14+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：海外高佣 AI SaaS 官网定价（浏览器侧边栏 AI）。

### `siliconflow` — 硅基流动 (siliconflow.cn)

- **官网**：https://siliconflow.cn/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:13+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`16507 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:13+00:00` | 最近失败 `-`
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

### `spliiit` — Spliiit (spliiit.com)

- **官网**：https://www.spliiit.com/en | **定位**：`cps_affiliate` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:14+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`570 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:14+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：EUR: 3.62 ~ 3.62 (1条)
- **类目**：`streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `738aa6fcbb3bda7b` | Spliiit (spliiit.com) - More than 100 shareable subscriptions | `EUR 3.62` | 质保=`-` | https://www.spliiit.com/en
- **源头背景说明**：欧洲大型订阅合租拼车平台（覆盖影音/软件/AI 家庭车位），启用良性 SPA 读取公开价格。

### `suno` — Suno AI (suno.com)

- **官网**：https://suno.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:14+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2117 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:14+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 10 ~ 120 (3条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `fe026134d9f8b47d` | Suno AI (suno.com) - Pro | `USD 10.0` | 质保=`-` | https://suno.com/pricing
  - `9f2c2dfff0b72f91` | Suno AI (suno.com) - Premier | `USD 30.0` | 质保=`-` | https://suno.com/pricing
  - `215d8916919a0ccd` | Suno AI (suno.com) - Platinum | `USD 120.0` | 质保=`-` | https://suno.com/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（AI 音乐订阅）。

### `synthesia` — Synthesia (synthesia.io)

- **官网**：https://www.synthesia.io/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:14+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`21426 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:14+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：海外高佣 AI SaaS 官网定价（海外数字人视频）。
- **源头背景说明**：海外高佣 AI SaaS 官网定价（海外数字人视频）。

### `tensorart` — Tensor.Art (tensor.art)

- **官网**：https://tensor.art | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:17+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`1402 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:17+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：海外模型与在线生图算力平台（受 Cloudflare 拦截）。

### `together_ai` — Together AI (together.ai)

- **官网**：https://www.together.ai/pricing | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:16+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1016 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:16+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **97** 条（较上轮 +0），库内活跃 **97** 条
- **价格与币种**：USD: 0.0015 ~ 65 (97条)
- **类目**：`ai_api`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 97 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `1ecb48531e979624` | GLM-5.3 (Together AI) | `USD 1.4` | 质保=`-` | https://www.together.ai/models/glm-5-3
  - `f65fec051d8e9f9d` | DeepSeek V4.1 Flash 1017 (Together AI) | `USD 0.3` | 质保=`-` | https://www.together.ai/models/deepseek-v4-1-flash-1017
  - `55f50881dbfa2679` | Kimi K3.1 Pro (Together AI) | `USD 2.0` | 质保=`-` | https://www.together.ai/models/kimi-k3-1-pro
- **源头背景说明**：海外主流开源模型推理与微调低价 API，直采 160+ 模型每百万 Token 单价。

### `vast_ai` — Vast.ai GPU 算力市场 (vast.ai)

- **官网**：https://vast.ai | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:17+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3198 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:17+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **38** 条（较上轮 -1），库内活跃 **38** 条
- **价格与币种**：USD: 0.0801 ~ 6.9356 (38条)
- **类目**：`gpu_compute`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 64 条实时算力节点聚合为 38 种 GPU 规格报价
- **真实样本对照（前 3 条）**：
  - `d55038a236c9e8f0` | Vast.ai 1x A100 PCIE | `USD 0.2681` | 质保=`-` | https://cloud.vast.ai/
  - `ffda75e7a6a42544` | Vast.ai 1x GB10 | `USD 0.3022` | 质保=`-` | https://cloud.vast.ai/
  - `538d9b45948fa08f` | Vast.ai 1x H100 NVL | `USD 2.4741` | 质保=`-` | https://cloud.vast.ai/
- **源头背景说明**：被推荐人消费 3% 现金返佣；公开 /api/v0/bundles/ 实时返回 GPU 型号、显存、每小时美元价格。

### `vercel` — Vercel (vercel.com)

- **官网**：https://vercel.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:17+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`16958 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:17+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：海外高佣 AI SaaS 官网定价（前端部署云）。
- **源头背景说明**：海外高佣 AI SaaS 官网定价（前端部署云）。

### `volcengine` — 火山引擎方舟 (volcengine.com)

- **官网**：https://www.volcengine.com/product/ark | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:19+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`23390 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:19+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：CNY: 9.9 ~ 9.9 (2条)
- **类目**：`cps_promo`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `e9cdee6310efa8c0` | 火山引擎方舟 (volcengine.com) - 最新动态 | `CNY 9.9` | 质保=`-` | https://www.volcengine.com/product/ark
  - `214a49c52d1eda6b` | 火山引擎方舟 (volcengine.com) - 一站式大模型服务平台 | `CNY 9.9` | 质保=`-` | https://www.volcengine.com/product/ark
- **源头背景说明**：豆包大模型与即梦底座；可走 cakegrowth.cn 或官方 BD CPS。

### `webflow` — Webflow (webflow.com)

- **官网**：https://webflow.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:20+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2534 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:20+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **19** 条（较上轮 +0），库内活跃 **19** 条
- **价格与币种**：USD: 2 ~ 2500 (19条)
- **类目**：`ai_subscription`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 19 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `15abedb7a38c28c7` | Webflow (webflow.com) - Starter | `USD 15.0` | 质保=`-` | https://webflow.com/pricing
  - `233434d0f757229c` | Webflow (webflow.com) - Basic | `USD 15.0` | 质保=`-` | https://webflow.com/pricing
  - `9bdd02b35fb7ad58` | Webflow (webflow.com) - Premium | `USD 25.0` | 质保=`-` | https://webflow.com/pricing
- **源头背景说明**：海外高佣 AI SaaS 官网定价（最高 50% CPS）。

### `adspower` — AdsPower (adspower.net)

- **官网**：https://www.adspower.net/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:20+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1364 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:20+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 1 ~ 10 (3条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `aef62920ebb55893` | AdsPower (adspower.net) - 专业版 | `USD 1.0` | 质保=`-` | https://www.adspower.net/pricing
  - `f46cdfee5c391df2` | AdsPower (adspower.net) - 成员价格 | `USD 1.0` | 质保=`-` | https://www.adspower.net/pricing
  - `a9b4d655a4f2e077` | AdsPower (adspower.net) - 商业版 | `USD 10.0` | 质保=`-` | https://www.adspower.net/pricing
- **源头背景说明**：最高 30% 循环分成。

### `airalo` — Airalo eSIM (airalo.com)

- **官网**：https://www.airalo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:22+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`4628 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:22+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **120** 条（较上轮 +0），库内活跃 **132** 条
- **价格与币种**：USD: 4 ~ 69 (120条)
- **类目**：`esim_travel`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Airalo /api/v2/countries 抓取 15 个热门国家/地区共 120 个 eSIM 套餐
- **真实样本对照（前 3 条）**：
  - `22940` | Airalo 韩国 eSIM - 2 GB - 15 天 | `USD 7.0` | 质保=`-` | https://www.airalo.com/south-korea-esim
  - `22942` | Airalo 韩国 eSIM - 1 GB - 7 天 | `USD 4.0` | 质保=`-` | https://www.airalo.com/south-korea-esim
  - `22944` | Airalo 韩国 eSIM - 3 GB - 30 天 | `USD 9.0` | 质保=`-` | https://www.airalo.com/south-korea-esim
- **源头背景说明**：全球主流旅游 eSIM（10% CPS）；官方 /api/v2/countries 免鉴权直接返回各地套餐价与流量。

### `aliyun` — 阿里云 (aliyun.com)

- **官网**：https://www.aliyun.com/product/ecs | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:22+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`22506 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:22+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4** 条（较上轮 +0），库内活跃 **4** 条
- **价格与币种**：CNY: 38 ~ 200 (4条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 4 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `ce78ad5f84fa5fa9` | 阿里云 (aliyun.com) - 普惠上云 | `CNY 38.0` | 质保=`-` | https://www.aliyun.com/product/ecs
  - `099ba8bd23232e74` | 阿里云 (aliyun.com) - 免费试用 | `CNY 200.0` | 质保=`-` | https://www.aliyun.com/product/ecs
  - `e36b2010e5082f7c` | 阿里云 (aliyun.com) - AI 特惠 | `CNY 39.0` | 质保=`-` | https://www.aliyun.com/product/ecs
- **源头背景说明**：云大使最高 35%~45% 现金。

### `bandwagonhost` — 搬瓦工 BandwagonHost (bwh81.net)

- **官网**：https://bwh81.net/cart.php | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:24+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1943 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:24+00:00` | 最近失败 `-`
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

### `bitbrowser` — 比特浏览器 (bitbrowser.cn)

- **官网**：https://www.bitbrowser.cn/price | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:26+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`725 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:26+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：CNY: 50 ~ 50 (1条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `14a4e294fbe35ec0` | 比特浏览器 (bitbrowser.cn) - 常见问题 | `CNY 50.0` | 质保=`-` | https://www.bitbrowser.cn/price
- **源头背景说明**：永久分成（价格由前端动态渲染）。

### `brightdata` — Bright Data (brightdata.com)

- **官网**：https://brightdata.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:26+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`23421 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:26+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：企业级数据采集代理。
- **源头背景说明**：企业级数据采集代理。

### `bunny_net` — Bunny.net (bunny.net)

- **官网**：https://bunny.net/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:27+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`477 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:27+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 0.005 ~ 1 (3条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `ba739a2ad089d1ea` | Bunny.net (bunny.net) - Standard network 119 PoPs | `USD 0.01` | 质保=`-` | https://bunny.net/pricing/
  - `9c0993274754932d` | Bunny.net (bunny.net) - Volume network 10 PoPs | `USD 0.005` | 质保=`-` | https://bunny.net/pricing/
  - `51945cefc9ed23bd` | Bunny.net (bunny.net) - $1 Monthly Minimum | `USD 1.0` | 质保=`-` | https://bunny.net/pricing/
- **源头背景说明**：CDN 与对象存储按量付费。

### `cloudcone` — CloudCone (cloudcone.com)

- **官网**：https://cloudcone.com/vps/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:27+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2678 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:27+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **6** 条（较上轮 +0），库内活跃 **6** 条
- **价格与币种**：USD: 1 ~ 6 (6条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 6 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `84a2fd841e7e3263` | CloudCone (cloudcone.com) - SSD VPS 1 | `USD 1.0` | 质保=`-` | https://cloudcone.com/vps/
  - `2e26caf9501e5526` | CloudCone (cloudcone.com) - SSD VPS 2 | `USD 2.0` | 质保=`-` | https://cloudcone.com/vps/
  - `c2cf76127d1c4034` | CloudCone (cloudcone.com) - SSD VPS 3 | `USD 3.0` | 质保=`-` | https://cloudcone.com/vps/
- **源头背景说明**：低价海外 KVM VPS。

### `contabo` — Contabo (contabo.com)

- **官网**：https://contabo.com/en/vps/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:28+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`400 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:28+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：高性价比大盘鸡（实测受 Cloudflare 拦截）。

### `decodo` — Decodo 原Smartproxy (decodo.com)

- **官网**：https://decodo.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:28+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2965 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:28+00:00` | 最近失败 `-`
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

### `digitalocean` — DigitalOcean (digitalocean.com)

- **官网**：https://www.digitalocean.com/pricing/droplets | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:28+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2487 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:28+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **11** 条（较上轮 +0），库内活跃 **11** 条
- **价格与币种**：USD: 0.00595 ~ 0.36 (11条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 11 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `01d75894b0d68fc8` | DigitalOcean (digitalocean.com) - Droplets | `USD 0.01` | 质保=`-` | https://www.digitalocean.com/pricing/droplets
  - `bc062a9e0fe6e0ed` | DigitalOcean (digitalocean.com) - Basic Droplets | `USD 0.00595` | 质保=`-` | https://www.digitalocean.com/pricing/droplets
  - `2972af43e54612d1` | DigitalOcean (digitalocean.com) - CPU-Optimized Droplets | `USD 0.0625` | 质保=`-` | https://www.digitalocean.com/pricing/droplets
- **源头背景说明**：全球开发者主流 VPS 云（$200/$25 CPS 与官方定价参考）。

### `dmit` — DMIT (dmit.io)

- **官网**：https://www.dmit.io/pages/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:31+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`919 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:31+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：高端 CN2 GIA VPS（实测受 Cloudflare 拦截）。

### `dolphin_anty` — Dolphin{anty} (dolphin-anty.com)

- **官网**：https://dolphin-anty.com/en/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:30+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3735 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:30+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 10 ~ 159 (3条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `8a387af0f4e10559` | Dolphin{anty} (dolphin-anty.com) - Base | `USD 89.0` | 质保=`-` | https://dolphin-anty.com/tarifs/
  - `d8193a6145d36fcd` | Dolphin{anty} (dolphin-anty.com) - Team | `USD 159.0` | 质保=`-` | https://dolphin-anty.com/tarifs/
  - `6f03b4ae5d1f4733` | Dolphin{anty} (dolphin-anty.com) - Starter | `USD 10.0` | 质保=`-` | https://dolphin-anty.com/tarifs/
- **源头背景说明**：海外指纹浏览器。

### `esimdb` — eSIMDB (esimdb.com)

- **官网**：https://esimdb.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:31+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`18506 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:31+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球上千家 eSIM 套餐实时比价聚合雷达。
- **源头背景说明**：全球上千家 eSIM 套餐实时比价聚合雷达。

### `fivesim` — 5sim 接码 (5sim.net)

- **官网**：https://5sim.net | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:31+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3773 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:31+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2500** 条（较上轮 +0），库内活跃 **2500** 条
- **价格与币种**：USD: 0.0096 ~ 8.5 (2500条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 5sim 全量接口聚合出 33688 条有货通道（币种已核准为 USD），入库前 2500 条
- **真实样本对照（前 3 条）**：
  - `google:england` | 5sim [google] @ england | `USD 0.185` | 质保=`-` | https://5sim.net/free
  - `discord:nigeria` | 5sim [discord] @ nigeria | `USD 0.1538` | 质保=`-` | https://5sim.net/free
  - `twitter:nigeria` | 5sim [twitter] @ nigeria | `USD 0.1316` | 质保=`-` | https://5sim.net/free
- **源头背景说明**：支持全自动买号与收码 API；/v1/guest/prices 返回的 cost 实测单位为 USD（美元）。

### `gogetssl` — GoGetSSL (gogetssl.com)

- **官网**：https://www.gogetssl.com/ssl-certificates/ | **定位**：`resale_api` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:31+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`10756 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:31+00:00` | 最近失败 `2026-12-03T12:18:26+00:00`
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

### `grizzlysms` — GrizzlySMS (grizzlysms.com)

- **官网**：https://grizzlysms.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:31+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3394 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:31+00:00` | 最近失败 `-`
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

### `herosms` — HeroSMS (hero-sms.com)

- **官网**：https://hero-sms.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:50:35+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`probe_only` | **耗时**：`1456 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `2026-12-03T12:18:24+00:00` | 最近失败 `2026-12-03T12:50:35+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **5** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：注册 HeroSMS 账户领取 API Key 并调用标准 action=getPrices/getNumber 接口（已先抓首页公开起价）。
- **源头背景说明**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

### `hetzner` — Hetzner Cloud (hetzner.com)

- **官网**：https://www.hetzner.com/cloud | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:34+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3445 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:34+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：EUR: 5.99 ~ 36.99 (2条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `c5386537cb93cbd7` | Hetzner Cloud (hetzner.com) - Shared | `EUR 5.99` | 质保=`-` | https://www.hetzner.com/cloud/
  - `5db7b68cd0cec6a1` | Hetzner Cloud (hetzner.com) - Dedicated | `EUR 36.99` | 质保=`-` | https://www.hetzner.com/cloud/
- **源头背景说明**：欧洲极高性价比 VPS 与独立服务器官方价格目录。

### `holafly` — Holafly eSIM (esim.holafly.com)

- **官网**：https://esim.holafly.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:34+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`22415 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:34+00:00` | 最近失败 `2026-12-03T12:18:24+00:00`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：EUR: 45.9 ~ 45.9 (2条)
- **类目**：`esim_travel`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `21f3e31e18b0b9fc` | Holafly eSIM (esim.holafly.com) - 出國超過 30 天？ | `EUR 45.9` | 质保=`-` | https://esim.holafly.com/zh/
  - `ceadeea9fadbde6a` | Holafly eSIM (esim.holafly.com) - 月繳與年繳 | `EUR 45.9` | 质保=`-` | https://esim.holafly.com/zh/
- **源头背景说明**：不限流量旅游 eSIM。

### `hongshouzhi` — 红手指 (gc.com.cn)

- **官网**：https://www.gc.com.cn | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:35+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`35678 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:35+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：云手机套餐。
- **源头背景说明**：云手机套餐。

### `hostinger` — Hostinger (hostinger.com)

- **官网**：https://www.hostinger.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:35+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3653 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:35+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 69 ~ 69 (1条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `d0e3b7f831b01af8` | Hostinger (hostinger.com) - Agency Startup | `USD 69.0` | 质保=`-` | https://www.hostinger.com/pricing
- **源头背景说明**：高转化虚拟主机与 VPS。

### `iproyal` — IPRoyal (iproyal.com)

- **官网**：https://iproyal.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:36+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`455 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:36+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测易遇 Cloudflare 403。

### `juicysms` — JuicySMS (juicysms.com)

- **官网**：https://juicysms.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:50:36+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`456 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:36+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：EUR: 0.5 ~ 0.5 (1条)
- **类目**：`sms_verify`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：已从公开页面抓取 1 条展示条目；完整实时后台报价仍需：在 https://juicysms.com 注册充值并配置 api_key 可调全自动 API；已先抽取公开定价供比对。
- **真实样本对照（前 3 条）**：
  - `76935b62902aa18c` | JuicySMS SMS Verification Service | `EUR 0.5` | 质保=`-` | https://juicysms.com
- **源头背景说明**：欧美低价临时实卡接码 API，收不到码不扣费（公开页从 €0.50 起）。

### `ldcloud` — 雷电云手机 (ldcloud.net)

- **官网**：https://www.ldcloud.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:36+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`20540 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:36+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：云手机套餐。
- **源头背景说明**：云手机套餐。

### `linode` — Akamai Linode (linode.com)

- **官网**：https://www.linode.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:37+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1191 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:37+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **45** 条（较上轮 +0），库内活跃 **45** 条
- **价格与币种**：USD: 5 ~ 2816 (45条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：通过 Linode /v4/linode/types 获取 45 款官方云主机实例
- **真实样本对照（前 3 条）**：
  - `g6-nanode-1` | Linode Nanode 1GB (nanode) | `USD 5.0` | 质保=`-` | https://www.linode.com/pricing/
  - `g6-standard-1` | Linode Linode 2GB (standard) | `USD 12.0` | 质保=`-` | https://www.linode.com/pricing/
  - `g6-standard-2` | Linode Linode 4GB (standard) | `USD 24.0` | 质保=`-` | https://www.linode.com/pricing/
- **源头背景说明**：老牌海外 VPS 云主机，/v4/linode/types 免登返回全量实例规格与美元月/小时报价。

### `lunaproxy` — LunaProxy (lunaproxy.com)

- **官网**：https://www.lunaproxy.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:42+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`html_parse` | **耗时**：`3464 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:42+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`connect_error` — URLError: <urlopen error [WinError 10054] 远程主机强迫关闭了一个现有的连接。>
- **处理建议**：检查本地代理/网络连通性或核实目标站点最新可用域名。
- **源头背景说明**：海外住宅代理。

### `mobimatter` — MobiMatter eSIM (mobimatter.com)

- **官网**：https://mobimatter.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:39+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`37691 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:39+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球超低价 eSIM 卡聚合成交市场（含香港/美日欧大流量卡）。
- **源头背景说明**：全球超低价 eSIM 卡聚合成交市场（含香港/美日欧大流量卡）。

### `morelogin` — MoreLogin (morelogin.com)

- **官网**：https://www.morelogin.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:42+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1010 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:42+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **3** 条（较上轮 +0），库内活跃 **3** 条
- **价格与币种**：USD: 0.006 ~ 7 (3条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 3 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `46deefb765d33d2e` | MoreLogin (morelogin.com) - Base -30% | `USD 6.3` | 质保=`-` | https://www.morelogin.com/pricing
  - `559a81a731c4970c` | MoreLogin (morelogin.com) - Pro -30% | `USD 7.0` | 质保=`-` | https://www.morelogin.com/pricing
  - `9c0cfeabb33678d6` | MoreLogin (morelogin.com) - Billing method | `USD 0.006` | 质保=`-` | https://www.morelogin.com/pricing
- **源头背景说明**：跨境指纹浏览器。

### `namecheap` — Namecheap (namecheap.com)

- **官网**：https://www.namecheap.com/domains/registration/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:42+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`386 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:42+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `namesilo` — NameSilo (namesilo.com)

- **官网**：https://www.namesilo.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:43+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`348 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:43+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `onlinesim` — OnlineSim (onlinesim.io)

- **官网**：https://onlinesim.io | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:42+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`4053 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:42+00:00` | 最近失败 `-`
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

### `oxylabs` — Oxylabs (oxylabs.io)

- **官网**：https://oxylabs.io/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:43+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`21106 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:43+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：企业级住宅代理。
- **源头背景说明**：企业级住宅代理。

### `porkbun` — Porkbun 域名 (porkbun.com)

- **官网**：https://porkbun.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:43+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`9111 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:43+00:00` | 最近失败 `-`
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

### `proxy_seller` — Proxy-Seller (proxy-seller.com)

- **官网**：https://proxy-seller.com/pricing/ | **定位**：`resale_api` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:45+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2385 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:45+00:00` | 最近失败 `-`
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

### `qiniu` — 七牛云 (qiniu.com)

- **官网**：https://www.qiniu.com/prices | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:46+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`24910 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:46+00:00` | 最近失败 `2026-12-03T12:46:01+00:00`
- **数量**：本轮抓到 **23** 条（较上轮 +23），库内活跃 **23** 条
- **价格与币种**：CNY: 0.01 ~ 6 (23条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 23 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `8ed11831fa44f5c2` | 七牛云 (qiniu.com) - 存储费用 | `CNY 0.012` | 质保=`-` | https://www.qiniu.com/prices/kodo
  - `e63b584ab76b6493` | 七牛云 (qiniu.com) - 监控和自动化费用 | `CNY 0.175` | 质保=`-` | https://www.qiniu.com/prices/kodo
  - `128b22a41f047c70` | 七牛云 (qiniu.com) - 流量费用 | `CNY 0.26` | 质保=`-` | https://www.qiniu.com/prices/kodo
- **源头背景说明**：25%~35% 免税月结。

### `racknerd` — RackNerd (racknerd.com)

- **官网**：https://www.racknerd.com/BlackFriday/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:48+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`328 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:48+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：15% 循环佣金免审核直开（实测受 Cloudflare 拦截）。

### `rainyun` — 雨云 (rainyun.com)

- **官网**：https://www.rainyun.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:48+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`34755 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `1` 次 | 上次成功 `2026-12-03T12:46:02+00:00` | 最近失败 `2026-12-03T12:50:48+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 -1），库内活跃 **1** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。
- **源头背景说明**：api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。

### `saily` — Saily eSIM (saily.com)

- **官网**：https://saily.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:50+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`496 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:50+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `shopify` — Shopify (shopify.com)

- **官网**：https://www.shopify.com/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:50+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1884 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:50+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **2** 条（较上轮 +0），库内活跃 **2** 条
- **价格与币种**：USD: 48 ~ 220 (2条)
- **类目**：`vps_cloud`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 2 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `f86e39ebd60368fb` | Shopify (shopify.com) - Sidekick, your built-in commerce AI | `USD 48.0` | 质保=`-` | https://www.shopify.com/pricing
  - `0fa9915a2b546351` | Shopify (shopify.com) - AI selling, on by default | `USD 220.0` | 质保=`-` | https://www.shopify.com/pricing
- **源头背景说明**：独立站建站平台高 CPA。

### `sms_man` — SMS-Man (sms-man.com)

- **官网**：https://sms-man.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:50:51+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`probe_only` | **耗时**：`1398 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:51+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：在 SMS-Man 注册获取 token 后调用 /control/get-prices。
- **源头背景说明**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

### `smspva` — SMSPVA (smspva.com)

- **官网**：https://smspva.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:50:51+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2395 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:51+00:00` | 最近失败 `-`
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

### `sunlogin` — 向日葵 (sunlogin.oray.com)

- **官网**：https://sunlogin.oray.com/price | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:52+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`31804 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:52+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：远程控制软件。
- **源头背景说明**：远程控制软件。

### `tencent_cloud` — 腾讯云 (cloud.tencent.com)

- **官网**：https://cloud.tencent.com/product/cvm | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:52+00:00` | **状态**：`challenge_blocked` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`550 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:52+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`js_obfuscated_challenge` — Obfuscated JS anti-bot challenge shell
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：20%~35% CPS。

### `textverified` — TextVerified (textverified.com)

- **官网**：https://www.textverified.com | **定位**：`resale_api` / `isolated_grey` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:50:52+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`981 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:52+00:00` | 最近失败 `-`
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

### `todesk` — ToDesk (todesk.com)

- **官网**：https://www.todesk.com/price.html | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:53+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`34836 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:53+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：远程控制专业版。
- **源头背景说明**：远程控制专业版。

### `tradingview` — TradingView (tradingview.com)

- **官网**：https://www.tradingview.com/pricing/ | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:54+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1193 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:54+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **5** 条（较上轮 +0），库内活跃 **5** 条
- **价格与币种**：USD: 14.95 ~ 239.95 (5条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 5 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `pro` | Essential | `USD 14.95` | 质保=`-` | https://www.tradingview.com/pricing/
  - `pro_realtime` | Plus | `USD 34.95` | 质保=`-` | https://www.tradingview.com/pricing/
  - `pro_premium` | Premium | `USD 69.95` | 质保=`-` | https://www.tradingview.com/pricing/
- **源头背景说明**：$10~$400 CPA。

### `vultr` — Vultr (vultr.com)

- **官网**：https://www.vultr.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:55+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1277 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:55+00:00` | 最近失败 `-`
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

### `webshare` — Webshare (webshare.io)

- **官网**：https://www.webshare.io/pricing | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:56+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1441 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:56+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：USD: 3.5 ~ 3.5 (1条)
- **类目**：`proxy_ip`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `427ae609630ed559` | Webshare Rotating Residential (per GB) | `USD 3.5` | 质保=`-` | https://www.webshare.io/pricing
- **源头背景说明**：首月 50% + 10% 循环周结（提现需 ID KYC）。

### `west_cn` — 西部数码 (west.cn)

- **官网**：https://www.west.cn/services/domain/ | **定位**：`resale_api` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:50:57+00:00` | **状态**：`partial` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`12265 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:57+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：CNY: 19 ~ 19 (1条)
- **类目**：`domain_ssl`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：已从公开页面抓取 1 条展示条目；完整实时后台报价仍需：在西部数码注册实名并开通 API 接口，配置 username 与 api_password 后拉取真实各后缀代理价。
- **真实样本对照（前 3 条）**：
  - `030d22cc2ee132e1` | 西部数码 (west.cn) - 智能推荐 | `CNY 19.0` | 质保=`-` | https://www.west.cn/services/domain/
- **源头背景说明**：域名注册表由前端脚本渲染（启用良性 SPA 提取公开首年价）；完整代理价需调 V2/V3 API。

### `ziniao` — 紫鸟浏览器 (ziniao.com)

- **官网**：https://www.ziniao.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:57+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`14453 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:57+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **1** 条（较上轮 +0），库内活跃 **1** 条
- **价格与币种**：CNY: 76 ~ 76 (1条)
- **类目**：`software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 1 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `695132702017ed1e` | 紫鸟浏览器 (ziniao.com) - 92% 大卖都在用紫鸟 | `CNY 76.0` | 质保=`-` | https://www.ziniao.com
- **源头背景说明**：跨境电商浏览器，首单 ¥30。

### `aliyun_market` — 阿里云云市场 (market.aliyun.com)

- **官网**：https://market.aliyun.com | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:57+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`833 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:50:57+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：仅当需要为工具站采购底层接口时手动启用。
- **源头背景说明**：仅当需要为工具站采购底层接口时手动启用。

### `allkeyshop` — AllKeyShop (allkeyshop.com)

- **官网**：https://www.allkeyshop.com/blog/ | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:50:58+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2509 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:50:58+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **80** 条（较上轮 +0），库内活跃 **80** 条
- **价格与币种**：EUR: 1.89 ~ 63.72 (80条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 80 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `23c980a75898d8ed` | GTA 6 PS5 | `EUR 63.72` | 质保=`-` | https://www.allkeyshop.com/blog/buy-gta-6-ps5-compare-prices/
  - `e1ce8c21926c059c` | Warhammer 40000 Dawn of War IV | `EUR 38.89` | 质保=`-` | https://www.allkeyshop.com/blog/buy-warhammer-40000-dawn-of-war-iv-cd-key-compare-prices/
  - `da638c4000a50cde` | Rayman Legends Retold | `EUR 23.99` | 质保=`-` | https://www.allkeyshop.com/blog/buy-rayman-legends-retold-key-compare-prices/
- **源头背景说明**：全球数字 Key 全网比价聚合雷达。

### `bitrefill` — Bitrefill (bitrefill.com)

- **官网**：https://www.bitrefill.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:01+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`json_api` | **耗时**：`472 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `2026-12-03T12:18:58+00:00` | 最近失败 `2026-12-03T12:51:01+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **203** 条
- **未产出原因**：`cloudflare_challenge` — Header cf-mitigated=challenge
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：全球主流礼品卡与预付卡平台，/api/omni 公开返回结构化商品与面额区间。

### `cheapshark` — CheapShark (cheapshark.com)

- **官网**：https://www.cheapshark.com/browse | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:01+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`765 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:01+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **58** 条（较上轮 +0），库内活跃 **58** 条
- **价格与币种**：USD: 0.99 ~ 20 (58条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：通过 CheapShark /api/1.0/deals 拉取 58 款全网正版折扣游戏 Key
- **真实样本对照（前 3 条）**：
  - `nF9%2FdPXYPajMwowT9vhxtb%2BbzqK%2FsuFSBFt5snmLx24%3D` | Suicide Squad: Kill the Justice League | `USD 3.08` | 质保=`-` | https://www.cheapshark.com/redirect?dealID=nF9%2FdPXYPajMwowT9vhxtb%2BbzqK%2FsuFSBFt5snmLx24%3D
  - `nElHdz4mfGHOefEMRTpTnrjE5pvPoQzCxzW%2BG51Wd1s%3D` | Suicide Squad: Kill the Justice League | `USD 3.5` | 质保=`-` | https://www.cheapshark.com/redirect?dealID=nElHdz4mfGHOefEMRTpTnrjE5pvPoQzCxzW%2BG51Wd1s%3D
  - `2BbgxlaahYJ1j4WADvqNSikr42H%2FB8h8bo%2BNJ5In4Ic%3D` | Suicide Squad: Kill the Justice League | `USD 3.5` | 质保=`-` | https://www.cheapshark.com/redirect?dealID=2BbgxlaahYJ1j4WADvqNSikr42H%2FB8h8bo%2BNJ5In4Ic%3D
- **源头背景说明**：免鉴权 /api/1.0/deals 实时聚合 Steam/GOG/GMG/Humble/Fanatical 等 30+ 商店游戏 Key 史低折扣。

### `codashop` — Codashop (codashop.com)

- **官网**：https://www.codashop.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:02+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`29046 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:02+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：官方直充渠道。
- **源头背景说明**：官方直充渠道。

### `codeswholesale` — CodesWholesale (codeswholesale.com)

- **官网**：https://codeswholesale.com | **定位**：`resale_api` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:51:04+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1066 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:04+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://codeswholesale.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。
- **源头背景说明**：CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。

### `coinsbee` — Coinsbee (coinsbee.com)

- **官网**：https://www.coinsbee.com/en/shop | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:05+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`33016 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:05+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。
- **源头背景说明**：全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。

### `driffle` — Driffle (driffle.com)

- **官网**：https://driffle.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:09+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`23050 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:09+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **110** 条（较上轮 -1），库内活跃 **183** 条
- **价格与币种**：USD: 0.29 ~ 578.73 (109条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 99.1%, `currency` 99.1%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从 Driffle __NEXT_DATA__ 抽取 110 个游戏/礼品卡报价（其中 109 个已补齐详情与配置要求）
- **真实样本对照（前 3 条）**：
  - `1327651` | Roblox - 1000 Robux (Global) - Digital Key | `USD 9.14` | 质保=`-` | https://driffle.com/roblox-1000-robux-global-digital-key-p9926689
  - `1395597` | Try to Get Grand Theft Auto VI - Random 1 Key (Global) (Xbox Series X|S) - Xbox Live - Digital Key | `USD 2.81` | 质保=`-` | https://driffle.com/try-to-get-grand-theft-auto-vi-random-1-key-global-xbox-series-xs-xbox-live-digital-key-p10006095
  - `1335430` | SHINOBI Art of Vengeance (Global) (PC) - Steam - Digital Key | `USD 1.57` | 质保=`-` | https://driffle.com/shinobi-art-of-vengeance-global-pc-steam-digital-key-p9936653
- **源头背景说明**：Next.js SSR 完整输出热销游戏 Key、订阅卡与礼品卡实时价格及返现率。

### `eldorado` — Eldorado.gg (eldorado.gg)

- **官网**：https://www.eldorado.gg | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:10+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`3311 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:10+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **100** 条（较上轮 +0），库内活跃 **148** 条
- **价格与币种**：USD: 0.5 ~ 399.9 (100条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：通过 Eldorado /api/flexibleOffers 获取 100 条实时游戏/数字交易报价
- **真实样本对照（前 3 条）**：
  - `13650601-4274-49e9-fcf7-08df4c607465` | [Fortnite] 151 Skins Reaper | `USD 79.9` | 质保=`-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/13650601-4274-49e9-fcf7-08df4c607465
  - `291ac644-5f19-45b0-a5e3-08df4c6073ad` | [Fortnite] 245 Skins Lara Croft | `USD 139.9` | 质保=`-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/291ac644-5f19-45b0-a5e3-08df4c6073ad
  - `92abab95-cd06-49a1-f01c-08df4c607414` | [Fortnite] 5 Skins + Reaper | `USD 19.99` | 质保=`-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/92abab95-cd06-49a1-f01c-08df4c607414
- **源头背景说明**：海外数字游戏账号/点卡交易平台，/api/flexibleOffers 免登直接返回实时报价（美元）。

### `eneba` — Eneba (eneba.com)

- **官网**：https://www.eneba.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:11+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`26829 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:11+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。
- **源头背景说明**：个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。

### `eshop_prices` — eShop-Prices (eshop-prices.com)

- **官网**：https://eshop-prices.com | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:11+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1568 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:11+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **27** 条（较上轮 +0），库内活跃 **27** 条
- **价格与币种**：EUR: 12.83 ~ 85 (5条) | JPY: 85 ~ 7980 (11条) | USD: 1.65 ~ 1339 (11条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 27 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `ba82eaf315378ada` | The Legend of Zelda™: Ocarina of Time | `JPY 7980.0` | 质保=`-` | https://eshop-prices.com/games/21892-the-legend-of-zelda-ocarina-of-time
  - `f711be6fabf7ced9` | Metroid™ Dread | `USD 1339.0` | 质保=`-` | https://eshop-prices.com/games/7224-metroid-dread
  - `85d733e692851a0e` | The Witcher 3: Wild Hunt — Remastered R | `USD 199.0` | 质保=`-` | https://eshop-prices.com/games/22709-the-witcher-3-wild-hunt-remastered
- **源头背景说明**：全球 50+ 国家 Nintendo Switch eShop 跨区低价套利雷达。

### `ezpin` — EZPin (ezpin.com)

- **官网**：https://ezpin.com | **定位**：`resale_api` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:51:13+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1215 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:13+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://ezpin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。
- **源头背景说明**：强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。

### `fanatical` — Fanatical (fanatical.com)

- **官网**：https://www.fanatical.com/api/algolia/trending | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:14+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`343 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:14+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 403 拦截。

### `funpay` — FunPay (funpay.com)

- **官网**：https://funpay.com/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:14+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`32450 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:14+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：俄罗斯最大 C2C 游戏/AI/订阅交易集市（良性 SPA 提取）。
- **源头背景说明**：俄罗斯最大 C2C 游戏/AI/订阅交易集市（良性 SPA 提取）。

### `g2a` — G2A (g2a.com)

- **官网**：https://www.g2a.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:52:17+00:00` | **状态**：`unreachable` (HTTP `-`) | **方式**：`html_parse` | **耗时**：`63053 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:52:17+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`timeout` — TimeoutError: The read operation timed out
- **处理建议**：检查本地代理/网络连通性或核实目标站点最新可用域名。
- **源头背景说明**：个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。

### `g2g` — G2G (g2g.com)

- **官网**：https://www.g2g.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:16+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`30587 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:16+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球最大英文游戏/AI 账号/订阅/礼品卡托管交易市场（良性 SPA 提取）。
- **源头背景说明**：全球最大英文游戏/AI 账号/订阅/礼品卡托管交易市场（良性 SPA 提取）。

### `gamivo` — Gamivo (gamivo.com)

- **官网**：https://www.gamivo.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:23+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`312 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:23+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`cloudflare_challenge` — HTTP 403 Cloudflare challenge page
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：实测受 Cloudflare 拦截。

### `ggsel` — GGsel (ggsel.net)

- **官网**：https://ggsel.net/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:23+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`5726 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:23+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **36** 条（较上轮 +0），库内活跃 **36** 条
- **价格与币种**：USD: 0.03 ~ 107 (36条)
- **类目**：`account_goods`, `ai_api`, `ai_subscription`, `game_giftcard`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 36 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `93f7cf69ae9f4044` | 24/7 | ChatGPT 6 (ASTRA) + 5.6 PLUS | SUBSCRIPTION VIA TOKEN | 1 MONTH GPT | `USD 29.0` | 质保=`-` | https://ggsel.net/en/catalog/product/24-7-chatgpt-6-astra-5-6-plus-subscription-via-token-1-month-gpt-4378425
  - `9150678a9fddf136` | AUTO | 1/3/6/12 MONTH SPOTIFY PREMIUM INDIVIDUAL/DUO/FAMILY | `USD 3.6` | 质保=`-` | https://ggsel.net/en/catalog/product/auto-1-3-6-12-month-spotify-premium-individual-duo-family-4088262
  - `ea82d3b5a5c1289a` | 24/7 AUTO DELIVERY | ChatGPT 6.2 Plus + CODEX | 1 MONTH | PERSONAL | ASTRA/LUNA/SOL | READY SUBSCRIP | `USD 18.0` | 质保=`-` | https://ggsel.net/en/catalog/product/24-7-chatgpt-plus-1-month-30-day-access-active-subscription-instant-delivery-102502282
- **源头背景说明**：俄区/东欧大型数字商品与 AI 会员自动发卡集市（英文入口 /en/ 可正常返回 200 目录，避开根域 401）。

### `gmg` — Green Man Gaming (greenmangaming.com)

- **官网**：https://www.greenmangaming.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:23+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`31624 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:23+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：正版 PC 游戏 Key，商业联盟提供 Catalog API。
- **源头背景说明**：正版 PC 游戏 Key，商业联盟提供 Catalog API。

### `gog` — GOG.com (gog.com)

- **官网**：https://www.gog.com/en/games | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:28+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`1007 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:28+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **48** 条（较上轮 +0），库内活跃 **48** 条
- **价格与币种**：USD: 0.75 ~ 87.95 (48条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：通过 GOG /v1/catalog 拉取 48 款热门正版游戏报价
- **真实样本对照（前 3 条）**：
  - `1207658787` | Heroes of Might and Magic® 3: Complete | `USD 4.99` | 质保=`-` | https://www.gog.com/en/game/heroes_of_might_and_magic_3_complete_edition
  - `1963606710` | Lara Croft and the Guardian of Light | `USD 2.25` | 质保=`-` | https://www.gog.com/en/game/lara_croft_and_the_guardian_of_light
  - `1274966284` | Cyberpunk 2077: Ultimate Edition | `USD 79.99` | 质保=`-` | https://www.gog.com/en/game/cyberpunk_2077_ultimate_edition
- **源头背景说明**：CD Projekt 旗下 DRM-Free 正版 PC 游戏官方商城，catalog.gog.com/v1/catalog 免登返回美元报价。

### `humble` — Humble Bundle (humblebundle.com)

- **官网**：https://www.humblebundle.com/store | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:28+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2345 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:28+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **4** 条（较上轮 +0），库内活跃 **4** 条
- **价格与币种**：USD: 7.5 ~ 39.99 (4条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **采集实况**：从公开页面解析到 4 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `9e131e71bbd3223f` | Humble Bundle (humblebundle.com) - Featured | `USD 29.99` | 质保=`-` | https://www.humblebundle.com/store
  - `9f8bd6a9e02861ae` | Humble Bundle (humblebundle.com) - Cyber Monday Doorbusters | `USD 7.5` | 质保=`-` | https://www.humblebundle.com/store
  - `41eb8c21a389d77c` | Humble Bundle (humblebundle.com) - Deepest Discounts | `USD 15.0` | 质保=`-` | https://www.humblebundle.com/store
- **源头背景说明**：正版游戏特惠商城，启用良性 SPA 渲染尝试抽取。

### `instant_gaming` — Instant Gaming (instant-gaming.com)

- **官网**：https://www.instant-gaming.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:29+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`2626 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:29+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **22** 条（较上轮 +0），库内活跃 **22** 条
- **价格与币种**：EUR: 0.99 ~ 78.99 (22条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 22 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `320c30be1030b900` | Grand Theft Auto VI | `EUR 64.99` | 质保=`-` | https://www.instant-gaming.com/en/15505-buy-grand-theft-auto-vi-xbox-series-x-s-microsoft-store/
  - `eed6982ed5182bab` | Call of Duty: Modern Warfare 4 | `EUR 51.59` | 质保=`-` | https://www.instant-gaming.com/en/16809-buy-call-of-duty-modern-warfare-4-xbox-series-x-s-pc-microsoft-store/
  - `d28f75bd5602935d` | Dragon Quest Monsters: The Withered World Deluxe Edition + Advanced access + Advanced access | `EUR 73.99` | 质保=`-` | https://www.instant-gaming.com/en/23344-buy-dragon-quest-monsters-the-withered-world-deluxe-edition-pc-steam/
- **源头背景说明**：全球高折扣正版游戏与充值卡平台，直采 article.item 欧元折扣价。

### `isthereanydeal` — IsThereAnyDeal (isthereanydeal.com)

- **官网**：https://isthereanydeal.com/deals/ | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:31+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`27152 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:31+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：全球正版数字商店历史最低价与全网打折雷达（良性 SPA 提取）。
- **源头背景说明**：全球正版数字商店历史最低价与全网打折雷达（良性 SPA 提取）。

### `jisuapi` — 极速数据 (jisuapi.com)

- **官网**：https://www.jisuapi.com/api/ | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:31+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`11568 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:31+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **16** 条（较上轮 +0），库内活跃 **16** 条
- **价格与币种**：CNY: 0 ~ 750 (16条)
- **类目**：`api_tool`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 16 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `26f079878d37e900` | 免费 | `CNY 0.0` | 质保=`-` | https://www.jisuapi.com/api/?isfree=1
  - `b8e154ff3c3a1f2f` | 身份证识别 ￥ 175 /10000次 107166 | 1495 | 1513 | `CNY 175.0` | 质保=`-` | https://www.jisuapi.com/api/idcardrecognition/
  - `c1752320b9607ce6` | 驾驶证识别 ￥ 40 /1000次 54332 | 241 | 523 | `CNY 40.0` | 质保=`-` | https://www.jisuapi.com/api/driverlicenserecognition/
- **源头背景说明**：仅当需要为工具站采购底层接口时手动启用。

### `juhe` — 聚合数据 (juhe.cn)

- **官网**：https://www.juhe.cn/docs | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:32+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`12005 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:32+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **18** 条（较上轮 +0），库内活跃 **18** 条
- **价格与币种**：CNY: 0.01 ~ 1 (18条)
- **类目**：`api_tool`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 18 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `27f459c9758093bd` | AI文本审核服务 | `CNY 0.01` | 质保=`-` | https://www.juhe.cn/docs/api/id/860
  - `5b0c519a765c4c7e` | AIGC图片风险检测 | `CNY 0.01` | 质保=`-` | https://www.juhe.cn/docs/api/id/858
  - `b01d44a6ce9776c0` | AI生成图片鉴别 | `CNY 0.01` | 质保=`-` | https://www.juhe.cn/docs/api/id/857
- **源头背景说明**：仅当需要为工具站采购底层接口时手动启用。

### `k4g` — K4G (k4g.com)

- **官网**：https://k4g.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:32+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1429 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:32+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **12** 条（较上轮 +0），库内活跃 **12** 条
- **价格与币种**：USD: 1.37 ~ 67.66 (12条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 12 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `TFCIWUKP` | Grand Theft Auto VI Standard Edition Europe XBOX Series X|S CD Key | `USD 67.66` | 质保=`-` | https://k4g.com/product/grand-theft-auto-vi-xbox-series-x-s-xbox-europe-instant-cd-key-standard-edition-cd-key
  - `2409AC0C` | SILENT HILL f Standard Edition Steam Gift | `USD 19.23` | 质保=`-` | https://k4g.com/product/silent-hill-f-steam-global-instant-gift-standard-edition-gift
  - `1630B2C7` | Bodycam Steam Gift | `USD 23.19` | 质保=`-` | https://k4g.com/product/bodycam-steam-global-instant-gift-gift
- **源头背景说明**：全球低价软件 Key、订阅码与游戏激活码集市，从 __NEXT_DATA__ 解析美元/欧元折后价。

### `kinguin` — Kinguin (kinguin.net)

- **官网**：https://www.kinguin.net | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:34+00:00` | **状态**：`challenge_blocked` (HTTP `403`) | **方式**：`html_parse` | **耗时**：`361 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:34+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`waf_403` — HTTP 403 Access Denied / WAF block
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：个人可做 Affiliate，API 采购需企业 KYB/AML。

### `mtcgame` — MTCGame (mtcgame.com)

- **官网**：https://www.mtcgame.com/itunes-gift-cards | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:56+00:00` | **状态**：`error` (HTTP `-`) | **方式**：`error` | **耗时**：`21739 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `2026-12-03T12:19:38+00:00` | 最近失败 `2026-12-03T12:51:56+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **2** 条
- **未产出原因**：`TimeoutError` — TimeoutError: The read operation timed out
- **处理建议**：检查适配器解析逻辑或上游接口变更。
- **源头背景说明**：土耳其/中东及全球折扣礼品卡直采源，抓热门礼品卡二级定价页并保留良性 SPA 回退。

### `offgamers` — OffGamers (offgamers.com)

- **官网**：https://www.offgamers.com | **定位**：`cps_affiliate` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:38+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`25269 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:38+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：API 采购需企业 KYB/AML。
- **源头背景说明**：API 采购需企业 KYB/AML。

### `plati_market` — Plati.market / Digiseller (plati.io)

- **官网**：https://plati.market | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:38+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`17954 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:38+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **174** 条（较上轮 +1），库内活跃 **283** 条
- **价格与币种**：USD: 0.04 ~ 198.79 (174条)
- **类目**：`ai_subscription`, `game_giftcard`, `software`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **采集实况**：通过 Digiseller search.ashx 检索 8 类核心关键词，入库 174 件商品
- **真实样本对照（前 3 条）**：
  - `3636620` | 24/7 | AUTO | Chat GPT 6 ASTRA | PLUS | PRO | CODEX | PERSONAL ACC | `USD 10.22` | 质保=`-` | https://plati.market/itm/3636620
  - `4306654` | 🚨[AUTO-ISSUE] | ChatGPT 6.2 PLUS | PRO X5 - X20 | GO | 1 MONTH | SUBSCRIPTION | CODE | `USD 5.41` | 质保=`-` | https://plati.market/itm/4306654
  - `4313142` | [AUTO 24/7] ChatGPT 6 PLUS 1M | GO | PRO | CODEX | SUBSCRIPTION 🚀 | `USD 5.04` | 质保=`-` | https://plati.market/itm/4313142
- **源头背景说明**：主站网页有 DDoS-Guard 盾，但官方 Digiseller search.ashx JSON 接口稳定可用；注意防黑卡找回。

### `qiyou_dms` — 奇游 DMS 加速器 (dms.qiyou.cn)

- **官网**：https://dms.qiyou.cn | **定位**：`cps_affiliate` / `compliant` | **需代理**：`False` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:51:43+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`2906 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:43+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://dms.qiyou.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。
- **源头背景说明**：个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。

### `rapidapi` — RapidAPI Hub (rapidapi.com)

- **官网**：https://rapidapi.com/hub | **定位**：`tool_backend` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:44+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3542 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:44+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：仅当需要为工具站采购底层接口时手动启用。
- **源头背景说明**：仅当需要为工具站采购底层接口时手动启用。

### `reloadly` — Reloadly (reloadly.com)

- **官网**：https://www.reloadly.com | **定位**：`resale_api` / `compliant` | **需代理**：`True` | **需密钥**：`True`
- **最近拉取**：`2026-12-03T12:51:46+00:00` | **状态**：`auth_required` (HTTP `200`) | **方式**：`probe_only` | **耗时**：`1730 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:46+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`login_or_api_key_required` — 站点可达（HTTP 200，https://www.reloadly.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **处理建议**：纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。
- **源头背景说明**：纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。

### `royalcdkeys` — RoyalCDKeys (royalcdkeys.com)

- **官网**：https://royalcdkeys.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:48+00:00` | **状态**：`challenge_blocked` (HTTP `429`) | **方式**：`json_api` | **耗时**：`1424 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `2026-12-03T12:19:47+00:00` | 最近失败 `2026-12-03T12:51:48+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **2500** 条
- **未产出原因**：`rate_limited` — HTTP 429 Too Many Requests
- **处理建议**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **源头背景说明**：全球超低价 Windows/Office/软件 Key 源，原生支持 Shopify /products.json 全量拉取。

### `seagm` — SEAGM (seagm.com)

- **官网**：https://www.seagm.com/card?code=gift-card | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:47+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`14666 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:47+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：官网分类列表可见具体卡品链接，实时面额价格在二级商品页动态加载。
- **源头背景说明**：官网分类列表可见具体卡品链接，实时面额价格在二级商品页动态加载。

### `steam_specials` — Steam 官方特惠基准 (store.steampowered.com)

- **官网**：https://store.steampowered.com/specials/ | **定位**：`radar_reference` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:47+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`json_api` | **耗时**：`821 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:47+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **16** 条（较上轮 +0），库内活跃 **16** 条
- **价格与币种**：USD: 6.39 ~ 1049 (16条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：通过 Steam 官方 featuredcategories 拉取 16 款美区特惠/热销价格基准
- **真实样本对照（前 3 条）**：
  - `2272360` | Warhammer 40,000: Dawn of War IV | `USD 53.99` | 质保=`-` | https://store.steampowered.com/app/2272360/
  - `1752080` | HUNGER | `USD 35.95` | 质保=`-` | https://store.steampowered.com/app/1752080/
  - `1624417` | Warhammer 40,000: Dawn of War IV Commander Edition | `USD 80.99` | 质保=`-` | https://store.steampowered.com/app/1624417/
- **源头背景说明**：Steam 官方 /api/featuredcategories 美区美元价格基准（final_price 原生单位为美分，需 /100 折算）。

### `tianapi` — 天聚数行 TianAPI (tianapi.com)

- **官网**：https://www.tianapi.com | **定位**：`tool_backend` / `compliant` | **需代理**：`False` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:47+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`713 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `2` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:47+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：仅当需要为工具站采购底层接口时手动启用。
- **源头背景说明**：仅当需要为工具站采购底层接口时手动启用。

### `turgame` — Turgame (turgame.com)

- **官网**：https://www.turgame.com | **定位**：`resale_manual` / `compliant` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:48+00:00` | **状态**：`no_public_catalog` (HTTP `200`) | **方式**：`browser_render` | **耗时**：`22364 ms` | **全量快照**：`False`
- **通道健康**：连续失败 `3` 次 | 上次成功 `-` | 最近失败 `2026-12-03T12:51:48+00:00`
- **数量**：本轮抓到 **0** 条（较上轮 +0），库内活跃 **0** 条
- **未产出原因**：`no_structured_prices` — 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **处理建议**：官网公开浏览目录，JSON API 须通过 Reseller 独立站审核。
- **源头背景说明**：官网公开浏览目录，JSON API 须通过 Reseller 独立站审核。

### `wmcentre` — WMCentre (wmcentre.net)

- **官网**：https://wmcentre.net/en/ | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:48+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`3710 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:48+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **68** 条（较上轮 +0），库内活跃 **68** 条
- **价格与币种**：USD: 0.53 ~ 25.83 (68条)
- **类目**：`ai_subscription`, `game_giftcard`, `software`, `streaming_shared`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 68 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `a743310c12e8e930` | Crimson Desert Enhanced: Charting the Unknown [Deluxe + ALL DLC] STEAM [+ Bonuses] offline | `USD 4.9` | 质保=`-` | https://wmcentre.su/en/item/crimson-desert-enhanced-charting-the-unknown-deluxe-vse-dlc-steam-bonusy-offlayn-5726914
  - `3248792d9bfc5ee3` | Win 10 | 11 Pro-Home + Office 2021 | 2024 Bundle | `USD 8.41` | 质保=`-` | https://wmcentre.su/en/item/komplekt-win-10-11-pro-home-office-2021-2024-3706216
  - `43652fcabf19646d` | Windows 10 | 11 PRO - HOME | ONLINE | BINDING | `USD 4.2` | 质保=`-` | https://wmcentre.su/en/item/windows-10-11-pro-domashnyaya-onlayn-privyazka-3720021
- **源头背景说明**：东欧 Digiseller 生态老牌数字商品与 AI/流媒体自动发卡集市。

### `z2u` — Z2U (z2u.com)

- **官网**：https://www.z2u.com | **定位**：`resale_manual` / `isolated_grey` | **需代理**：`True` | **需密钥**：`False`
- **最近拉取**：`2026-12-03T12:51:48+00:00` | **状态**：`ok` (HTTP `200`) | **方式**：`html_parse` | **耗时**：`1089 ms` | **全量快照**：`True`
- **通道健康**：连续失败 `0` 次 | 上次成功 `2026-12-03T12:51:48+00:00` | 最近失败 `-`
- **数量**：本轮抓到 **40** 条（较上轮 +0），库内活跃 **40** 条
- **价格与币种**：USD: 0.0164 ~ 199 (40条)
- **类目**：`game_giftcard`
- **字段真实覆盖率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **采集实况**：从公开页面解析到 40 条定价/商品方案
- **真实样本对照（前 3 条）**：
  - `76630ffa77d85d93` | Steam awards/HomePage Reward/Random/Wholesome/Pure Gold/Smart/Plus One/Perfect/Life Saver/One/Hundred/Funny/F… | `USD 0.0499` | 质保=`-` | https://www.z2u.com/items-9663914/Steam-awards-HomePage-Reward-Random-Wholesome-Pure-Gold-Smart-Plus-One-Perfect-Life-Saver-One-Hundre.html
  - `8f8c09969085d171` | Steam awards/HomePage Reward/Random/Wholesome/Pure Gold/Smart/Plus One/Perfect/Life Saver/One/Hundred/Funny/F… | `USD 0.0499` | 质保=`-` | https://www.z2u.com/items-9490949/Steam-awards-HomePage-Reward-Random-Wholesome-Pure-Gold-Smart-Plus-One-Perfect-Life-Saver-One-Hundre.html
  - `7e56defe41cfbbfc` | Steam Level Boost [1000 EXP] l LEVEL UP YOUR STEAM! No Login Needed l | `USD 3.98` | 质保=`-` | https://www.z2u.com/items-10015902/Steam-Level-Boost-1000-EXP-l-LEVEL-UP-YOUR-STEAM-No-Login-Needed-l.html
- **源头背景说明**：海外 C2C/B2C 游戏账号与数字商品集市，支持个人注册采购。

---

## 五、未启用的其余备选/历史探测适配器索引（共 5 个）

| 分区 | `source_id` | 平台名 | 分级 | 说明 |
| :---: | :--- | :--- | :--- | :--- |
| 4 | `freemius` | Freemius (freemius.com) | `commodity_excluded` | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 4 | `paddle` | Paddle (paddle.com) | `commodity_excluded` | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 5 | `civitai` | Civitai 模型社区 (civitai.com) | `commodity_excluded` | 公开 REST API 仅返回无价免费开源权重元数据，无直接价差竞争力 |
| 6 | `payoneer` | Payoneer (payoneer.com) | `commodity_excluded` | 跨境收款工具推广（非虚拟商品报价源） |
| 6 | `wise` | Wise (wise.com) | `commodity_excluded` | 跨境汇款金融工具推广（非虚拟商品报价源） |
