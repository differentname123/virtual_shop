# 上游数据源适配器采集实证与质量分析报告 (`SOURCE_INGESTION_REPORT.md`)

> **生成时间（UTC）**：2026-12-02T03:12:17+00:00  
> **数据库**：`virtual_shop`（商品集合 `supply_offers` / 状态集合 `supply_sources` / 运行记录 `supply_runs`）

---

## 一、总览仪表盘

- **已注册独立适配器总数**：**199** 个（核心高竞争力虚拟品源 **145** 个 | 已剔除常规日用/大路货源 **54** 个）
- **已入库活跃高竞争力商品总数（`supply_offers`, `active=True`）**：**13858** 条（含历史非活跃总计 13901 条）
- **核心源按采集状态分布**：`auth_required`: **25** / `challenge_blocked`: **23** / `no_public_catalog`: **44** / `ok`: **50** / `unreachable`: **3**
- **按合规域分布（活跃商品）**：`isolated_grey`: **11433** / `compliant`: **2425**

### 1.1 按商品归一化类目分布

| 类目 (`category`) | 活跃条目数 |
| :--- | ---: |
| `sms_verify` | 4476 |
| `ai_subscription` | 2918 |
| `account_goods` | 2631 |
| `domain_ssl` | 956 |
| `ai_api` | 722 |
| `game_giftcard` | 545 |
| `digital_goods` | 454 |
| `plr_assets` | 407 |
| `software` | 314 |
| `vps_cloud` | 161 |
| `esim_travel` | 126 |
| `gpu_compute` | 84 |
| `streaming_shared` | 38 |
| `proxy_ip` | 14 |
| `cps_promo` | 12 |

### 1.2 灵活启停与按源拉取指令速查

```powershell
# 查看所有已注册适配器及最近一次入库状态
python -m supply.cli list

# 仅拉取指定数据源（逗号分隔）
python -m supply.cli fetch --sources openprice,aiapiprice,lizhi,porkbun

# 按大类分组拉取（1~7 对应 UPSTREAM_SOURCES.md 七大类）
python -m supply.cli fetch --section 1,4 --workers 4

# 永久关闭或开启某个数据源的默认调度（写入 config.local.json）
python -m supply.cli disable <source_id>
python -m supply.cli enable <source_id>

# 查看 MongoDB 实时入库统计与重新生成本报告
python -m supply.cli stats
python -m supply.cli report
```

---

## 二、全量数据源总表（按七大业务分区）

| 分区 | `source_id` | 平台名称 | 状态 | 方式 | 代理 | 活跃入库数 | 变现/合规域 | 瓶颈或数据摘要 |
| :---: | :--- | :--- | :--- | :--- | :---: | ---: | :--- | :--- |
| 1 | `aiapiprice` | 别买贵 (aiapiprice.com) | `ok` | `json_api` | 否 | 4587 | `radar_reference` / `isolated_grey` | CNY: 0.015 ~ 3731.25 (4587条) |
| 1 | `aiguangchang` | AI 广场 (aiguangchang.cn) | `ok` | `json_api` | 否 | 126 | `radar_reference` / `isolated_grey` | CNY: 0.08 ~ 12000 (126条) |
| 1 | `dalooai` | DalooAI (dalooai.com) | `ok` | `json_api` | 否 | 38 | `resale_manual` / `isolated_grey` | CNY: 0.02 ~ 3200 (38条) |
| 1 | `ldxp` | 链动小铺货源广场 (ldxp.cn) | `auth_required` | `probe_only` | 否 | 0 | `resale_api` / `isolated_grey` | 站点可达（HTTP 200，https://www.ldxp.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 1 | `onlyai` | OnlyAI (onlyai.pro) | `ok` | `json_api` | 否 | 36 | `resale_manual` / `isolated_grey` | CNY: 4.84 ~ 3199 (36条) |
| 1 | `openprice` | OpenPrice (openprice.club) | `ok` | `markdown_feed` | 否 | 154 | `radar_reference` / `isolated_grey` | CNY: 0.01 ~ 2900 (227条) |
| 1 | `zhanghao66` | 张号66 (zhanghao66.com) | `ok` | `json_api` | 否 | 38 | `resale_manual` / `isolated_grey` | CNY: 0.03 ~ 3088 (38条) |
| 1 | `zhanghaoya` | 账号鸭 (zhanghaoya.com) | `ok` | `html_parse` | 否 | 1569 | `resale_api` / `isolated_grey` | CNY: 0.05 ~ 2450 (1569条) |
| 2 | `catfk` | 云猫寄售 (catfk.com) | `auth_required` | `probe_only` | 否 | 0 | `resale_manual` / `compliant` | 站点可达（HTTP 200，https://catfk.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 2 | `faka5188` | 数卡5188 (faka.com.cn) | `auth_required` | `probe_only` | 否 | 0 | `resale_manual` / `compliant` | 站点可达（HTTP 200，https://www.faka.com.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 2 | `kuaifaka` | 快发卡 (kuaifaka.com) | `auth_required` | `probe_only` | 否 | 0 | `resale_manual` / `compliant` | 站点可达（HTTP 200，https://www.kuaifaka.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 2 | `onepvf` | 轻舟寄售 (1pvf.com) | `auth_required` | `probe_only` | 否 | 0 | `resale_manual` / `compliant` | 站点可达（HTTP 200，https://www.1pvf.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 2 | `qxwjs` | 千寻网寄售 (qxwjs.com) | `auth_required` | `probe_only` | 否 | 0 | `resale_manual` / `compliant` | 站点可达（HTTP 200，https://www.qxwjs.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `adobe` | Adobe Creative Cloud (adobe.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | HTTP 403 Access Denied / WAF block |
| 4 | `affiliate_watch` | Affiliate.Watch (affiliate.watch) | `no_public_catalog` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://affiliate.watch），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 4 | `aiviy` | 艾维商城 (aiviy.com) | `ok` | `html_parse` | 否 | 5 | `cps_affiliate` / `compliant` | USD: 2.35 ~ 21.76 (5条) |
| 4 | `anderro` | Anderro (anderro.com) | `no_public_catalog` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://anderro.com），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 4 | `appsumo` | AppSumo (appsumo.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 4 | `apsdai` | 软代 (apsdai.com) | `auth_required` | `probe_only` | 否 | 0 | `resale_manual` / `compliant` | 站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `apsgo` | 软购商城 (apsgo.com) | `challenge_blocked` | `probe_only` | 否 | 0 | `cps_affiliate` / `compliant` | SHA-256 Proof-of-Work anti-bot challenge |
| 4 | `artlist` | Artlist (artlist.io) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 4 | `awin` | Awin (awin.com) | `auth_required` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://www.awin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `boundlessplr` | BoundlessPLR (boundlessplr.com) | `unreachable` | `probe_only` | 是 | 0 | `buyout_plr` / `compliant` | RemoteProtocolError: Server disconnected without sending a response. |
| 4 | `canva` | Canva (canva.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 4 | `cj` | CJ Affiliate (cj.com) | `auth_required` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://www.cj.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `clickbank` | ClickBank (clickbank.com) | `auth_required` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://www.clickbank.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `creativemarket` | Creative Market (creativemarket.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 4 | `digistore24` | Digistore24 (digistore24.com) | `no_public_catalog` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://www.digistore24.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 4 | `envato` | Envato Elements (elements.envato.com) | `ok` | `html_parse` | 是 | 6 | `cps_affiliate` / `compliant` | USD: 16.5 ~ 168 (6条) |
| 4 | `epidemic` | Epidemic Sound (epidemicsound.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 4 | `gaoding` | 稿定设计 (gaoding.com) | `challenge_blocked` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | Obfuscated JS anti-bot challenge shell |
| 4 | `gumroad` | Gumroad Discover (gumroad.com) | `no_public_catalog` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://gumroad.com/discover），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 4 | `hellorf` | 站酷海洛 (hellorf.com) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 4 | `idplr` | IDPLR (idplr.com) | `no_public_catalog` | `probe_only` | 是 | 0 | `buyout_plr` / `compliant` | 站点可达（HTTP 200，https://www.idplr.com），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 4 | `impact` | Impact.com (impact.com) | `auth_required` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://impact.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `jvzoo` | JVZoo (jvzoo.com) | `auth_required` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://www.jvzoo.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `lizhi` | 数码荔枝 (lizhi.shop) | `ok` | `html_parse` | 否 | 121 | `cps_affiliate` / `compliant` | CNY: 2 ~ 2409 (121条) |
| 4 | `mairuan` | 麦软网 (mairuan.com) | `ok` | `html_parse` | 否 | 116 | `cps_affiliate` / `compliant` | CNY: 19.9 ~ 4999 (115条) |
| 4 | `partnershare` | PartnerShare (partnershare.net) | `auth_required` | `probe_only` | 否 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `partnerstack` | PartnerStack (partnerstack.com) | `auth_required` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://partnerstack.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 4 | `plr_me` | PLR.me (plr.me) | `no_public_catalog` | `html_parse` | 是 | 0 | `buyout_plr` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 4 | `resellready` | ResellReady PLR (resellready.co) | `ok` | `json_api` | 是 | 210 | `buyout_plr` / `compliant` | USD: 5.99 ~ 499 (210条) |
| 4 | `setapp` | Setapp (setapp.com) | `ok` | `html_parse` | 是 | 1 | `cps_affiliate` / `compliant` | USD: 14.99 ~ 14.99 (1条) |
| 4 | `shutterstock` | Shutterstock (shutterstock.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | HTTP 403 response from https://www.shutterstock.com/pricing |
| 4 | `systemdigitalstudio` | System Digital Studio (systemdigitalstudio.com) | `ok` | `json_api` | 是 | 197 | `buyout_plr` / `compliant` | USD: 6 ~ 386 (197条) |
| 4 | `ui8` | UI8 (ui8.net) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 4 | `warriorplus` | WarriorPlus (warriorplus.com) | `challenge_blocked` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 4 | `whop` | Whop Marketplace (whop.com) | `no_public_catalog` | `probe_only` | 是 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 5 | `ai302` | 302.AI (302.ai) | `auth_required` | `probe_only` | 是 | 0 | `tool_backend` / `compliant` | 站点可达（HTTP 200，https://302.ai/pricing/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 5 | `aihubmix` | AIHubMix (aihubmix.com) | `auth_required` | `probe_only` | 是 | 0 | `tool_backend` / `compliant` | 站点可达（HTTP 200，https://aihubmix.com/models），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 5 | `aliyun_bailian` | 阿里云百炼 (bailian.console.aliyun.com) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `api2d` | API2D (api2d.com) | `auth_required` | `probe_only` | 否 | 0 | `tool_backend` / `compliant` | 站点可达（HTTP 200，https://api2d.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 5 | `apify` | Apify (apify.com) | `ok` | `html_parse` | 是 | 3 | `cps_affiliate` / `compliant` | USD: 0.6 ~ 5 (3条) |
| 5 | `baidu_cloud` | 百度智能云千帆 (cloud.baidu.com) | `ok` | `html_parse` | 否 | 12 | `cps_affiliate` / `compliant` | CNY: 0.7 ~ 299.9 (12条) |
| 5 | `closeai` | CloseAI (closeai-asia.com) | `auth_required` | `probe_only` | 否 | 0 | `tool_backend` / `compliant` | 站点可达（HTTP 200，https://www.closeai-asia.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 5 | `coze` | 扣子 Coze (coze.cn) | `no_public_catalog` | `html_parse` | 否 | 0 | `tool_backend` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `descript` | Descript (descript.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `dify` | Dify (dify.ai) | `no_public_catalog` | `html_parse` | 是 | 0 | `tool_backend` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `dmxapi` | DMXAPI (dmxapi.cn) | `auth_required` | `probe_only` | 否 | 0 | `tool_backend` / `compliant` | 站点可达（HTTP 200，https://www.dmxapi.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 5 | `elevenlabs` | ElevenLabs (elevenlabs.io) | `ok` | `html_parse` | 是 | 5 | `cps_affiliate` / `compliant` | USD: 2 ~ 445.5 (5条) |
| 5 | `framer` | Framer (framer.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `gamma` | Gamma (gamma.app) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 5 | `goingbus` | 环球巴士 (goingbus.com) | `ok` | `json_api` | 否 | 5 | `cps_affiliate` / `isolated_grey` | CNY: 8.88 ~ 218.88 (5条) |
| 5 | `gpushare` | 恒源云 (gpushare.com) | `no_public_catalog` | `browser_render` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `heygen` | HeyGen (heygen.com) | `ok` | `html_parse` | 是 | 2 | `cps_affiliate` / `compliant` | USD: 29 ~ 149 (2条) |
| 5 | `invideo` | InVideo AI (invideo.io) | `ok` | `html_parse` | 是 | 3 | `cps_affiliate` / `compliant` | USD: 10 ~ 20 (3条) |
| 5 | `liblib` | LiblibAI 哩布 (liblib.art) | `no_public_catalog` | `html_parse` | 否 | 0 | `tool_backend` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `lovable` | Lovable (lovable.dev) | `ok` | `html_parse` | 是 | 2 | `cps_affiliate` / `compliant` | USD: 25 ~ 50 (2条) |
| 5 | `monica` | Monica AI (monica.im) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `n8n` | n8n (n8n.io) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `naifei` | 奈飞小铺 (naifei.net) | `no_public_catalog` | `probe_only` | 否 | 0 | `cps_affiliate` / `isolated_grey` | 站点可达（HTTP 200，https://naifei.net），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 5 | `nf_video` | 银河录像局 (nf.video) | `ok` | `json_api` | 否 | 28 | `cps_affiliate` / `isolated_grey` | CNY: 19.5 ~ 6900 (28条) |
| 5 | `opus` | OpusClip (opus.pro) | `ok` | `html_parse` | 是 | 2 | `cps_affiliate` / `compliant` | USD: 15 ~ 29 (2条) |
| 5 | `runninghub` | RunningHub AI (runninghub.ai) | `no_public_catalog` | `html_parse` | 否 | 0 | `tool_backend` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `runpod` | RunPod GPU 云 (runpod.io) | `ok` | `json_api` | 是 | 47 | `radar_reference` / `compliant` | USD: 0.12 ~ 6.94 (47条) |
| 5 | `runwayml` | Runway (runwayml.com) | `ok` | `html_parse` | 是 | 3 | `cps_affiliate` / `compliant` | USD: 15 ~ 95 (3条) |
| 5 | `sider` | Sider AI (sider.ai) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `siliconflow` | 硅基流动 (siliconflow.cn) | `ok` | `html_parse` | 否 | 51 | `tool_backend` / `compliant` | CNY: 0 ~ 12 (51条) |
| 5 | `suno` | Suno AI (suno.com) | `ok` | `html_parse` | 是 | 2 | `cps_affiliate` / `compliant` | USD: 10 ~ 30 (2条) |
| 5 | `synthesia` | Synthesia (synthesia.io) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `tensorart` | Tensor.Art (tensor.art) | `challenge_blocked` | `html_parse` | 是 | 0 | `tool_backend` / `compliant` | Header cf-mitigated=challenge |
| 5 | `vast_ai` | Vast.ai GPU 算力市场 (vast.ai) | `ok` | `json_api` | 是 | 37 | `cps_affiliate` / `compliant` | USD: 0.0801 ~ 13.3444 (37条) |
| 5 | `vercel` | Vercel (vercel.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `volcengine` | 火山引擎方舟 (volcengine.com) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 5 | `webflow` | Webflow (webflow.com) | `ok` | `html_parse` | 是 | 19 | `cps_affiliate` / `compliant` | USD: 2 ~ 2500 (19条) |
| 6 | `adspower` | AdsPower (adspower.net) | `ok` | `html_parse` | 否 | 3 | `cps_affiliate` / `compliant` | USD: 0.9 ~ 5 (3条) |
| 6 | `airalo` | Airalo eSIM (airalo.com) | `ok` | `json_api` | 是 | 126 | `cps_affiliate` / `compliant` | USD: 4 ~ 69 (119条) |
| 6 | `bandwagonhost` | 搬瓦工 BandwagonHost (bwh81.net) | `ok` | `html_parse` | 是 | 51 | `cps_affiliate` / `compliant` | USD: 19.99 ~ 1889.99 (51条) |
| 6 | `bitbrowser` | 比特浏览器 (bitbrowser.cn) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `brightdata` | Bright Data (brightdata.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `bunny_net` | Bunny.net (bunny.net) | `ok` | `html_parse` | 是 | 3 | `cps_affiliate` / `compliant` | USD: 0.005 ~ 1 (3条) |
| 6 | `cloudcone` | CloudCone (cloudcone.com) | `ok` | `html_parse` | 是 | 6 | `cps_affiliate` / `compliant` | USD: 2.33 ~ 26.83 (6条) |
| 6 | `contabo` | Contabo (contabo.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 6 | `decodo` | Decodo 原Smartproxy (decodo.com) | `ok` | `html_parse` | 是 | 8 | `cps_affiliate` / `compliant` | USD: 2 ~ 4 (8条) |
| 6 | `dmit` | DMIT (dmit.io) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 6 | `dolphin_anty` | Dolphin{anty} (dolphin-anty.com) | `ok` | `html_parse` | 是 | 3 | `cps_affiliate` / `compliant` | USD: 10 ~ 159 (3条) |
| 6 | `fivesim` | 5sim 接码 (5sim.net) | `ok` | `json_api` | 是 | 2476 | `resale_api` / `isolated_grey` | USD: 0.0081 ~ 8.5 (2464条) |
| 6 | `gogetssl` | GoGetSSL (gogetssl.com) | `ok` | `html_parse` | 是 | 56 | `resale_api` / `compliant` | USD: 1 ~ 982.24 (56条) |
| 6 | `grizzlysms` | GrizzlySMS (grizzlysms.com) | `ok` | `json_api` | 是 | 2000 | `resale_api` / `isolated_grey` | USD: 0.0056 ~ 22.5 (2000条) |
| 6 | `herosms` | HeroSMS (hero-sms.com) | `auth_required` | `probe_only` | 是 | 0 | `resale_api` / `isolated_grey` | 站点可达（HTTP 200，https://hero-sms.com/cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 6 | `holafly` | Holafly eSIM (esim.holafly.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `hongshouzhi` | 红手指 (gc.com.cn) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `hostinger` | Hostinger (hostinger.com) | `ok` | `html_parse` | 是 | 1 | `cps_affiliate` / `compliant` | USD: 69 ~ 69 (1条) |
| 6 | `iproyal` | IPRoyal (iproyal.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 6 | `ldcloud` | 雷电云手机 (ldcloud.net) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `lunaproxy` | LunaProxy (lunaproxy.com) | `unreachable` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | ConnectError: [WinError 10054] 远程主机强迫关闭了一个现有的连接。 |
| 6 | `morelogin` | MoreLogin (morelogin.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `namecheap` | Namecheap (namecheap.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 6 | `namesilo` | NameSilo (namesilo.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 6 | `oxylabs` | Oxylabs (oxylabs.io) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `porkbun` | Porkbun 域名 (porkbun.com) | `ok` | `json_api` | 是 | 900 | `cps_affiliate` / `compliant` | USD: 1.03 ~ 516.22 (900条) |
| 6 | `proxy_seller` | Proxy-Seller (proxy-seller.com) | `ok` | `html_parse` | 是 | 5 | `resale_api` / `compliant` | USD: 0.02 ~ 10 (5条) |
| 6 | `racknerd` | RackNerd (racknerd.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 6 | `rainyun` | 雨云 (rainyun.com) | `no_public_catalog` | `browser_render` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `saily` | Saily eSIM (saily.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 6 | `shopify` | Shopify (shopify.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `sms_man` | SMS-Man (sms-man.com) | `challenge_blocked` | `probe_only` | 是 | 0 | `resale_api` / `isolated_grey` | Header cf-mitigated=challenge |
| 6 | `smspva` | SMSPVA (smspva.com) | `auth_required` | `probe_only` | 是 | 0 | `resale_api` / `isolated_grey` | 站点可达（HTTP 200，https://smspva.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 6 | `sunlogin` | 向日葵 (sunlogin.oray.com) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `todesk` | ToDesk (todesk.com) | `no_public_catalog` | `browser_render` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 6 | `tradingview` | TradingView (tradingview.com) | `ok` | `html_parse` | 是 | 5 | `cps_affiliate` / `compliant` | USD: 14.95 ~ 239.95 (5条) |
| 6 | `vultr` | Vultr (vultr.com) | `ok` | `json_api` | 是 | 100 | `cps_affiliate` / `compliant` | USD: 0 ~ 45696 (100条) |
| 6 | `webshare` | Webshare (webshare.io) | `ok` | `html_parse` | 是 | 1 | `cps_affiliate` / `compliant` | USD: 3.5 ~ 3.5 (1条) |
| 6 | `west_cn` | 西部数码 (west.cn) | `no_public_catalog` | `probe_only` | 否 | 0 | `resale_api` / `compliant` | 站点可达（HTTP 200，https://www.west.cn/services/domain/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。 |
| 6 | `ziniao` | 紫鸟浏览器 (ziniao.com) | `no_public_catalog` | `html_parse` | 否 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `bitrefill` | Bitrefill (bitrefill.com) | `ok` | `json_api` | 是 | 201 | `resale_manual` / `compliant` | AED: 3 ~ 100 (7条) \| ARS: 10 ~ 10 (1条) \| AUD: 1 ~ 20 (6条) \| BRL: 1 ~ 1 (1条) \| CAD: 1... |
| 7 | `codashop` | Codashop (codashop.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `codeswholesale` | CodesWholesale (codeswholesale.com) | `auth_required` | `probe_only` | 是 | 0 | `resale_api` / `compliant` | 站点可达（HTTP 200，https://codeswholesale.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 7 | `driffle` | Driffle (driffle.com) | `ok` | `html_parse` | 是 | 112 | `resale_manual` / `compliant` | USD: 0.29 ~ 578.73 (105条) |
| 7 | `eldorado` | Eldorado.gg (eldorado.gg) | `ok` | `json_api` | 是 | 103 | `resale_manual` / `isolated_grey` | USD: 0.2 ~ 399.9 (100条) |
| 7 | `eneba` | Eneba (eneba.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `ezpin` | EZPin (ezpin.com) | `auth_required` | `probe_only` | 是 | 0 | `resale_api` / `compliant` | 站点可达（HTTP 200，https://ezpin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 7 | `fanatical` | Fanatical (fanatical.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | HTTP 403 Cloudflare challenge page |
| 7 | `g2a` | G2A (g2a.com) | `unreachable` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | ReadTimeout: The read operation timed out |
| 7 | `gamivo` | Gamivo (gamivo.com) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | Header cf-mitigated=challenge |
| 7 | `gmg` | Green Man Gaming (greenmangaming.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `humble` | Humble Bundle (humblebundle.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `kinguin` | Kinguin (kinguin.net) | `challenge_blocked` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | HTTP 403 Access Denied / WAF block |
| 7 | `offgamers` | OffGamers (offgamers.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `cps_affiliate` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `plati_market` | Plati.market / Digiseller (plati.io) | `ok` | `json_api` | 是 | 233 | `resale_manual` / `isolated_grey` | USD: 0.05 ~ 348 (233条) |
| 7 | `qiyou_dms` | 奇游 DMS 加速器 (dms.qiyou.cn) | `auth_required` | `probe_only` | 否 | 0 | `cps_affiliate` / `compliant` | 站点可达（HTTP 200，https://dms.qiyou.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 7 | `reloadly` | Reloadly (reloadly.com) | `auth_required` | `probe_only` | 是 | 0 | `resale_api` / `compliant` | 站点可达（HTTP 200，https://www.reloadly.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。 |
| 7 | `seagm` | SEAGM (seagm.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `resale_manual` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `turgame` | Turgame (turgame.com) | `no_public_catalog` | `html_parse` | 是 | 0 | `resale_manual` / `compliant` | 页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价） |
| 7 | `z2u` | Z2U (z2u.com) | `ok` | `html_parse` | 是 | 40 | `resale_manual` / `isolated_grey` | USD: 0.0164 ~ 199 (40条) |

---

## 三、核心高竞争力数据源逐源实证分析（已获取 vs 未获取卡点）

### 分区 1：AI 比价雷达、卡网聚合与公开 JSON 货源

#### `aiapiprice` — 别买贵 (aiapiprice.com)

- **官网入口**：https://aiapiprice.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`radar_reference` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`21852 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **4587** 条（过滤掉日用品/无价/引流噪音 11 条），MongoDB 当前活跃 **4587** 条（完整快照=`True`）
- **覆盖类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **价格区间与币种**：CNY: 0.015 ~ 3731.25 (4587条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 99.2%, `warranty` 87.9%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **数据质量与实操分析**：抓取 48 个干净品类 JSON + 568 家 API 中转站，共 4598 条实时报价（失败 SKU: 0）
- **入库真实样本（前 3 条）**：
  - `sku:antigravity:1209ece98ede6034` | **反重力antigravity 24小时自助代过 不能过谷歌登陆二维码，在拍错直接不退款（只过反重力扫码）** | 类目 `ai_subscription` | 价格 `CNY 5.5` | 质保 `未标注` | https://pay.ldxp.cn/shop/mmdou
  - `sku:antigravity:92f09d331e8ab1b2` | **反重力antigravity 24小时自助代过 不能过谷歌登陆二维码，在拍错直接不退款（只过反重力扫码）** | 类目 `ai_subscription` | 价格 `CNY 6.0` | 质保 `未标注` | https://pay.ldxp.cn/shop/Loong
  - `sku:antigravity:b44f9249f5069865` | **反重力antigravity 24小时自助代过 不能过谷歌登陆二维码，在拍错直接不退款（只过反重力扫码）** | 类目 `ai_subscription` | 价格 `CNY 7.0` | 质保 `未标注` | https://pay.ldxp.cn/shop/mrnf
- **运营与合规备注**：官方提供 /api/index.json、/data/<sku>.json（48 个干净品类）与 /api/relays.json（568 家中转站）。

#### `aiguangchang` — AI 广场 (aiguangchang.cn)

- **官网入口**：https://www.aiguangchang.cn
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`radar_reference` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`49193 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **126** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **126** 条（完整快照=`False`）
- **覆盖类目**：`ai_subscription`, `digital_goods`
- **价格区间与币种**：CNY: 0.08 ~ 12000 (126条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 /price-check/query 实测 5 组关键词 + /sites 站点目录，去重入库 126 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）
- **入库真实样本（前 3 条）**：
  - `9dc1bd85ca853c8c` | **Chatgpt Free 普号(hotmail 含快捷取件)** | 类目 `ai_subscription` | 价格 `CNY 0.3` | 质保 `-` | https://www.aiguangchang.cn/site/20
  - `f9b9cbbdd17fd79f` | **GPT UPI提链 ⚠️ 無掃碼渠道請勿下單！** | 类目 `ai_subscription` | 价格 `CNY 3.0` | 质保 `-` | https://www.aiguangchang.cn/site/45
  - `1e487d4ea7c8efea` | **ChatGPT普号 高质量手工注册老号** | 类目 `ai_subscription` | 价格 `CNY 10.0` | 质保 `-` | https://www.aiguangchang.cn/site/12
- **运营与合规备注**：32 个 AI 代充/账号卡网实时比价 + 收录站点导航。

#### `dalooai` — DalooAI (dalooai.com)

- **官网入口**：https://dalooai.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`35643 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **38** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **38** 条（完整快照=`True`）
- **覆盖类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **价格区间与币种**：CNY: 0.02 ~ 3200 (38条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：成功抓取 13 个分类、去重后 38 条商品（完整快照）
- **入库真实样本（前 3 条）**：
  - `16` | **Gemini Pro【成品账号｜基本不可使用反重力/基本能用最新模型/不承诺会员时长，只承诺有 Gemini pro标识】** | 类目 `ai_subscription` | 价格 `CNY 32.0` | 质保 `-` | https://dalooai.com/#/?commodityId=16
  - `46` | **Claude pro【官方直充｜月卡｜风控变低，但请看清楚商品介绍】** | 类目 `ai_subscription` | 价格 `CNY 138.0` | 质保 `-` | https://dalooai.com/#/?commodityId=46
  - `51` | **GPT PLUS【官方直充｜月卡｜质保30天订阅】** | 类目 `ai_api` | 价格 `CNY 125.0` | 质保 `-` | https://dalooai.com/#/?commodityId=51
- **运营与合规备注**：ACG-Faka 免登 JSON 接口；主售 AI 账号与代充，须物理隔离。

#### `ldxp` — 链动小铺货源广场 (ldxp.cn)

- **官网入口**：https://www.ldxp.cn
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`isolated_grey`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`13124 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.ldxp.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：需人工登录 https://www.ldxp.cn 商户后台并复制有效会话 cookie 至 config.local.json -> supply.sources.ldxp.cookie（或在后台直接操作一键对接）。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.ldxp`）：`cookie`
- **运营与合规备注**：前端受阿里云 WAF 保护且货源广场需商户登录，但后台支持免对接码一键对接进己方店铺。

#### `onlyai` — OnlyAI (onlyai.pro)

- **官网入口**：https://onlyai.pro
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`37165 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **36** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **36** 条（完整快照=`True`）
- **覆盖类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **价格区间与币种**：CNY: 4.84 ~ 3199 (36条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：成功抓取 12 个分类、去重后 36 条商品（完整快照）
- **入库真实样本（前 3 条）**：
  - `16` | **Gemini Pro【成品账号｜基本不可使用反重力/基本能用最新模型/不承诺会员时长，只承诺有 Gemini pro标识】** | 类目 `ai_subscription` | 价格 `CNY 35.0` | 质保 `-` | https://onlyai.pro/#/?commodityId=16
  - `46` | **Claude pro【官方直充｜月卡｜风控变低，但请看清楚商品介绍】** | 类目 `ai_subscription` | 价格 `CNY 148.0` | 质保 `-` | https://onlyai.pro/#/?commodityId=46
  - `51` | **GPT PLUS【官方直充｜月卡｜质保30天订阅】** | 类目 `ai_api` | 价格 `CNY 119.0` | 质保 `-` | https://onlyai.pro/#/?commodityId=51
- **运营与合规备注**：ACG-Faka 免登 JSON 接口；支持 0.01 元开分站代理自动发卡，须物理隔离。

#### `openprice` — OpenPrice (openprice.club)

- **官网入口**：https://openprice.club
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`radar_reference` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`markdown_feed` | **HTTP 状态码**：`200` | **耗时**：`25490 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **227** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **154** 条（完整快照=`True`）
- **覆盖类目**：`account_goods`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **价格区间与币种**：CNY: 0.01 ~ 2900 (227条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 26.9%, `specs` 26.9%
- **数据质量与实操分析**：解析 /md/index.md（61 个主品种）+ 40 个订阅详情页，共 227 条报价
- **入库真实样本（前 3 条）**：
  - `b5d3be969987e75e` | **GPT Plus** | 类目 `ai_subscription` | 价格 `CNY 11.96` | 质保 `-` | https://openprice.club/subscriptions/gpt-plus
  - `b913bf77756b2b16` | **GPT Pro 100** | 类目 `ai_subscription` | 价格 `CNY 369.0` | 质保 `-` | https://openprice.club/subscriptions/gpt-pro-100
  - `4854360063f345f1` | **GPT Pro 200** | 类目 `ai_subscription` | 价格 `CNY 585.0` | 质保 `-` | https://openprice.club/subscriptions/gpt-pro-200
- **运营与合规备注**：聚合 1,950+ 家第三方卡网 AI 订阅报价；含低价成品号与代充，须与实名资产隔离使用。

#### `zhanghao66` — 张号66 (zhanghao66.com)

- **官网入口**：https://zhanghao66.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`21076 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **38** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **38** 条（完整快照=`True`）
- **覆盖类目**：`account_goods`, `ai_api`, `ai_subscription`, `digital_goods`, `streaming_shared`
- **价格区间与币种**：CNY: 0.03 ~ 3088 (38条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：成功抓取 15 个分类、去重后 38 条商品（完整快照）
- **入库真实样本（前 3 条）**：
  - `513` | **🔥Gemini正规充值pro1个月成品账号（ 本店唯一100%可用 Gemini4）** | 类目 `ai_subscription` | 价格 `CNY 40.0` | 质保 `-` | https://zhanghao66.com/#/?commodityId=513
  - `515` | **CapCut（国际剪映）个人版 pro 账号 1 个月会员** | 类目 `streaming_shared` | 价格 `CNY 10.0` | 质保 `-` | https://zhanghao66.com/#/?commodityId=515
  - `16` | **Gemini Pro【成品账号｜基本不可使用反重力/基本能用最新模型/不承诺会员时长，只承诺有 Gemini pro标识】** | 类目 `ai_subscription` | 价格 `CNY 13.0` | 质保 `-` | https://zhanghao66.com/#/?commodityId=16
- **运营与合规备注**：ACG-Faka 免登 JSON 接口；主售 Gemini/GPT/Claude/海外订阅，须物理隔离。

#### `zhanghaoya` — 账号鸭 (zhanghaoya.com)

- **官网入口**：https://www.zhanghaoya.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`resale_api` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`52751 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **1569** 条（过滤掉日用品/无价/引流噪音 2 条），MongoDB 当前活跃 **1569** 条（完整快照=`True`）
- **覆盖类目**：`account_goods`
- **价格区间与币种**：CNY: 0.05 ~ 2450 (1569条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从首页解析 1571 条账号商品与实时库存（其中 361 条已补齐详情页卡密格式/教程/购买提醒）
- **入库真实样本（前 3 条）**：
  - `1444235981422094338` | **[货号1624]🟥Instagram账号 | 注册6-10个月 | 2FA登录 | 高质量** | 类目 `account_goods` | 价格 `CNY 7.45` | 质保 `-` | https://www.zhanghaoya.com/goods/1444235981422094338.html
  - `1323139422467680258` | **[货号5643]♒Discord 账号 | 安卓实机注册 | 三绑 - 无头像 | @rambler邮箱可用 | 支持token登录+2FA登录** | 类目 `account_goods` | 价格 `CNY 3.75` | 质保 `-` | https://www.zhanghaoya.com/goods/1323139422467680258.html
  - `1566645111155091458` | **[货号6298]🛰️Telegram飞机号/电报 | +1美国电话注册 | 成品号 | API接码登录 | 稳定推荐👍👍** | 类目 `account_goods` | 价格 `CNY 8.98` | 质保 `-` | https://www.zhanghaoya.com/goods/1566645111155091458.html
- **运营与合规备注**：主售海外社媒/邮箱/Google/Apple ID，属高敏灰区；有卡密提取 API (/store/ga/account)。

### 分区 2：国内 SaaS 寄售 / 供销广场 & 企业级数字权益 API 池

#### `catfk` — 云猫寄售 (catfk.com)

- **官网入口**：https://catfk.com
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`761 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://catfk.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注意：www.catfk.com DNS 解析失败，须访问根域名 https://catfk.com；主定位为 1.8% 费率发卡收银 SaaS，分销/商户库存须注册登录后查看。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.catfk`）：`cookie`
- **运营与合规备注**：不建议重仓压款，适合轻量发卡或对照查价。

#### `faka5188` — 数卡5188 (faka.com.cn)

- **官网入口**：https://www.faka.com.cn
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1818 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.faka.com.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：需登录 https://www.faka.com.cn 商户端查看分销/供货库。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.faka5188`）：`cookie`
- **运营与合规备注**：前端为 Vite SPA（仅返回极简壳）。

#### `kuaifaka` — 快发卡 (kuaifaka.com)

- **官网入口**：https://www.kuaifaka.com
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1727 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.kuaifaka.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：登录 https://www.kuaifaka.com 商户后台查看供货/寄售商品及商户 API。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.kuaifaka`）：`cookie`
- **运营与合规备注**：主打帮卖家收款发卡的 SaaS 平台。

#### `onepvf` — 轻舟寄售 (1pvf.com)

- **官网入口**：https://www.1pvf.com
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1554 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.1pvf.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册商户登录 https://www.1pvf.com 后台即可查看内嵌「代理/分销商品库」及商户 API 文档。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.onepvf`）：`cookie`
- **运营与合规备注**：定位为 SaaS 寄售收银 + 内嵌部分分销货源。

#### `qxwjs` — 千寻网寄售 (qxwjs.com)

- **官网入口**：https://www.qxwjs.com
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1863 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.qxwjs.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：需登录 https://www.qxwjs.com 商户后台查看代理商品库与接口文档。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.qxwjs`）：`cookie`
- **运营与合规备注**：与轻舟同系 SaaS 寄售界面。

### 分区 4：国内外正版软件、SaaS 与创意素材 / PLR 买断源头

#### `adobe` — Adobe Creative Cloud (adobe.com)

- **官网入口**：https://www.adobe.com/creativecloud/plans.html
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1619 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`waf_403`
- **卡点实测详情**：HTTP 403 Access Denied / WAF block
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `affiliate_watch` — Affiliate.Watch (affiliate.watch)

- **官网入口**：https://affiliate.watch
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`3487 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://affiliate.watch），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：需在 https://affiliate.watch 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **运营与合规备注**：前端 SPA 动态加载联盟目录，静态 HTML 无公开报价表。

#### `aiviy` — 艾维商城 (aiviy.com)

- **官网入口**：https://www.aiviy.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4323 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **5** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **5** 条（完整快照=`False`）
- **覆盖类目**：`software`
- **价格区间与币种**：USD: 2.35 ~ 21.76 (5条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从艾维商城首页精准提取 5 款正版软件并补齐详情介绍
- **入库真实样本（前 3 条）**：
  - `baimiao` | **白描 - OCR文字识别与文件扫描全能处理** | 类目 `software` | 价格 `USD 2.35` | 质保 `-` | https://www.aiviy.com/item/baimiao
  - `todesk` | **ToDesk 专业版 远程访问 远程控制 工具** | 类目 `software` | 价格 `USD 21.76` | 质保 `-` | https://www.aiviy.com/item/todesk
  - `avg-ultimate` | **AVG Ultimate 终极安全套件 杀毒软件** | 类目 `software` | 价格 `USD 18.96` | 质保 `-` | https://www.aiviy.com/item/avg-ultimate
- **运营与合规备注**：需联系官网在线客服申请 pid= 后走 CPS；注意强制直连(不走代理)避免切换成美元报价。

#### `anderro` — Anderro (anderro.com)

- **官网入口**：https://anderro.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`2168 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://anderro.com），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：需在 https://anderro.com 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **运营与合规备注**：首页仅展示商家入驻费($25/月)，具体联盟产品目录需登录后查看。

#### `appsumo` — AppSumo (appsumo.com)

- **官网入口**：https://appsumo.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1091 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `apsdai` — 软代 (apsdai.com)

- **官网入口**：https://www.apsdai.com
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`11938 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.apsdai.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.apsdai`）：`cookie`
- **运营与合规备注**：需注册软代分销账号登录查看正版软件代销拿货价。

#### `apsgo` — 软购商城 (apsgo.com)

- **官网入口**：https://apsgo.com
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`11955 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`js_pow_challenge`
- **卡点实测详情**：SHA-256 Proof-of-Work anti-bot challenge
- **解锁所需条件 / 信息**：apsgo.com 启用了前端 SHA-256 PoW 反爬验证；遵循规则不破解/绕过验证，需在正常浏览器人工浏览或联系申请 ?id= 联盟合作。
- **运营与合规备注**：原域名 iruan.cn 已失效；apsgo.com 首页返回 SHA-256 工作量证明 (PoW) 反爬拦截。

#### `artlist` — Artlist (artlist.io)

- **官网入口**：https://artlist.io/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1052 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `awin` — Awin (awin.com)

- **官网入口**：https://www.awin.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`2336 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.awin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册 Awin Publisher（新号通常需 $1/$5 验证金可退），通过广告主审核后使用 Publisher API。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.awin`）：`api_token`
- **运营与合规备注**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

#### `boundlessplr` — BoundlessPLR (boundlessplr.com)

- **官网入口**：https://boundlessplr.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`buyout_plr` | **合规域**：`compliant`
- **实测状态**：`unreachable` | **采集方式**：`probe_only` | **HTTP 状态码**：`None` | **耗时**：`6513 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`http_error`
- **卡点实测详情**：RemoteProtocolError: Server disconnected without sending a response.
- **解锁所需条件 / 信息**：更换海外节点或在正常浏览器访问 boundlessplr.com 核实站点实时可用性。
- **运营与合规备注**：实测通过当前出口返回 RemoteProtocolError (服务器主动断开连接)。

#### `canva` — Canva (canva.com)

- **官网入口**：https://www.canva.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1238 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `cj` — CJ Affiliate (cj.com)

- **官网入口**：https://www.cj.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1209 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.cj.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册 CJ Publisher 并通过广告主审核后，调用 CJ Product Search / Link Search GraphQL API。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.cj`）：`developer_key`
- **运营与合规备注**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

#### `clickbank` — ClickBank (clickbank.com)

- **官网入口**：https://www.clickbank.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`982 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.clickbank.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册 ClickBank 账号并进入 Affiliate Marketplace 查看高佣数字产品与 HopLink。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.clickbank`）：`api_key`
- **运营与合规备注**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

#### `creativemarket` — Creative Market (creativemarket.com)

- **官网入口**：https://creativemarket.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1254 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `digistore24` — Digistore24 (digistore24.com)

- **官网入口**：https://www.digistore24.com/en/home
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`2505 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://www.digistore24.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：需在 https://www.digistore24.com/en/home 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **运营与合规备注**：具体商品与 50%~100% 佣金清单须注册进入 Marketplace 后台查看。

#### `envato` — Envato Elements (elements.envato.com)

- **官网入口**：https://elements.envato.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3642 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **6** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **6** 条（完整快照=`True`）
- **覆盖类目**：`software`
- **价格区间与币种**：USD: 16.5 ~ 168 (6条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 6 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `61a11437336ed9a5` | **Envato Elements - Core** | 类目 `software` | 价格 `USD 16.5` | 质保 `-` | https://elements.envato.com/pricing
  - `bd5d0c526b1233c9` | **Envato Elements - $16.50** | 类目 `software` | 价格 `USD 16.5` | 质保 `-` | https://elements.envato.com/pricing
  - `869d4fc2662f759a` | **Envato Elements - Plus** | 类目 `software` | 价格 `USD 39.0` | 质保 `-` | https://elements.envato.com/pricing
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `epidemic` — Epidemic Sound (epidemicsound.com)

- **官网入口**：https://www.epidemicsound.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1128 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `gaoding` — 稿定设计 (gaoding.com)

- **官网入口**：https://www.gaoding.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`771 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`js_obfuscated_challenge`
- **卡点实测详情**：Obfuscated JS anti-bot challenge shell
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `gumroad` — Gumroad Discover (gumroad.com)

- **官网入口**：https://gumroad.com/discover
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1795 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://gumroad.com/discover），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：需在 https://gumroad.com/discover 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **运营与合规备注**：Discover 列表由前端动态脚本加载且无公开 JSON 接口。

#### `hellorf` — 站酷海洛 (hellorf.com)

- **官网入口**：https://www.hellorf.com/pricing
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1468 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `idplr` — IDPLR (idplr.com)

- **官网入口**：https://www.idplr.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`buyout_plr` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`3937 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://www.idplr.com），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：需在 https://www.idplr.com 注册或购买 Gold 会员后查看完整下载与单品权限。
- **运营与合规备注**：12,130+ PLR/MRR 库；公开首页仅展示无价分类导航，完整访问与价格须登录会员区。

#### `impact` — Impact.com (impact.com)

- **官网入口**：https://impact.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`2211 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://impact.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册 Impact 媒体账号（需填网站/社媒流量载体），审核通过后可在后台开通 Catalog/Products API。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.impact`）：`account_sid`, `auth_token`
- **运营与合规备注**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

#### `jvzoo` — JVZoo (jvzoo.com)

- **官网入口**：https://www.jvzoo.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`2704 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.jvzoo.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册 JVZoo Affiliate 账号并逐款向卖家申请推广审批。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.jvzoo`）：`api_key`
- **运营与合规备注**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

#### `lizhi` — 数码荔枝 (lizhi.shop)

- **官网入口**：https://lizhi.shop
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`40594 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **121** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **121** 条（完整快照=`False`）
- **覆盖类目**：`software`
- **价格区间与币种**：CNY: 2 ~ 2409 (121条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从数码荔枝首页及 10 个分类分页抓取 121 款软件（其中 121 款已补齐完整详情与规格表）
- **入库真实样本（前 3 条）**：
  - `adguard` | **AdGuard** | 类目 `software` | 价格 `CNY 30.0` | 质保 `-` | https://lizhi.shop/products/adguard
  - `parallels-desktop` | **Parallels Desktop 27** | 类目 `software` | 价格 `CNY 274.0` | 质保 `-` | https://lizhi.shop/products/parallels-desktop
  - `microsoft-365` | **Microsoft 365 拼车** | 类目 `software` | 价格 `CNY 99.0` | 质保 `-` | https://lizhi.shop/products/microsoft-365
- **运营与合规备注**：国内头部正版软件商城，union.lizhi.shop 联盟支持 5%~20% CPS（严禁自买返利）。

#### `mairuan` — 麦软网 (mairuan.com)

- **官网入口**：https://www.mairuan.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`45860 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **115** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **116** 条（完整快照=`False`）
- **覆盖类目**：`software`
- **价格区间与币种**：CNY: 19.9 ~ 4999 (115条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从麦软网首页及 6 个栏目页解析 115 款软件报价（其中 115 款已补齐完整参数与介绍）
- **入库真实样本（前 3 条）**：
  - `27b3a584b69ede5e` | **Fences 6 桌面图标自动整理 - 单设备永久版 + Win** | 类目 `software` | 价格 `CNY 59.0` | 质保 `-` | https://www.mairuan.com/fences/1770186550776.html
  - `6e69fbfc311e4a52` | **FSCapture - 专业级截屏工具 支持滚动截图 创建GIF动图** | 类目 `software` | 价格 `CNY 49.0` | 质保 `-` | https://www.mairuan.com/faststonecapture/1656403395111.html
  - `86507dd66ae43a6e` | **LaunchOS Pro【Mac 1 设备永久版】** | 类目 `software` | 价格 `CNY 36.0` | 质保 `-` | https://www.mairuan.com/launchos/1788510262570.html
- **运营与合规备注**：国内老牌正版软件商城；需标准浏览器 UA。

#### `partnershare` — PartnerShare (partnershare.net)

- **官网入口**：https://www.partnershare.net
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1358 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.partnershare.net/saas/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.conversion_token。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.partnershare`）：`conversion_token`
- **运营与合规备注**：少有支持支付宝结算的国内+出海 SaaS 联盟（含 302.AI/AdsPower/站酷海洛）；完整列表 API 需 conversion_token。

#### `partnerstack` — PartnerStack (partnerstack.com)

- **官网入口**：https://partnerstack.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1000 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://partnerstack.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册 PartnerStack 推广者账号并完成资料审核后，在 Marketplace 查看各 SaaS 佣金并申请合作。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.partnerstack`）：`api_key`
- **运营与合规备注**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

#### `plr_me` — PLR.me (plr.me)

- **官网入口**：https://www.plr.me
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`buyout_plr` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`2441 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外教练/内容营销 PLR 资源库，按点数计费（公开定价需前端交互选择点数）。
- **运营与合规备注**：海外教练/内容营销 PLR 资源库，按点数计费（公开定价需前端交互选择点数）。

#### `resellready` — ResellReady PLR (resellready.co)

- **官网入口**：https://resellready.co
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`buyout_plr` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`5104 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **210** 条（过滤掉日用品/无价/引流噪音 3 条），MongoDB 当前活跃 **210** 条（完整快照=`True`）
- **覆盖类目**：`plr_assets`
- **价格区间与币种**：USD: 5.99 ~ 499 (210条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 Shopify /products.json 获取 213 件商品
- **入库真实样本（前 3 条）**：
  - `10462458904715` | **12 Editable Resume Templates Bundle with PLR & MRR | Canva Resume Templates to Rebrand & Resell** | 类目 `plr_assets` | 价格 `USD 18.72` | 质保 `-` | https://resellready.co/products/12-editable-resume-templates-bundle-with-plr-mrr-canva-resume-templates-to-rebrand-resell
  - `10446100988043` | **Resell Ready Members Club: Rebrand Studio + Monthly PLR Vault** | 类目 `plr_assets` | 价格 `USD 19.76` | 质保 `-` | https://resellready.co/products/resell-ready-members-club-rebrand-studio-monthly-plr-vault
  - `10439261192331` | **Aesthetic Notion Life Planner 2027 | 365 Daily Pages, Goals, Budget & Bills Tracker | Digital Planner Template** | 类目 `plr_assets` | 价格 `USD 17.68` | 质保 `-` | https://resellready.co/products/aesthetic-notion-life-planner-2027
- **运营与合规备注**：海外 PLR/MRR 数字模板商店，原生支持 Shopify /products.json 全量拉取。

#### `setapp` — Setapp (setapp.com)

- **官网入口**：https://setapp.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3191 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **1** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **1** 条（完整快照=`True`）
- **覆盖类目**：`software`
- **价格区间与币种**：USD: 14.99 ~ 14.99 (1条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 1 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `bcbb92618f1a8ec6` | **Setapp Membership** | 类目 `software` | 价格 `USD 14.99` | 质保 `-` | https://setapp.com/pricing
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `shutterstock` — Shutterstock (shutterstock.com)

- **官网入口**：https://www.shutterstock.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1149 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`http_403`
- **卡点实测详情**：HTTP 403 response from https://www.shutterstock.com/pricing
- **解锁所需条件 / 信息**：需要有效登录 Cookie 或 API 凭证（可在 config.local.json 的 supply.sources.<id> 中配置）。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `systemdigitalstudio` — System Digital Studio (systemdigitalstudio.com)

- **官网入口**：https://systemdigitalstudio.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`buyout_plr` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`3278 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **197** 条（过滤掉日用品/无价/引流噪音 3 条），MongoDB 当前活跃 **197** 条（完整快照=`True`）
- **覆盖类目**：`plr_assets`
- **价格区间与币种**：USD: 6 ~ 386 (197条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 98.5%, `shop_name` 100.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 Shopify /products.json 获取 200 件商品
- **入库真实样本（前 3 条）**：
  - `15404975554738` | **Health & Fitness Planner Bundle – MRR & PLR** | 类目 `plr_assets` | 价格 `USD 40.0` | 质保 `-` | https://systemdigitalstudio.com/products/health-fitness-planner-bundle-mrr-plr
  - `15404973097138` | **Business Notion Planner Bundle Pro | Business, Projects & Client Management** | 类目 `plr_assets` | 价格 `USD 48.0` | 质保 `-` | https://systemdigitalstudio.com/products/business-notion-planner-bundle
  - `15404971327666` | **Marketing Notion Planner Bundle Pro | Content, Instagram & Business Planner** | 类目 `plr_assets` | 价格 `USD 48.0` | 质保 `-` | https://systemdigitalstudio.com/products/marketing-notion-planner-bundle
- **运营与合规备注**：海外 PLR/MRR 模板商店，原生支持 Shopify /products.json 全量拉取。

#### `ui8` — UI8 (ui8.net)

- **官网入口**：https://ui8.net
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`974 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。

#### `warriorplus` — WarriorPlus (warriorplus.com)

- **官网入口**：https://warriorplus.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`probe_only` | **HTTP 状态码**：`403` | **耗时**：`972 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：注册 WarriorPlus 账号并在 Offers 后台查看佣金与申请推广权限。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.warriorplus`）：`api_key`
- **运营与合规备注**：海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。

#### `whop` — Whop Marketplace (whop.com)

- **官网入口**：https://whop.com/discover/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1909 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://whop.com/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：需在 https://whop.com/discover/ 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。
- **运营与合规备注**：Marketplace 列表由客户端 RSC 动态加载，无免登公开价格列表。

### 分区 5：AI 工具、AI 中转、算力云与海外流媒体合租

#### `ai302` — 302.AI (302.ai)

- **官网入口**：https://302.ai/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1703 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://302.ai/pricing/），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：302.AI 走 PartnerShare 支持现金提现；调用 /v1/models 需配置 api_key。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.ai302`）：`api_key`
- **运营与合规备注**：302.AI 走 PartnerShare 支持现金提现；调用 /v1/models 需配置 api_key。

#### `aihubmix` — AIHubMix (aihubmix.com)

- **官网入口**：https://aihubmix.com/models
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`2607 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://aihubmix.com/models），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：普通邀请仅抵扣站内额度；配置 api_key 可拉取全量 /v1/models（公开 /api/pricing 已 404）。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.aihubmix`）：`api_key`
- **运营与合规备注**：普通邀请仅抵扣站内额度；配置 api_key 可拉取全量 /v1/models（公开 /api/pricing 已 404）。

#### `aliyun_bailian` — 阿里云百炼 (bailian.console.aliyun.com)

- **官网入口**：https://www.aliyun.com/product/bailian
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`12258 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：国内最稳合规 CPS（云大使最高 35%~45% 现金提现）；官网控制台动态渲染定价。
- **运营与合规备注**：国内最稳合规 CPS（云大使最高 35%~45% 现金提现）；官网控制台动态渲染定价。

#### `api2d` — API2D (api2d.com)

- **官网入口**：https://api2d.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`12098 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://api2d.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：前端为 SPA 壳；需注册获取 ForwardKey（api_key）调用 /v1/models 或登录查看费率。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.api2d`）：`api_key`
- **运营与合规备注**：前端为 SPA 壳；需注册获取 ForwardKey（api_key）调用 /v1/models 或登录查看费率。

#### `apify` — Apify (apify.com)

- **官网入口**：https://apify.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4616 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **3** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **3** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 0.6 ~ 5 (3条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 3 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `b0f1f6c5122e63fd` | **Apify (apify.com) - Be flexible with add-ons** | 类目 `ai_subscription` | 价格 `USD 5.0` | 质保 `-` | https://apify.com/pricing
  - `892341ccc049442b` | **Apify (apify.com) - Concurrent runs** | 类目 `ai_subscription` | 价格 `USD 5.0` | 质保 `-` | https://apify.com/pricing
  - `4ddecd9be1b467f9` | **Apify (apify.com) - Datacenter proxy** | 类目 `ai_subscription` | 价格 `USD 0.6` | 质保 `-` | https://apify.com/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（20%~30% 终身 CPS）。

#### `baidu_cloud` — 百度智能云千帆 (cloud.baidu.com)

- **官网入口**：https://cloud.baidu.com/product/wenxinworkshop
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3052 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **12** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **12** 条（完整快照=`True`）
- **覆盖类目**：`cps_promo`
- **价格区间与币种**：CNY: 0.7 ~ 299.9 (12条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 12 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `9396503d84473d21` | **百度智能云千帆 (cloud.baidu.com) - ERNIE-5.5-Flash-Preview** | 类目 `cps_promo` | 价格 `CNY 1.0` | 质保 `-` | https://cloud.baidu.com/product/qianfan.html
  - `3d04133558ca4456` | **百度智能云千帆 (cloud.baidu.com) - ERNIE-Light-DT-1.0** | 类目 `cps_promo` | 价格 `CNY 8.0` | 质保 `-` | https://cloud.baidu.com/product/qianfan.html
  - `2c53ba651d26209e` | **百度智能云千帆 (cloud.baidu.com) - ERNIE-Wizshot-ME** | 类目 `cps_promo` | 价格 `CNY 0.7` | 质保 `-` | https://cloud.baidu.com/product/qianfan.html
- **运营与合规备注**：百度智能云 CPS 推广返佣 25%~35%；模型计量报价。

#### `closeai` — CloseAI (closeai-asia.com)

- **官网入口**：https://www.closeai-asia.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`12022 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.closeai-asia.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：企业级 AI 中转；完整价目与模型列表需配置 api_key 或登录控制台查看。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.closeai`）：`api_key`
- **运营与合规备注**：企业级 AI 中转；完整价目与模型列表需配置 api_key 或登录控制台查看。

#### `coze` — 扣子 Coze (coze.cn)

- **官网入口**：https://www.coze.cn
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`11944 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：支持封装智能体/插件收费；官网无公开商品采购目录。
- **运营与合规备注**：支持封装智能体/插件收费；官网无公开商品采购目录。

#### `descript` — Descript (descript.com)

- **官网入口**：https://www.descript.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`2421 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外高佣 AI SaaS 官网定价（音视频剪辑 AI）。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（音视频剪辑 AI）。

#### `dify` — Dify (dify.ai)

- **官网入口**：https://dify.ai/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1136 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：开源 LLMOps 平台云版本公开 SaaS 套餐价。
- **运营与合规备注**：开源 LLMOps 平台云版本公开 SaaS 套餐价。

#### `dmxapi` — DMXAPI (dmxapi.cn)

- **官网入口**：https://www.dmxapi.cn
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`11757 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.dmxapi.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：实测 /api/pricing 返回 403 pricing is disabled；需配置 api_key 调用 /v1/models 或登录后台查看。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.dmxapi`）：`api_key`
- **运营与合规备注**：实测 /api/pricing 返回 403 pricing is disabled；需配置 api_key 调用 /v1/models 或登录后台查看。

#### `elevenlabs` — ElevenLabs (elevenlabs.io)

- **官网入口**：https://elevenlabs.io/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`2510 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **5** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **5** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 2 ~ 445.5 (5条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 5 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `b3ed688b6546dcd1` | **ElevenLabs (elevenlabs.io) - Starter** | 类目 `ai_subscription` | 价格 `USD 60.0` | 质保 `-` | https://elevenlabs.io/pricing
  - `0b22534cc70b7164` | **ElevenLabs (elevenlabs.io) - Creator** | 类目 `ai_subscription` | 价格 `USD 99.0` | 质保 `-` | https://elevenlabs.io/pricing
  - `bf67dc4306ec175d` | **ElevenLabs (elevenlabs.io) - Pro** | 类目 `ai_subscription` | 价格 `USD 445.5` | 质保 `-` | https://elevenlabs.io/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（22% 循环 CPS）。

#### `framer` — Framer (framer.com)

- **官网入口**：https://www.framer.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1958 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外高佣 AI SaaS 官网定价（最高 50% CPS）。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（最高 50% CPS）。

#### `gamma` — Gamma (gamma.app)

- **官网入口**：https://gamma.app/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1927 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（AI PPT 生成）。

#### `goingbus` — 环球巴士 (goingbus.com)

- **官网入口**：https://cn.goingbus.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`12380 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **5** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **5** 条（完整快照=`False`）
- **覆盖类目**：`ai_subscription`, `streaming_shared`
- **价格区间与币种**：CNY: 8.88 ~ 218.88 (5条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：通过环球巴士 /api/product/platforms/best/seller 获取 5 条实时热销合租价格
- **入库真实样本（前 3 条）**：
  - `2` | **环球巴士 - Netflix** | 类目 `streaming_shared` | 价格 `CNY 29.99` | 质保 `-` | https://cn.goingbus.com/
  - `39` | **环球巴士 - ChatGPT Plus充值** | 类目 `ai_subscription` | 价格 `CNY 218.88` | 质保 `-` | https://cn.goingbus.com/
  - `35` | **环球巴士 - Apple ID** | 类目 `streaming_shared` | 价格 `CNY 15.88` | 质保 `-` | https://cn.goingbus.com/
- **运营与合规备注**：海外流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。

#### `gpushare` — 恒源云 (gpushare.com)

- **官网入口**：https://www.gpushare.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`browser_render` | **HTTP 状态码**：`200` | **耗时**：`20709 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。
- **运营与合规备注**：国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。

#### `heygen` — HeyGen (heygen.com)

- **官网入口**：https://www.heygen.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1942 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **2** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **2** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 29 ~ 149 (2条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 2 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `13a5609c07c16841` | **HeyGen - Creator** | 类目 `ai_subscription` | 价格 `USD 29.0` | 质保 `-` | https://www.heygen.com/pricing
  - `1c4bae9a34a0a037` | **HeyGen - Business** | 类目 `ai_subscription` | 价格 `USD 149.0` | 质保 `-` | https://www.heygen.com/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（需 5K+ 原创视频号审）。

#### `invideo` — InVideo AI (invideo.io)

- **官网入口**：https://invideo.io/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3628 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **3** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **3** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 10 ~ 20 (3条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 3 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `9c3cf54e5ffeb97f` | **InVideo AI (invideo.io) - Starter** | 类目 `ai_subscription` | 价格 `USD 20.0` | 质保 `-` | https://invideo.io/pricing/
  - `33d4baaa1841e2cd` | **InVideo AI (invideo.io) - Compare features** | 类目 `ai_subscription` | 价格 `USD 10.0` | 质保 `-` | https://invideo.io/pricing/
  - `7f25fb0f79ea71e6` | **InVideo AI (invideo.io) - Video** | 类目 `ai_subscription` | 价格 `USD 10.0` | 质保 `-` | https://invideo.io/pricing/
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（最高 50% CPS）。

#### `liblib` — LiblibAI 哩布 (liblib.art)

- **官网入口**：https://www.liblib.art
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`810 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。
- **运营与合规备注**：国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。

#### `lovable` — Lovable (lovable.dev)

- **官网入口**：https://lovable.dev/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1492 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **2** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **2** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 25 ~ 50 (2条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 2 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `f8c22805da8d86ae` | **Lovable (lovable.dev) - Pro** | 类目 `ai_subscription` | 价格 `USD 25.0` | 质保 `-` | https://lovable.dev/pricing
  - `e0a59c3f55fef1a2` | **Lovable (lovable.dev) - Business** | 类目 `ai_subscription` | 价格 `USD 50.0` | 质保 `-` | https://lovable.dev/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（$100/单 CPA）。

#### `monica` — Monica AI (monica.im)

- **官网入口**：https://monica.im/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1912 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外高佣 AI SaaS 官网定价（境外访问 AI 助手）。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（境外访问 AI 助手）。

#### `n8n` — n8n (n8n.io)

- **官网入口**：https://n8n.io/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1379 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外高佣 AI SaaS 官网定价（30% 循环 CPS）。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（30% 循环 CPS）。

#### `naifei` — 奈飞小铺 (naifei.net)

- **官网入口**：https://naifei.net
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`isolated_grey`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`825 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://naifei.net），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：在 naifei.net 获取其实际发卡下单落地页 URL 或注册联盟推广后台。
- **运营与合规备注**：主域 naifei.net 实测为 WordPress 导购博客站点，真实 SKU 价格托管于独立商城跳转页；暂不混入博客文章。

#### `nf_video` — 银河录像局 (nf.video)

- **官网入口**：https://nf.video
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`13101 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **28** 条（过滤掉日用品/无价/引流噪音 1 条），MongoDB 当前活跃 **28** 条（完整快照=`True`）
- **覆盖类目**：`account_goods`, `ai_api`, `ai_subscription`, `streaming_shared`
- **价格区间与币种**：CNY: 19.5 ~ 6900 (28条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 nf.video 公开商品 API 获取 29 个虚拟商品 SKU（价格已按分->元折算）
- **入库真实样本（前 3 条）**：
  - `1` | **银河录像局 - Netflix** | 类目 `streaming_shared` | 价格 `CNY 99.0` | 质保 `-` | https://nf.video/
  - `18` | **银河录像局 - GPT Plus** | 类目 `ai_subscription` | 价格 `CNY 29.0` | 质保 `-` | https://nf.video/
  - `26` | **银河录像局 - Midjourney** | 类目 `ai_subscription` | 价格 `CNY 260.0` | 质保 `-` | https://nf.video/
- **运营与合规备注**：流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。

#### `opus` — OpusClip (opus.pro)

- **官网入口**：https://www.opus.pro/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1460 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **2** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **2** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 15 ~ 29 (2条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 2 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `dd1205ce53e87b26` | **OpusClip (opus.pro) - Starter** | 类目 `ai_subscription` | 价格 `USD 15.0` | 质保 `-` | https://www.opus.pro/pricing
  - `ff794de704177fcc` | **OpusClip (opus.pro) - Pro** | 类目 `ai_subscription` | 价格 `USD 29.0` | 质保 `-` | https://www.opus.pro/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（短视频切片 AI）。

#### `runninghub` — RunningHub AI (runninghub.ai)

- **官网入口**：https://www.runninghub.ai
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1549 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：ComfyUI 工作流按次运行，返佣主要为站内 RH 算力币；API 需开发者密钥。
- **运营与合规备注**：ComfyUI 工作流按次运行，返佣主要为站内 RH 算力币；API 需开发者密钥。

#### `runpod` — RunPod GPU 云 (runpod.io)

- **官网入口**：https://www.runpod.io
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`radar_reference` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`1243 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **47** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **47** 条（完整快照=`True`）
- **覆盖类目**：`gpu_compute`
- **价格区间与币种**：USD: 0.12 ~ 6.94 (47条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 RunPod GraphQL 获取 47 款有效 GPU 型号实时小时价
- **入库真实样本（前 3 条）**：
  - `bea0b3e3e9a93ffe` | **RunPod MI300X (192GB)** | 类目 `gpu_compute` | 价格 `USD 0.5` | 质保 `-` | https://www.runpod.io/pricing
  - `8f6f0c39bd3dbe9c` | **RunPod MI350X (294GB)** | 类目 `gpu_compute` | 价格 `USD 0.5` | 质保 `-` | https://www.runpod.io/pricing
  - `d23b32c4deb9a4f8` | **RunPod A100 PCIe (80GB)** | 类目 `gpu_compute` | 价格 `USD 1.19` | 质保 `-` | https://www.runpod.io/pricing
- **运营与合规备注**：普通推荐仅返平台 Credits（不可提现），但官方 GraphQL 实时公开全量 GPU 小时价适合做算力比价表。

#### `runwayml` — Runway (runwayml.com)

- **官网入口**：https://runwayml.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1715 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **3** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **3** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 15 ~ 95 (3条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 3 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `ac5604ebc19d23b4` | **Runway Standard** | 类目 `ai_subscription` | 价格 `USD 15.0` | 质保 `-` | https://runway.com/pricing
  - `a953aff051d7ac49` | **Runway Pro** | 类目 `ai_subscription` | 价格 `USD 35.0` | 质保 `-` | https://runway.com/pricing
  - `1c1cae7369c77f55` | **Runway Max** | 类目 `ai_subscription` | 价格 `USD 95.0` | 质保 `-` | https://runway.com/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（AI 视频生成）。

#### `sider` — Sider AI (sider.ai)

- **官网入口**：https://sider.ai/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3242 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外高佣 AI SaaS 官网定价（浏览器侧边栏 AI）。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（浏览器侧边栏 AI）。

#### `siliconflow` — 硅基流动 (siliconflow.cn)

- **官网入口**：https://siliconflow.cn/pricing
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`16836 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **51** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **51** 条（完整快照=`True`）
- **覆盖类目**：`ai_api`
- **价格区间与币种**：CNY: 0 ~ 12 (51条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从硅基流动公开定价页解析 51 个模型单价
- **入库真实样本（前 3 条）**：
  - `e61242e2341d4403` | **DeepSeek-V4.1-Flash** | 类目 `ai_api` | 价格 `CNY 2.0` | 质保 `-` | https://cloud.siliconflow.cn/models?target=deepseek-ai%2FDeepSeek-V4.1-Flash
  - `3153b2df7e7f9dfa` | **DeepSeek-V4-Flash** | 类目 `ai_api` | 价格 `CNY 1.5` | 质保 `-` | https://cloud.siliconflow.cn/models?target=deepseek-ai%2FDeepSeek-V4-Flash
  - `ceb49c61fe86cc98` | **DeepSeek-V4-Pro** | 类目 `ai_api` | 价格 `CNY 12.0` | 质保 `-` | https://cloud.siliconflow.cn/models?target=deepseek-ai%2FDeepSeek-V4-Pro
- **运营与合规备注**：官网 /pricing 公开大模型每百万 Tokens 人民币定价；普通个人返佣主要抵扣站内额度。

#### `suno` — Suno AI (suno.com)

- **官网入口**：https://suno.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3618 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **2** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **2** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 10 ~ 30 (2条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 2 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `fe026134d9f8b47d` | **Suno AI (suno.com) - Pro** | 类目 `ai_subscription` | 价格 `USD 10.0` | 质保 `-` | https://suno.com/pricing
  - `9f2c2dfff0b72f91` | **Suno AI (suno.com) - Premier** | 类目 `ai_subscription` | 价格 `USD 30.0` | 质保 `-` | https://suno.com/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（AI 音乐订阅）。

#### `synthesia` — Synthesia (synthesia.io)

- **官网入口**：https://www.synthesia.io/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1652 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外高佣 AI SaaS 官网定价（海外数字人视频）。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（海外数字人视频）。

#### `tensorart` — Tensor.Art (tensor.art)

- **官网入口**：https://tensor.art
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`tool_backend` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`995 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：海外模型与在线生图算力平台（受 Cloudflare 拦截）。

#### `vast_ai` — Vast.ai GPU 算力市场 (vast.ai)

- **官网入口**：https://vast.ai
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`4215 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **37** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **37** 条（完整快照=`True`）
- **覆盖类目**：`gpu_compute`
- **价格区间与币种**：USD: 0.0801 ~ 13.3444 (37条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从 64 条实时算力节点聚合为 37 种 GPU 规格报价
- **入库真实样本（前 3 条）**：
  - `ffda75e7a6a42544` | **Vast.ai 1x GB10** | 类目 `gpu_compute` | 价格 `USD 0.2022` | 质保 `-` | https://cloud.vast.ai/
  - `538d9b45948fa08f` | **Vast.ai 1x H100 NVL** | 类目 `gpu_compute` | 价格 `USD 2.0001` | 质保 `-` | https://cloud.vast.ai/
  - `df1b70ca5c2da746` | **Vast.ai 1x L40S** | 类目 `gpu_compute` | 价格 `USD 0.4154` | 质保 `-` | https://cloud.vast.ai/
- **运营与合规备注**：被推荐人消费 3% 现金返佣；公开 /api/v0/bundles/ 实时返回 GPU 型号、显存、每小时美元价格。

#### `vercel` — Vercel (vercel.com)

- **官网入口**：https://vercel.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1802 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：海外高佣 AI SaaS 官网定价（前端部署云）。
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（前端部署云）。

#### `volcengine` — 火山引擎方舟 (volcengine.com)

- **官网入口**：https://www.volcengine.com/product/ark
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1268 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：豆包大模型与即梦底座；可走 cakegrowth.cn 或官方 BD CPS。
- **运营与合规备注**：豆包大模型与即梦底座；可走 cakegrowth.cn 或官方 BD CPS。

#### `webflow` — Webflow (webflow.com)

- **官网入口**：https://webflow.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4609 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **19** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **19** 条（完整快照=`True`）
- **覆盖类目**：`ai_subscription`
- **价格区间与币种**：USD: 2 ~ 2500 (19条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 19 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `15abedb7a38c28c7` | **Webflow (webflow.com) - Starter** | 类目 `ai_subscription` | 价格 `USD 15.0` | 质保 `-` | https://webflow.com/pricing
  - `233434d0f757229c` | **Webflow (webflow.com) - Basic** | 类目 `ai_subscription` | 价格 `USD 15.0` | 质保 `-` | https://webflow.com/pricing
  - `9bdd02b35fb7ad58` | **Webflow (webflow.com) - Premium** | 类目 `ai_subscription` | 价格 `USD 25.0` | 质保 `-` | https://webflow.com/pricing
- **运营与合规备注**：海外高佣 AI SaaS 官网定价（最高 50% CPS）。

### 分区 6：云主机、VPS、域名、SSL、代理 IP、指纹浏览器、接码与 eSIM

#### `adspower` — AdsPower (adspower.net)

- **官网入口**：https://www.adspower.net/pricing
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1392 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **3** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **3** 条（完整快照=`True`）
- **覆盖类目**：`software`
- **价格区间与币种**：USD: 0.9 ~ 5 (3条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 3 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `aef62920ebb55893` | **AdsPower (adspower.net) - 专业版** | 类目 `software` | 价格 `USD 5.0` | 质保 `-` | https://www.adspower.net/pricing
  - `f46cdfee5c391df2` | **AdsPower (adspower.net) - 成员价格** | 类目 `software` | 价格 `USD 5.0` | 质保 `-` | https://www.adspower.net/pricing
  - `a9b4d655a4f2e077` | **AdsPower (adspower.net) - 商业版** | 类目 `software` | 价格 `USD 0.9` | 质保 `-` | https://www.adspower.net/pricing
- **运营与合规备注**：最高 30% 循环分成。

#### `airalo` — Airalo eSIM (airalo.com)

- **官网入口**：https://www.airalo.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`15278 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **119** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **126** 条（完整快照=`False`）
- **覆盖类目**：`esim_travel`
- **价格区间与币种**：USD: 4 ~ 69 (119条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 Airalo /api/v2/countries 抓取 15 个热门国家/地区共 119 个 eSIM 套餐
- **入库真实样本（前 3 条）**：
  - `22940` | **Airalo 韩国 eSIM - 2 GB - 15 天** | 类目 `esim_travel` | 价格 `USD 7.0` | 质保 `-` | https://www.airalo.com/south-korea-esim
  - `22942` | **Airalo 韩国 eSIM - 1 GB - 7 天** | 类目 `esim_travel` | 价格 `USD 4.0` | 质保 `-` | https://www.airalo.com/south-korea-esim
  - `22944` | **Airalo 韩国 eSIM - 3 GB - 30 天** | 类目 `esim_travel` | 价格 `USD 9.0` | 质保 `-` | https://www.airalo.com/south-korea-esim
- **运营与合规备注**：全球主流旅游 eSIM（10% CPS）；官方 /api/v2/countries 免鉴权直接返回各地套餐价与流量。

#### `bandwagonhost` — 搬瓦工 BandwagonHost (bwh81.net)

- **官网入口**：https://bwh81.net/cart.php
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4054 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **51** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **51** 条（完整快照=`True`）
- **覆盖类目**：`vps_cloud`
- **价格区间与币种**：USD: 19.99 ~ 1889.99 (51条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 51 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `2836ef7ce40bdc04` | **40G KVM - PROMO VPS** | 类目 `vps_cloud` | 价格 `USD 52.99` | 质保 `-` | https://bwh81.net/cart.php
  - `1151ae1357a7edf6` | **80G KVM - PROMO VPS** | 类目 `vps_cloud` | 价格 `USD 19.99` | 质保 `-` | https://bwh81.net/cart.php
  - `4c0b2145d0de5ab0` | **160G KVM - PROMO VPS** | 类目 `vps_cloud` | 价格 `USD 39.99` | 质保 `-` | https://bwh81.net/cart.php
- **运营与合规备注**：22% 循环佣金，$0.01 起提，个人免网站免 KYC 直开。

#### `bitbrowser` — 比特浏览器 (bitbrowser.cn)

- **官网入口**：https://www.bitbrowser.cn/price
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`885 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：永久分成（价格由前端动态渲染）。
- **运营与合规备注**：永久分成（价格由前端动态渲染）。

#### `brightdata` — Bright Data (brightdata.com)

- **官网入口**：https://brightdata.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`2260 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：企业级数据采集代理。
- **运营与合规备注**：企业级数据采集代理。

#### `bunny_net` — Bunny.net (bunny.net)

- **官网入口**：https://bunny.net/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3503 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **3** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **3** 条（完整快照=`True`）
- **覆盖类目**：`vps_cloud`
- **价格区间与币种**：USD: 0.005 ~ 1 (3条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 3 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `ba739a2ad089d1ea` | **Bunny.net (bunny.net) - Standard network 119 PoPs** | 类目 `vps_cloud` | 价格 `USD 0.01` | 质保 `-` | https://bunny.net/pricing/
  - `9c0993274754932d` | **Bunny.net (bunny.net) - Volume network 10 PoPs** | 类目 `vps_cloud` | 价格 `USD 0.005` | 质保 `-` | https://bunny.net/pricing/
  - `51945cefc9ed23bd` | **Bunny.net (bunny.net) - $1 Monthly Minimum** | 类目 `vps_cloud` | 价格 `USD 1.0` | 质保 `-` | https://bunny.net/pricing/
- **运营与合规备注**：CDN 与对象存储按量付费。

#### `cloudcone` — CloudCone (cloudcone.com)

- **官网入口**：https://cloudcone.com/vps/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`6128 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **6** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **6** 条（完整快照=`True`）
- **覆盖类目**：`vps_cloud`
- **价格区间与币种**：USD: 2.33 ~ 26.83 (6条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 6 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `84a2fd841e7e3263` | **CloudCone (cloudcone.com) - SSD VPS 1** | 类目 `vps_cloud` | 价格 `USD 2.33` | 质保 `-` | https://cloudcone.com/vps/
  - `2e26caf9501e5526` | **CloudCone (cloudcone.com) - SSD VPS 2** | 类目 `vps_cloud` | 价格 `USD 3.83` | 质保 `-` | https://cloudcone.com/vps/
  - `c2cf76127d1c4034` | **CloudCone (cloudcone.com) - SSD VPS 3** | 类目 `vps_cloud` | 价格 `USD 5.75` | 质保 `-` | https://cloudcone.com/vps/
- **运营与合规备注**：低价海外 KVM VPS。

#### `contabo` — Contabo (contabo.com)

- **官网入口**：https://contabo.com/en/vps/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1712 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：高性价比大盘鸡（实测受 Cloudflare 拦截）。

#### `decodo` — Decodo 原Smartproxy (decodo.com)

- **官网入口**：https://decodo.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`6524 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **8** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **8** 条（完整快照=`True`）
- **覆盖类目**：`proxy_ip`
- **价格区间与币种**：USD: 2 ~ 4 (8条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 8 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `7dbd3f72e2e08a8e` | **Decodo Residential Proxy ($ 2 / GB)** | 类目 `proxy_ip` | 价格 `USD 2.0` | 质保 `-` | https://decodo.com/pricing
  - `bbae52fed49f773c` | **Decodo Residential Proxy ($ 2.25 / GB)** | 类目 `proxy_ip` | 价格 `USD 2.25` | 质保 `-` | https://decodo.com/pricing
  - `b849167f8b79818e` | **Decodo Residential Proxy ($2/GB)** | 类目 `proxy_ip` | 价格 `USD 2.0` | 质保 `-` | https://decodo.com/pricing
- **运营与合规备注**：最高 50% 代理分润。

#### `dmit` — DMIT (dmit.io)

- **官网入口**：https://www.dmit.io/pages/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1707 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：高端 CN2 GIA VPS（实测受 Cloudflare 拦截）。

#### `dolphin_anty` — Dolphin{anty} (dolphin-anty.com)

- **官网入口**：https://dolphin-anty.com/en/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4315 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **3** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **3** 条（完整快照=`True`）
- **覆盖类目**：`software`
- **价格区间与币种**：USD: 10 ~ 159 (3条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 3 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `8a387af0f4e10559` | **Dolphin{anty} (dolphin-anty.com) - Base** | 类目 `software` | 价格 `USD 89.0` | 质保 `-` | https://dolphin-anty.com/tarifs/
  - `d8193a6145d36fcd` | **Dolphin{anty} (dolphin-anty.com) - Team** | 类目 `software` | 价格 `USD 159.0` | 质保 `-` | https://dolphin-anty.com/tarifs/
  - `6f03b4ae5d1f4733` | **Dolphin{anty} (dolphin-anty.com) - Starter** | 类目 `software` | 价格 `USD 10.0` | 质保 `-` | https://dolphin-anty.com/tarifs/
- **运营与合规备注**：海外指纹浏览器。

#### `fivesim` — 5sim 接码 (5sim.net)

- **官网入口**：https://5sim.net
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_api` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`6936 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **2464** 条（过滤掉日用品/无价/引流噪音 36 条），MongoDB 当前活跃 **2476** 条（完整快照=`False`）
- **覆盖类目**：`sms_verify`
- **价格区间与币种**：USD: 0.0081 ~ 8.5 (2464条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从 5sim 全量接口聚合出 33804 条有货通道（币种已核准为 USD），入库前 2500 条
- **入库真实样本（前 3 条）**：
  - `google:canada` | **5sim [google] @ canada** | 类目 `sms_verify` | 价格 `USD 0.115` | 质保 `-` | https://5sim.net/free
  - `discord:canada` | **5sim [discord] @ canada** | 类目 `sms_verify` | 价格 `USD 0.06` | 质保 `-` | https://5sim.net/free
  - `telegram:canada` | **5sim [telegram] @ canada** | 类目 `sms_verify` | 价格 `USD 0.359` | 质保 `-` | https://5sim.net/free
- **运营与合规备注**：支持全自动买号与收码 API；/v1/guest/prices 返回的 cost 实测单位为 USD（美元）。

#### `gogetssl` — GoGetSSL (gogetssl.com)

- **官网入口**：https://www.gogetssl.com/ssl-certificates/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_api` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`6839 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **56** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **56** 条（完整快照=`True`）
- **覆盖类目**：`domain_ssl`
- **价格区间与币种**：USD: 1 ~ 982.24 (56条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 56 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `4cb4e48fbf6b90a8` | **Sectigo ACME Certificate-as-a-Service** | 类目 `domain_ssl` | 价格 `USD 25.0` | 质保 `-` | https://www.gogetssl.com/dv-ssl/acme-caas/
  - `36e1916bfe6c9278` | **GoGetSSL Domain SSL** | 类目 `domain_ssl` | 价格 `USD 24.0` | 质保 `-` | https://www.gogetssl.com/dv-ssl/domain-ssl/
  - `42c3ddda2773e972` | **GeoTrust DV Plan + Automate** | 类目 `domain_ssl` | 价格 `USD 89.98` | 质保 `-` | https://www.gogetssl.com/dv-ssl/geotrust-automate/
- **运营与合规备注**：完整 RESTful API + WHMCS 插件支持自动下单签发证书；抓 /dv-ssl/ /ov-ssl/ /ev-ssl/ /wildcard-ssl/ 价格表。

#### `grizzlysms` — GrizzlySMS (grizzlysms.com)

- **官网入口**：https://grizzlysms.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_api` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`6339 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **2000** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **2000** 条（完整快照=`False`）
- **覆盖类目**：`sms_verify`
- **价格区间与币种**：USD: 0.0056 ~ 22.5 (2000条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：GrizzlySMS getPrices 共 85590 条有货通道（币种已核准为 USD），保留高可用前 2000 条
- **入库真实样本（前 3 条）**：
  - `ds:87` | **GrizzlySMS [ds] country=87** | 类目 `sms_verify` | 价格 `USD 0.03` | 质保 `-` | https://grizzlysms.com/prices
  - `go:26` | **GrizzlySMS [go] country=26** | 类目 `sms_verify` | 价格 `USD 0.11` | 质保 `-` | https://grizzlysms.com/prices
  - `go:25` | **GrizzlySMS [go] country=25** | 类目 `sms_verify` | 价格 `USD 0.11` | 质保 `-` | https://grizzlysms.com/prices
- **运营与合规备注**：SMS-Activate 停运后主力替代；公开 getPrices 价格经对照官网实测单位为 USD（美元）。

#### `herosms` — HeroSMS (hero-sms.com)

- **官网入口**：https://hero-sms.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`isolated_grey`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`4544 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://hero-sms.com/cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：注册 HeroSMS 账户领取 API Key 并调用标准 action=getPrices/getNumber 接口。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.herosms`）：`api_key`
- **运营与合规备注**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

#### `holafly` — Holafly eSIM (esim.holafly.com)

- **官网入口**：https://esim.holafly.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1532 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：不限流量旅游 eSIM。
- **运营与合规备注**：不限流量旅游 eSIM。

#### `hongshouzhi` — 红手指 (gc.com.cn)

- **官网入口**：https://www.gc.com.cn
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`12364 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：云手机套餐。
- **运营与合规备注**：云手机套餐。

#### `hostinger` — Hostinger (hostinger.com)

- **官网入口**：https://www.hostinger.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4532 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **1** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **1** 条（完整快照=`True`）
- **覆盖类目**：`vps_cloud`
- **价格区间与币种**：USD: 69 ~ 69 (1条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：从公开页面解析到 1 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `d0e3b7f831b01af8` | **Hostinger (hostinger.com) - Agency Startup** | 类目 `vps_cloud` | 价格 `USD 69.0` | 质保 `-` | https://www.hostinger.com/pricing
- **运营与合规备注**：高转化虚拟主机与 VPS。

#### `iproyal` — IPRoyal (iproyal.com)

- **官网入口**：https://iproyal.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1184 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：实测易遇 Cloudflare 403。

#### `ldcloud` — 雷电云手机 (ldcloud.net)

- **官网入口**：https://www.ldcloud.net
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`12997 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：云手机套餐。
- **运营与合规备注**：云手机套餐。

#### `lunaproxy` — LunaProxy (lunaproxy.com)

- **官网入口**：https://www.lunaproxy.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`unreachable` | **采集方式**：`html_parse` | **HTTP 状态码**：`None` | **耗时**：`2947 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`connect_error`
- **卡点实测详情**：ConnectError: [WinError 10054] 远程主机强迫关闭了一个现有的连接。
- **解锁所需条件 / 信息**：检查本地代理/网络连通性或核实目标站点最新可用域名。
- **运营与合规备注**：海外住宅代理。

#### `morelogin` — MoreLogin (morelogin.com)

- **官网入口**：https://www.morelogin.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1297 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：跨境指纹浏览器。
- **运营与合规备注**：跨境指纹浏览器。

#### `namecheap` — Namecheap (namecheap.com)

- **官网入口**：https://www.namecheap.com/domains/registration/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`983 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：实测受 Cloudflare 拦截。

#### `namesilo` — NameSilo (namesilo.com)

- **官网入口**：https://www.namesilo.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1102 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：实测受 Cloudflare 拦截。

#### `oxylabs` — Oxylabs (oxylabs.io)

- **官网入口**：https://oxylabs.io/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1124 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：企业级住宅代理。
- **运营与合规备注**：企业级住宅代理。

#### `porkbun` — Porkbun 域名 (porkbun.com)

- **官网入口**：https://porkbun.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`13514 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **900** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **900** 条（完整快照=`True`）
- **覆盖类目**：`domain_ssl`
- **价格区间与币种**：USD: 1.03 ~ 516.22 (900条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 Porkbun 公开 JSON API 拉取 900 个域名后缀价格
- **入库真实样本（前 3 条）**：
  - `ws` | **.ws 域名注册/续费 (Porkbun)** | 类目 `domain_ssl` | 价格 `USD 22.97` | 质保 `-` | https://porkbun.com/tld/ws
  - `mx` | **.mx 域名注册/续费 (Porkbun)** | 类目 `domain_ssl` | 价格 `USD 35.57` | 质保 `-` | https://porkbun.com/tld/mx
  - `com.mx` | **.com.mx 域名注册/续费 (Porkbun)** | 类目 `domain_ssl` | 价格 `USD 11.33` | 质保 `-` | https://porkbun.com/tld/com.mx
- **运营与合规备注**：免认证公开 JSON 接口返回全部 TLD 的首年注册、续费、转入与优惠价格。

#### `proxy_seller` — Proxy-Seller (proxy-seller.com)

- **官网入口**：https://proxy-seller.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_api` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3463 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **5** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **5** 条（完整快照=`True`）
- **覆盖类目**：`proxy_ip`
- **价格区间与币种**：USD: 0.02 ~ 10 (5条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 5 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `ps-ipv4` | **IPv4 Datacenter Proxies** | 类目 `proxy_ip` | 价格 `USD 0.49` | 质保 `-` | https://proxy-seller.com/ipv4/
  - `ps-isp` | **ISP Proxies** | 类目 `proxy_ip` | 价格 `USD 0.98` | 质保 `-` | https://proxy-seller.com/isp/
  - `ps-ipv6` | **IPv6 Proxies** | 类目 `proxy_ip` | 价格 `USD 0.02` | 质保 `-` | https://proxy-seller.com/ipv6/
- **运营与合规备注**：有算价与自动下单购买代理 IP 的 API。

#### `racknerd` — RackNerd (racknerd.com)

- **官网入口**：https://www.racknerd.com/BlackFriday/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`1023 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：15% 循环佣金免审核直开（实测受 Cloudflare 拦截）。

#### `rainyun` — 雨云 (rainyun.com)

- **官网入口**：https://www.rainyun.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`browser_render` | **HTTP 状态码**：`200` | **耗时**：`19531 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。
- **运营与合规备注**：api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。

#### `saily` — Saily eSIM (saily.com)

- **官网入口**：https://saily.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`928 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：实测受 Cloudflare 拦截。

#### `shopify` — Shopify (shopify.com)

- **官网入口**：https://www.shopify.com/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`2498 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：独立站建站平台高 CPA。
- **运营与合规备注**：独立站建站平台高 CPA。

#### `sms_man` — SMS-Man (sms-man.com)

- **官网入口**：https://sms-man.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`isolated_grey`
- **实测状态**：`challenge_blocked` | **采集方式**：`probe_only` | **HTTP 状态码**：`403` | **耗时**：`1196 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：在 SMS-Man 注册获取 token 后调用 /control/get-prices。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.sms_man`）：`token`
- **运营与合规备注**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

#### `smspva` — SMSPVA (smspva.com)

- **官网入口**：https://smspva.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`isolated_grey`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`3273 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://smspva.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：在 SMSPVA 注册并获取 apikey 调用 priemnik.php 读价与取号。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.smspva`）：`apikey`
- **运营与合规备注**：接码平台，须选 Non-VoIP 通道并与主资产隔离。

#### `sunlogin` — 向日葵 (sunlogin.oray.com)

- **官网入口**：https://sunlogin.oray.com/price
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1237 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：远程控制软件。
- **运营与合规备注**：远程控制软件。

#### `todesk` — ToDesk (todesk.com)

- **官网入口**：https://www.todesk.com/price.html
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`browser_render` | **HTTP 状态码**：`200` | **耗时**：`5053 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：远程控制专业版。
- **运营与合规备注**：远程控制专业版。

#### `tradingview` — TradingView (tradingview.com)

- **官网入口**：https://www.tradingview.com/pricing/
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`2369 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **5** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **5** 条（完整快照=`True`）
- **覆盖类目**：`software`
- **价格区间与币种**：USD: 14.95 ~ 239.95 (5条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 5 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `pro` | **Essential** | 类目 `software` | 价格 `USD 14.95` | 质保 `-` | https://www.tradingview.com/pricing/
  - `pro_realtime` | **Plus** | 类目 `software` | 价格 `USD 34.95` | 质保 `-` | https://www.tradingview.com/pricing/
  - `pro_premium` | **Premium** | 类目 `software` | 价格 `USD 69.95` | 质保 `-` | https://www.tradingview.com/pricing/
- **运营与合规备注**：$10~$400 CPA。

#### `vultr` — Vultr (vultr.com)

- **官网入口**：https://www.vultr.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`3880 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **100** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **100** 条（完整快照=`True`）
- **覆盖类目**：`vps_cloud`
- **价格区间与币种**：USD: 0 ~ 45696 (100条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 Vultr 官方 /v2/plans API 获取 100 个 VPS 规格
- **入库真实样本（前 3 条）**：
  - `vc2-1c-0.5gb-free` | **Vultr vc2-1c-0.5gb-free (1 vCPU / 512MB RAM / 10GB SSD)** | 类目 `vps_cloud` | 价格 `USD 0.0` | 质保 `-` | https://www.vultr.com/pricing/
  - `vc2-1c-0.5gb-v6` | **Vultr vc2-1c-0.5gb-v6 (1 vCPU / 512MB RAM / 10GB SSD)** | 类目 `vps_cloud` | 价格 `USD 2.5` | 质保 `-` | https://www.vultr.com/pricing/
  - `vc2-1c-0.5gb` | **Vultr vc2-1c-0.5gb (1 vCPU / 512MB RAM / 10GB SSD)** | 类目 `vps_cloud` | 价格 `USD 3.5` | 质保 `-` | https://www.vultr.com/pricing/
- **运营与合规备注**：官方公开 /v2/plans 无需密钥即可读取全部 VPS 套餐配置与价格。

#### `webshare` — Webshare (webshare.io)

- **官网入口**：https://www.webshare.io/pricing
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4445 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **1** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **1** 条（完整快照=`True`）
- **覆盖类目**：`proxy_ip`
- **价格区间与币种**：USD: 3.5 ~ 3.5 (1条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 1 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `427ae609630ed559` | **Webshare Rotating Residential (per GB)** | 类目 `proxy_ip` | 价格 `USD 3.5` | 质保 `-` | https://www.webshare.io/pricing
- **运营与合规备注**：首月 50% + 10% 循环周结（提现需 ID KYC）。

#### `west_cn` — 西部数码 (west.cn)

- **官网入口**：https://www.west.cn/services/domain/
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1134 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_public_catalog`
- **卡点实测详情**：站点可达（HTTP 200，https://www.west.cn/services/domain/），官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。
- **解锁所需条件 / 信息**：在西部数码注册实名并开通 API 接口，配置 username 与 api_password 后拉取真实各后缀代理价。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.west_cn`）：`username`, `api_password`
- **运营与合规备注**：域名注册表在前端由动态脚本加载（已移除早先错误匹配 1000 元的正则）；真实代理价需调 V2/V3 API。

#### `ziniao` — 紫鸟浏览器 (ziniao.com)

- **官网入口**：https://www.ziniao.com
- **默认启用**：`True` | **代理要求**：`False` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1428 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：跨境电商浏览器，首单 ¥30。
- **运营与合规备注**：跨境电商浏览器，首单 ¥30。

### 分区 7：游戏点卡、礼品卡、游戏加速器与海外交易集市

#### `bitrefill` — Bitrefill (bitrefill.com)

- **官网入口**：https://www.bitrefill.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`71437 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **201** 条（过滤掉日用品/无价/引流噪音 1 条），MongoDB 当前活跃 **201** 条（完整快照=`False`）
- **覆盖类目**：`game_giftcard`
- **价格区间与币种**：AED: 3 ~ 100 (7条) | ARS: 10 ~ 10 (1条) | AUD: 1 ~ 20 (6条) | BRL: 1 ~ 1 (1条) | CAD: 1 ~ 1 (1条) | CHF: 10 ~ 75 (5条) | CLP: 4900 ~ 4900 (1条) | COP: 10000 ~ 25000 (4条) | CZK: 200 ~ 600 (2条) | DKK: 100 ~ 150 (2条) | EGP: 55 ~ 55 (1条) | EUR: 1 ~ 100 (56条) | GBP: 3 ~ 50 (10条) | HKD: 1 ~ 500 (9条) | HUF: 1200 ~ 7500 (2条) | IDR: 1 ~ 150000 (5条) | INR: 50 ~ 950 (5条) | JPY: 500 ~ 15000 (5条) | KRW: 8000 ~ 70000 (2条) | KWD: 5 ~ 5 (1条) | MXN: 100 ~ 1000 (7条) | MYR: 10 ~ 50 (2条) | NOK: 50 ~ 250 (4条) | NZD: 10 ~ 90 (4条) | PEN: 20 ~ 20 (1条) | PHP: 290 ~ 290 (1条) | PLN: 3 ~ 110 (9条) | QAR: 20 ~ 20 (1条) | RON: 30 ~ 50 (2条) | SAR: 1 ~ 100 (6条) | SGD: 5 ~ 30 (3条) | THB: 50 ~ 1000 (3条) | TRY: 25 ~ 500 (3条) | TWD: 30 ~ 30 (1条) | USD: 1 ~ 50 (22条) | UYU: 210 ~ 210 (1条) | VND: 265000 ~ 265000 (1条) | ZAR: 90 ~ 250 (4条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 0.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 Bitrefill /api/omni 抓取 202 条数字礼品卡（其中 202 条已补齐兑换步骤与使用条款）
- **入库真实样本（前 3 条）**：
  - `steam-india` | **Steam India** | 类目 `game_giftcard` | 价格 `INR 130.0` | 质保 `-` | https://www.bitrefill.com/buy/steam-india/
  - `steam-vietnam` | **Steam Vietnam** | 类目 `game_giftcard` | 价格 `VND 265000.0` | 质保 `-` | https://www.bitrefill.com/buy/steam-vietnam/
  - `steam-united-arab-emirates` | **Steam United Arab Emirates** | 类目 `game_giftcard` | 价格 `AED 20.0` | 质保 `-` | https://www.bitrefill.com/buy/steam-united-arab-emirates/
- **运营与合规备注**：全球主流礼品卡与预付卡平台，/api/omni 公开返回结构化商品与面额区间。

#### `codashop` — Codashop (codashop.com)

- **官网入口**：https://www.codashop.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1595 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：官方直充渠道。
- **运营与合规备注**：官方直充渠道。

#### `codeswholesale` — CodesWholesale (codeswholesale.com)

- **官网入口**：https://codeswholesale.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1702 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://codeswholesale.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.codeswholesale`）：`client_id`, `client_secret`
- **运营与合规备注**：CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。

#### `driffle` — Driffle (driffle.com)

- **官网入口**：https://driffle.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`52948 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **105** 条（过滤掉日用品/无价/引流噪音 2 条），MongoDB 当前活跃 **112** 条（完整快照=`False`）
- **覆盖类目**：`game_giftcard`
- **价格区间与币种**：USD: 0.29 ~ 578.73 (105条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从 Driffle __NEXT_DATA__ 抽取 107 个游戏/礼品卡报价（其中 106 个已补齐详情与配置要求）
- **入库真实样本（前 3 条）**：
  - `1443646` | **Grand Theft Auto VI (Global) (Xbox Series X|S) - Xbox Live - Digital Key** | 类目 `game_giftcard` | 价格 `USD 61.99` | 质保 `-` | https://driffle.com/grand-theft-auto-vi-xbox-series-xs-xbox-live-digital-code-p9910016
  - `1059984` | **Discord Nitro 3 Months Trial Subscription (Global) - Digital Key** | 类目 `game_giftcard` | 价格 `USD 0.49` | 质保 `-` | https://driffle.com/discord-nitro-3-months-trial-subscription-global-digital-key-p9890901
  - `104652` | **Ghost of Tsushima Director’s Cut (Europe) (PC) - Steam - Digital Key** | 类目 `game_giftcard` | 价格 `USD 22.4` | 质保 `-` | https://driffle.com/ghost-of-tsushima-directors-cut-pc-steam-digital-code-p9901384
- **运营与合规备注**：Next.js SSR 完整输出热销游戏 Key、订阅卡与礼品卡实时价格及返现率。

#### `eldorado` — Eldorado.gg (eldorado.gg)

- **官网入口**：https://www.eldorado.gg
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`4700 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **100** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **103** 条（完整快照=`False`）
- **覆盖类目**：`game_giftcard`
- **价格区间与币种**：USD: 0.2 ~ 399.9 (100条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 0.0%
- **数据质量与实操分析**：通过 Eldorado /api/flexibleOffers 获取 100 条实时游戏/数字交易报价
- **入库真实样本（前 3 条）**：
  - `2a9762a8-0ea9-4995-543f-08df463f2bb2` | **[Fortnite] 13 Skins + Galaxy** | 类目 `game_giftcard` | 价格 `USD 107.99` | 质保 `-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/2a9762a8-0ea9-4995-543f-08df463f2bb2
  - `92abab95-cd06-49a1-f01c-08df4c607414` | **[Fortnite] 5 Skins + Reaper** | 类目 `game_giftcard` | 价格 `USD 19.99` | 质保 `-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/92abab95-cd06-49a1-f01c-08df4c607414
  - `4152bbe6-3d97-46b3-083e-08df4c60751f` | **[Fortnite] 211 Skins Reaper** | 类目 `game_giftcard` | 价格 `USD 129.9` | 质保 `-` | https://www.eldorado.gg/fortnite-accounts-for-sale/account/4152bbe6-3d97-46b3-083e-08df4c60751f
- **运营与合规备注**：海外数字游戏账号/点卡交易平台，/api/flexibleOffers 免登直接返回实时报价（美元）。

#### `eneba` — Eneba (eneba.com)

- **官网入口**：https://www.eneba.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1644 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。
- **运营与合规备注**：个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。

#### `ezpin` — EZPin (ezpin.com)

- **官网入口**：https://ezpin.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1659 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://ezpin.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.ezpin`）：`client_id`, `secret_key`
- **运营与合规备注**：强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。

#### `fanatical` — Fanatical (fanatical.com)

- **官网入口**：https://www.fanatical.com/api/algolia/trending
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`939 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：HTTP 403 Cloudflare challenge page
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：实测受 Cloudflare 403 拦截。

#### `g2a` — G2A (g2a.com)

- **官网入口**：https://www.g2a.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`unreachable` | **采集方式**：`html_parse` | **HTTP 状态码**：`None` | **耗时**：`47929 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`timeout`
- **卡点实测详情**：ReadTimeout: The read operation timed out
- **解锁所需条件 / 信息**：检查本地代理/网络连通性或核实目标站点最新可用域名。
- **运营与合规备注**：个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。

#### `gamivo` — Gamivo (gamivo.com)

- **官网入口**：https://www.gamivo.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`961 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`cloudflare_challenge`
- **卡点实测详情**：Header cf-mitigated=challenge
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：实测受 Cloudflare 拦截。

#### `gmg` — Green Man Gaming (greenmangaming.com)

- **官网入口**：https://www.greenmangaming.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1896 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：正版 PC 游戏 Key，商业联盟提供 Catalog API。
- **运营与合规备注**：正版 PC 游戏 Key，商业联盟提供 Catalog API。

#### `humble` — Humble Bundle (humblebundle.com)

- **官网入口**：https://www.humblebundle.com/store
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3014 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：实测受 Cloudflare 403 拦截。
- **运营与合规备注**：实测受 Cloudflare 403 拦截。

#### `kinguin` — Kinguin (kinguin.net)

- **官网入口**：https://www.kinguin.net
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`challenge_blocked` | **采集方式**：`html_parse` | **HTTP 状态码**：`403` | **耗时**：`965 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`waf_403`
- **卡点实测详情**：HTTP 403 Access Denied / WAF block
- **解锁所需条件 / 信息**：目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。
- **运营与合规备注**：个人可做 Affiliate，API 采购需企业 KYB/AML。

#### `offgamers` — OffGamers (offgamers.com)

- **官网入口**：https://www.offgamers.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`2550 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：API 采购需企业 KYB/AML。
- **运营与合规备注**：API 采购需企业 KYB/AML。

#### `plati_market` — Plati.market / Digiseller (plati.io)

- **官网入口**：https://plati.market
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`json_api` | **HTTP 状态码**：`200` | **耗时**：`8178 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **233** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **233** 条（完整快照=`False`）
- **覆盖类目**：`ai_subscription`, `game_giftcard`, `software`
- **价格区间与币种**：USD: 0.05 ~ 348 (233条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 100.0%, `specs` 100.0%
- **数据质量与实操分析**：通过 Digiseller search.ashx 检索 8 类核心关键词，入库 233 件商品
- **入库真实样本（前 3 条）**：
  - `3636620` | **24/7 | AUTO | Chat GPT 6 ASTRA | PLUS | PRO | CODEX | PERSONAL ACC** | 类目 `ai_subscription` | 价格 `USD 10.22` | 质保 `-` | https://plati.market/itm/3636620
  - `3697544` | **ChatGPT 6/ PLUS / PRO/ PERSONAL ACCOUNT** | 类目 `ai_subscription` | 价格 `USD 9.62` | 质保 `-` | https://plati.market/itm/3697544
  - `3725372` | **⚡🟩 AUTO 24/7 | CHATGPT PLUS | CODEX 30 DAYS | NEW PERSONAL ACCOUNT | RENEW** | 类目 `ai_subscription` | 价格 `USD 9.0` | 质保 `-` | https://plati.market/itm/3725372
- **运营与合规备注**：主站网页有 DDoS-Guard 盾，但官方 Digiseller search.ashx JSON 接口稳定可用；注意防黑卡找回。

#### `qiyou_dms` — 奇游 DMS 加速器 (dms.qiyou.cn)

- **官网入口**：https://dms.qiyou.cn
- **默认启用**：`False` | **代理要求**：`False` | **需鉴权**：`True` | **变现模式**：`cps_affiliate` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`1918 ms` | **使用代理**：`False`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://dms.qiyou.cn），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.qiyou_dms`）：`cookie`
- **运营与合规备注**：个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。

#### `reloadly` — Reloadly (reloadly.com)

- **官网入口**：https://www.reloadly.com
- **默认启用**：`False` | **代理要求**：`True` | **需鉴权**：`True` | **变现模式**：`resale_api` | **合规域**：`compliant`
- **实测状态**：`auth_required` | **采集方式**：`probe_only` | **HTTP 状态码**：`200` | **耗时**：`2061 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`login_or_api_key_required`
- **卡点实测详情**：站点可达（HTTP 200，https://www.reloadly.com），但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。
- **解锁所需条件 / 信息**：纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。
- **凭证配置键名**（写入 `config.local.json -> supply.sources.reloadly`）：`client_id`, `client_secret`
- **运营与合规备注**：纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。

#### `seagm` — SEAGM (seagm.com)

- **官网入口**：https://www.seagm.com/card?code=gift-card
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`1640 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：官网分类列表可见具体卡品链接，实时面额价格在二级商品页动态加载。
- **运营与合规备注**：官网分类列表可见具体卡品链接，实时面额价格在二级商品页动态加载。

#### `turgame` — Turgame (turgame.com)

- **官网入口**：https://www.turgame.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`compliant`
- **实测状态**：`no_public_catalog` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`4160 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **0** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **0** 条（完整快照=`False`）
- **未获取卡点类型**：`no_structured_prices`
- **卡点实测详情**：页面 HTTP 200 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）
- **解锁所需条件 / 信息**：官网公开浏览目录，JSON API 须通过 Reseller 独立站审核。
- **运营与合规备注**：官网公开浏览目录，JSON API 须通过 Reseller 独立站审核。

#### `z2u` — Z2U (z2u.com)

- **官网入口**：https://www.z2u.com
- **默认启用**：`True` | **代理要求**：`True` | **需鉴权**：`False` | **变现模式**：`resale_manual` | **合规域**：`isolated_grey`
- **实测状态**：`ok` | **采集方式**：`html_parse` | **HTTP 状态码**：`200` | **耗时**：`3185 ms` | **使用代理**：`True`
- **数据规模**：通过筛选入库 **40** 条（过滤掉日用品/无价/引流噪音 0 条），MongoDB 当前活跃 **40** 条（完整快照=`True`）
- **覆盖类目**：`game_giftcard`
- **价格区间与币种**：USD: 0.0164 ~ 199 (40条)
- **关键字段完整率**：`price` 100.0%, `currency` 100.0%, `url` 100.0%, `in_stock` 100.0%, `warranty` 0.0%, `summary` 100.0%, `shop_name` 0.0%, `specs` 0.0%
- **数据质量与实操分析**：从公开页面解析到 40 条定价/商品方案
- **入库真实样本（前 3 条）**：
  - `76630ffa77d85d93` | **Steam awards/HomePage Reward/Random/Wholesome/Pure Gold/Smart/Plus One/Perfect/Life Saver/One/Hundred/Funny/F…** | 类目 `game_giftcard` | 价格 `USD 0.0499` | 质保 `-` | https://www.z2u.com/items-9663914/Steam-awards-HomePage-Reward-Random-Wholesome-Pure-Gold-Smart-Plus-One-Perfect-Life-Saver-One-Hundre.html
  - `8f8c09969085d171` | **Steam awards/HomePage Reward/Random/Wholesome/Pure Gold/Smart/Plus One/Perfect/Life Saver/One/Hundred/Funny/F…** | 类目 `game_giftcard` | 价格 `USD 0.0499` | 质保 `-` | https://www.z2u.com/items-9490949/Steam-awards-HomePage-Reward-Random-Wholesome-Pure-Gold-Smart-Plus-One-Perfect-Life-Saver-One-Hundre.html
  - `7e56defe41cfbbfc` | **Steam Level Boost [1000 EXP] l LEVEL UP YOUR STEAM! No Login Needed l** | 类目 `game_giftcard` | 价格 `USD 3.98` | 质保 `-` | https://www.z2u.com/items-10015902/Steam-Level-Boost-1000-EXP-l-LEVEL-UP-YOUR-STEAM-No-Login-Needed-l.html
- **运营与合规备注**：海外 C2C/B2C 游戏账号与数字商品集市，支持个人注册采购。

---

## 四、已按选品原则剔除的常规日用品 / 大路货数据源（54 个，`commodity_excluded`）

> 按 `BLUEPRINT.md` 第三、八节选品铁律，以下数据源主要供应日常消费品、餐饮外卖券、常规电商大路货、话费油卡或零碎大众服务，默认已关闭采集并从库中清理；如后续特定业务需要，仍可通过 `python -m supply.cli fetch --sources <id>` 单独启用。

| 分区 | `source_id` | 平台名称 | 剔除原因 |
| :---: | :--- | :--- | :--- |
| 1 | `kaquanjishi` | 卡券集市 (kaquanjishi.com) | 主营肯德基/麦当劳/咖啡餐饮代下单等日常高频消费品（非高信息差稀缺虚拟品） |
| 1 | `kaquanwang` | 卡券网 (kaquanwang.cn) | 主营瓶盖发卡、常规视频会员与餐饮券等日常大路货，且含大量 0.01 元引流教程 |
| 2 | `ali1688` | 1688 虚拟类目 (1688.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `bfsup` | 半方数卡 (b2b.bfsup.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `chengquan` | 橙券 (chengquan.cn) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `feedov` | 蜜蜂汇云 (feedov.cn) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `fulu` | 福禄开放平台 (fulu.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `kashangyun` | 卡商云 (kashangyun.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `laohugua` | 老虎瓜 (laohugua.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `lcsup` | 乐辰数卡 (shop.lcsup.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `ofcard` | 欧飞数卡 (ofcard.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `qianxiquan` | 千禧券 (qianxiquan.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `quancangyun` | 券仓云 (quancangyun.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `supcn` | 一卡通 (sup.cn) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `wanmahui` | 万码惠 / 码速达 (wanmahui.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `yikequanyi` | 易客权益 (shop.yikequanyi.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 2 | `yiquanyi` | 亿权益 (shop.yiquanyi.com) | 主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品） |
| 3 | `alimama` | 淘宝联盟 (pub.alimama.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `csdn` | CSDN 学院 (edu.csdn.net) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `ctfile` | 诚通网盘 (ctfile.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `dataoke` | 大淘客 (dataoke.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `fengxiaotui` | 蜂小推 (fengxiaotui.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `geektime` | 极客时间 (time.geekbang.org) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `haojingke` | 蚂蚁星球 / 好京客 (haojingke.com) | 主营美团/饿了么外卖、日常电商返利优惠券（BLUEPRINT.md 明确排除的红海大路货） |
| 3 | `htknow` | 海豚知道 (htknow.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `imooc` | 慕课网 (coding.imooc.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `jd_union` | 京东联盟 (union.jd.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `jutuike` | 聚推客联盟 (jutuike.com) | 主营美团/饿了么外卖、日常电商返利优惠券（BLUEPRINT.md 明确排除的红海大路货） |
| 3 | `lingyang` | 羚羊推客 (lingyangtuike.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `mbd` | 面包多 (mbd.pub) | 大众创作者数字作品展示且公开接口无商品价格，非高性价比稀缺源 |
| 3 | `paperyy` | PaperYY 查重 (paperyy.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `pdd_jinbao` | 多多进宝 (jinbao.pinduoduo.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `qingchuang` | 轻创优选 (qingchuangyouxuan.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `rentuibang` | 任推邦 (rentuibang.app) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `tuiquanke` | 推券客 (tuiquanke.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `xiaobot` | 小报童 (xiaobot.net) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `xiaoe` | 小鹅通 (xiaoe-tech.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `xingzi` | 星子助推 (xingziwenhua.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `yzcps` | 云瞻开放平台 (yzcps.cn) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 3 | `zsxq` | 知识星球 (zsxq.com) | 日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池 |
| 4 | `fiverr` | Fiverr (fiverr.com) | 零散外包众包服务平台（非标准化高信息差虚拟品，且首页无报价并强风控） |
| 4 | `freemius` | Freemius (freemius.com) | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 4 | `paddle` | Paddle (paddle.com) | 定位为软件收银 MoR 基础设施，无通用选品货源池 |
| 5 | `civitai` | Civitai 模型社区 (civitai.com) | 公开 REST API 仅返回无价免费开源权重元数据，无直接价差竞争力 |
| 6 | `aliyun` | 阿里云 (aliyun.com) | 常规大厂原价云首页无结构化折扣 SKU，需云大使后台活动页选品 |
| 6 | `payoneer` | Payoneer (payoneer.com) | 跨境收款工具推广（非虚拟商品报价源） |
| 6 | `qiniu` | 七牛云 (qiniu.com) | 云存储官方按量计费大路服务，非低价稀缺货源 |
| 6 | `tencent_cloud` | 腾讯云 (cloud.tencent.com) | 常规大厂云产品首页无结构化折扣价 |
| 6 | `wise` | Wise (wise.com) | 跨境汇款金融工具推广（非虚拟商品报价源） |
| 7 | `aliyun_market` | 阿里云云市场 (market.aliyun.com) | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `jisuapi` | 极速数据 (jisuapi.com) | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `juhe` | 聚合数据 (juhe.cn) | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `rapidapi` | RapidAPI Hub (rapidapi.com) | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
| 7 | `tianapi` | 天聚数行 TianAPI (tianapi.com) | 零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性） |
