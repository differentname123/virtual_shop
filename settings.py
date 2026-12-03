# -*- coding: utf-8 -*-
"""
全站总配置文件（修改后重新运行对应脚本即可生效：run_sync.py 负责定时拉取与监控，run_web.py 负责网页展示）。
"""
from __future__ import annotations

# ==============================================================================
# 1. 网站与基础环境
# ==============================================================================
SITE_TITLE: str = "Virtual Shop"
# 默认绑定本机 127.0.0.1（确保控制台打印的链接可直接点击打开；若需开放局域网/公网监听可改为 "0.0.0.0"）
HOST: str = "127.0.0.1"
PORT: int = 8888

# 本地网络代理（如无需代理，改为 None 即可直连）
PROXY_URL: str | None = "http://127.0.0.1:7890"

# 本地内部工作台（仅绑定 127.0.0.1，用于查看原始报价、监控日志与管理前台独立商品库）
WORKBENCH_ENABLED: bool = True
WORKBENCH_HOST: str = "127.0.0.1"
WORKBENCH_PORT: int = 8889

# MongoDB 数据库连接（uri 留空时默认沿用 config.local.json 里的账号配置，或直接在此填写）
MONGODB: dict[str, str] = {
    "uri": "",
    "db": "virtual_shop",
    "collection": "products",
}


# ==============================================================================
# 2. 上游货源采集与定时监控（由 run_sync.py 独立进程运行）
# ==============================================================================
AUTO_SYNC_INTERVAL_MINUTES: int = 120     # 定时拉取间隔（分钟）
AUTO_SYNC_WORKERS: int = 10               # 并发抓取线程数（无头浏览器仍由内部 Semaphore(2) 严格限流）
AUTO_SYNC_TIMEOUT_SECONDS: float = 20.0   # 单请求超时（秒）

# 当前启用的供货源头（新增 6 个核验可用聚合源后共 227 个；另有 39 个确认无货源/工具壳/死站/纯企业KYB/开源免费社区等，见下方 EXCLUDED_SOURCES）
# 说明：对遇盾/限流/未配密钥/断连的合理来源保持启用并在 logs/supply_sync.log 与监测档案如实记录原站网址与原因，绝不静默跳过。
ENABLED_SOURCES: list[str] = [
    # --- 分区 1：AI 比价雷达、一手卡网、餐饮/卡券聚合与海外账号/邮箱批量源（29 个）---
    "accsmarket",       # AccsMarket (accsmarket.com)
    "ai_iq6",           # IQ6 AI (ai.iq6.cn)
    "aiapiprice",       # 别买贵 (aiapiprice.com)
    "aibijia",          # Aibijia 比价 (aibijia.org)
    "aiguangchang",     # AI 广场 (aiguangchang.cn)
    "aisou_pro",        # Aisou 智充 (aisou.pro)
    "aixuvo",           # 云际小铺 (aixuvo.top)
    "apppricelens",     # AppPriceLens (apppricelens.com)
    "cardnav",          # 卡网大全 CardNav (cardnav.xyz)
    "catcard",          # 猫咔 AI (catcard.uk)
    "cccrad",           # CC 卡网 (cccrad.uk)
    "ccdawang",         # 大王 AI (ccdawang.win)
    "dalooai",          # DalooAI (dalooai.com)
    "darkstore",        # DarkStore (dark.shopping)
    "firstmail",        # FirstMail (firstmail.ltd)
    "geopriced",        # GeoPriced (geopriced.com)
    "kaquanjishi",      # 卡券集市 (kaquanjishi.com)
    "kaquanwang",       # 卡券网 (kaquanwang.cn)
    "kelie_faka",       # 可列卡网 (123456787kelie.top)
    "ldxp",             # 链动小铺货源广场 (ldxp.cn)
    "onlyai",           # OnlyAI (onlyai.pro)
    "openprice",        # OpenPrice (openprice.club)
    "qifeng_ai",        # 奇风 AI (shop.qifeng-ai.com)
    "quanqusou",        # 全渠搜 (quanqusou.com)
    "tehuio",           # 特惠 AI (tehuio.com)
    "tuzifaka",         # 兔子发卡 (tuzifaka.net)
    "xxxyan",           # 乄杂货小店 (xxxyan.cc)
    "zhanghao66",       # 张号66 (www.zhanghao66.com)
    "zhanghaoya",       # 账号鸭 (zhanghaoya.com)
    # --- 分区 2：国内 SaaS 寄售、供销广场与企业级数字权益 API 池（16 个）---
    "ali1688",          # 1688 虚拟类目 (1688.com)
    "bfsup",            # 半方数卡 (b2b.bfsup.com)
    "chengquan",        # 橙券 (chengquan.cn)
    "feedov",           # 蜜蜂汇云 (feedov.cn)
    "fulu",             # 福禄开放平台 (fulu.com)
    "kashangyun",       # 卡商云 (kashangyun.com)
    "laohugua",         # 老虎瓜 (laohugua.com)
    "lcsup",            # 乐辰数卡 (shop.lcsup.com)
    "ofcard",           # 欧飞数卡 (ofcard.com)
    "onepvf",           # 轻舟寄售 (1pvf.com)
    "qianxiquan",       # 千禧券 (qianxiquan.com)
    "quancangyun",      # 券仓云 (quancangyun.com)
    "supcn",            # 一卡通 (sup.cn)
    "wanmahui",         # 万码惠 / 码速达 (wanmahui.com)
    "yikequanyi",       # 易客权益 (shop.yikequanyi.com)
    "yiquanyi",         # 亿权益 (shop.yiquanyi.com)
    # --- 分区 3：国内 CPS 联盟、网盘拉新与知识/课程分销（21 个）---
    "alimama",          # 淘宝联盟 (pub.alimama.com)
    "csdn",             # CSDN 学院 (edu.csdn.net)
    "dataoke",          # 大淘客 (dataoke.com)
    "fengxiaotui",      # 蜂小推 (fengxiaotui.com)
    "geektime",         # 极客时间 (time.geekbang.org)
    "haojingke",        # 蚂蚁星球 / 好京客 (haojingke.com)
    "htknow",           # 海豚知道 (htknow.com)
    "imooc",            # 慕课网 (coding.imooc.com)
    "jd_union",         # 京东联盟 (union.jd.com)
    "jutuike",          # 聚推客联盟 (jutuike.com)
    "lingyang",         # 羚羊推客 (lingyangtuike.com)
    "mbd",              # 面包多 (mbd.pub)
    "pdd_jinbao",       # 多多进宝 (jinbao.pinduoduo.com)
    "qingchuang",       # 轻创优选 (qingchuangyouxuan.com)
    "rentuibang",       # 任推邦 (rentuibang.app)
    "tuiquanke",        # 推券客 (tuiquanke.com)
    "xiaobot",          # 小报童 (xiaobot.net)
    "xiaoe",            # 小鹅通 (xiaoe-tech.com)
    "xingzi",           # 星子助推 (xingziwenhua.com)
    "yzcps",            # 云瞻开放平台 (yzcps.cn)
    "zsxq",             # 知识星球 (zsxq.com)
    # --- 分区 4：国内外正版软件、SaaS 联盟、模板源码、VPN 隐私与 PLR/LTD 源（41 个）---
    "adguard",          # AdGuard (adguard.com)
    "adobe",            # Adobe Creative Cloud (adobe.com)
    "aiviy",            # 艾维商城 (aiviy.com)
    "appsumo",          # AppSumo (appsumo.com)
    "apsdai",           # 软代 (apsdai.com)
    "apsgo",            # 软购商城 (apsgo.com)
    "artlist",          # Artlist (artlist.io)
    "awin",             # Awin (awin.com)
    "bitwarden",        # Bitwarden (bitwarden.com)
    "boundlessplr",     # BoundlessPLR (boundlessplr.com)
    "canva",            # Canva (canva.com)
    "cj",               # CJ Affiliate (cj.com)
    "clickbank",        # ClickBank (clickbank.com)
    "codecanyon",       # CodeCanyon (codecanyon.net)
    "creativemarket",   # Creative Market (creativemarket.com)
    "dealmirror",       # DealMirror (dealmirror.com)
    "digistore24",      # Digistore24 (digistore24.com)
    "envato",           # Envato Elements (elements.envato.com)
    "epidemic",         # Epidemic Sound (epidemicsound.com)
    "gaoding",          # 稿定设计 (gaoding.com)
    "gumroad",          # Gumroad Discover (gumroad.com)
    "hellorf",          # 站酷海洛 (hellorf.com)
    "idplr",            # IDPLR (idplr.com)
    "impact",           # Impact.com (impact.com)
    "jvzoo",            # JVZoo (jvzoo.com)
    "lizhi",            # 数码荔枝 (lizhi.shop)
    "mairuan",          # 麦软网 (mairuan.com)
    "partnershare",     # PartnerShare (partnershare.net)
    "partnerstack",     # PartnerStack (partnerstack.com)
    "plr_me",           # PLR.me (plr.me)
    "proton",           # Proton (proton.me)
    "resellready",      # ResellReady PLR (resellready.co)
    "setapp",           # Setapp (setapp.com)
    "shutterstock",     # Shutterstock (shutterstock.com)
    "stacksocial",      # StackSocial (stacksocial.com)
    "surfshark",        # Surfshark VPN (surfshark.com)
    "systemdigitalstudio",  # System Digital Studio (systemdigitalstudio.com)
    "themeforest",      # ThemeForest (themeforest.net)
    "ui8",              # UI8 (ui8.net)
    "warriorplus",      # WarriorPlus (warriorplus.com)
    "whop",             # Whop Marketplace (whop.com)
    # --- 分区 5：AI SaaS、大模型中转 API、GPU 算力云与流媒体合租（38 个）---
    "ai302",            # 302.AI (302.ai)
    "aihubmix",         # AIHubMix (aihubmix.com)
    "aliyun_bailian",   # 阿里云百炼 (bailian.console.aliyun.com)
    "api2d",            # API2D (api2d.com)
    "apify",            # Apify (apify.com)
    "baidu_cloud",      # 百度智能云千帆 (cloud.baidu.com)
    "closeai",          # CloseAI (closeai-asia.com)
    "deepinfra",        # DeepInfra (deepinfra.com)
    "descript",         # Descript (descript.com)
    "dmxapi",           # DMXAPI (dmxapi.cn)
    "elevenlabs",       # ElevenLabs (elevenlabs.io)
    "framer",           # Framer (framer.com)
    "gamma",            # Gamma (gamma.app)
    "gamsgo",           # GamsGo (gamsgo.com)
    "goingbus",         # 环球巴士 (goingbus.com)
    "gpuprice",         # GPU价网 (gpuprice.cn)
    "gpushare",         # 恒源云 (gpushare.com)
    "happyapi",         # Happy API (happyapi.org)
    "heygen",           # HeyGen (heygen.com)
    "invideo",          # InVideo AI (invideo.io)
    "lovable",          # Lovable (lovable.dev)
    "monica",           # Monica AI (monica.im)
    "n8n",              # n8n (n8n.io)
    "nf_video",         # 银河录像局 (nf.video)
    "openrouter",       # OpenRouter (openrouter.ai)
    "opus",             # OpusClip (opus.pro)
    "runpod",           # RunPod GPU 云 (runpod.io)
    "runwayml",         # Runway (runwayml.com)
    "salad",            # SaladCloud (salad.com)
    "shadeform",        # Shadeform (shadeform.ai)
    "sider",            # Sider AI (sider.ai)
    "siliconflow",      # 硅基流动 (siliconflow.cn)
    "spliiit",          # Spliiit (spliiit.com)
    "suno",             # Suno AI (suno.com)
    "synthesia",        # Synthesia (synthesia.io)
    "together_ai",      # Together AI (together.ai)
    "tokenprice",       # TokenPrice 中转比价 (tokenprice.cc)
    "vast_ai",          # Vast.ai GPU 算力市场 (vast.ai)
    "volcengine",       # 火山引擎方舟 (volcengine.com)
    "webflow",          # Webflow (webflow.com)
    # --- 分区 6：海内外云主机、域名/SSL、代理 IP、指纹浏览器、接码与 eSIM（47 个）---
    "adspower",         # AdsPower (adspower.net)
    "airalo",           # Airalo eSIM (airalo.com)
    "aliyun",           # 阿里云 (aliyun.com)
    "bandwagonhost",    # 搬瓦工 BandwagonHost (bwh81.net)
    "bitbrowser",       # 比特浏览器 (bitbrowser.cn)
    "brightdata",       # Bright Data (brightdata.com)
    "cloudcone",        # CloudCone (cloudcone.com)
    "contabo",          # Contabo (contabo.com)
    "decodo",           # Decodo 原Smartproxy (decodo.com)
    "dmit",             # DMIT (dmit.io)
    "dolphin_anty",     # Dolphin{anty} (dolphin-anty.com)
    "esimdb",           # eSIMDB (esimdb.com)
    "esims_io",         # eSIMs.io (esims.io)
    "fivesim",          # 5sim 接码 (5sim.net)
    "gogetssl",         # GoGetSSL (gogetssl.com)
    "grizzlysms",       # GrizzlySMS (grizzlysms.com)
    "herosms",          # HeroSMS (hero-sms.com)
    "holafly",          # Holafly eSIM (esim.holafly.com)
    "hongshouzhi",      # 红手指 (gc.com.cn)
    "hostinger",        # Hostinger (hostinger.com)
    "iproyal",          # IPRoyal (iproyal.com)
    "juicysms",         # JuicySMS (juicysms.com)
    "ldcloud",          # 雷电云手机 (ldcloud.net)
    "linode",           # Akamai Linode (linode.com)
    "lunaproxy",        # LunaProxy (lunaproxy.com)
    "mobimatter",       # MobiMatter eSIM (mobimatter.com)
    "morelogin",        # MoreLogin (morelogin.com)
    "namecheap",        # Namecheap (namecheap.com)
    "namesilo",         # NameSilo (namesilo.com)
    "onlinesim",        # OnlineSim (onlinesim.io)
    "oxylabs",          # Oxylabs (oxylabs.io)
    "porkbun",          # Porkbun 域名 (porkbun.com)
    "proxy_seller",     # Proxy-Seller (proxy-seller.com)
    "qiniu",            # 七牛云 (qiniu.com)
    "racknerd",         # RackNerd (racknerd.com)
    "rainyun",          # 雨云 (rainyun.com)
    "saily",            # Saily eSIM (saily.com)
    "sms_man",          # SMS-Man (sms-man.com)
    "smspva",           # SMSPVA (smspva.com)
    "sunlogin",         # 向日葵 (sunlogin.oray.com)
    "tencent_cloud",    # 腾讯云 (cloud.tencent.com)
    "textverified",     # TextVerified (textverified.com)
    "todesk",           # ToDesk (todesk.com)
    "tradingview",      # TradingView (tradingview.com)
    "vultr",            # Vultr (vultr.com)
    "webshare",         # Webshare (webshare.io)
    "west_cn",          # 西部数码 (west.cn)
    "ziniao",           # 紫鸟浏览器 (ziniao.com)
    # --- 分区 7：海外游戏 Key、礼品卡、跨区比价雷达与加速器（32 个）---
    "allkeyshop",       # AllKeyShop (allkeyshop.com)
    "bitrefill",        # Bitrefill (bitrefill.com)
    "cheapshark",       # CheapShark (cheapshark.com)
    "codashop",         # Codashop (codashop.com)
    "coinsbee",         # Coinsbee (coinsbee.com)
    "driffle",          # Driffle (driffle.com)
    "eldorado",         # Eldorado.gg (eldorado.gg)
    "eneba",            # Eneba (eneba.com)
    "eshop_prices",     # eShop-Prices (eshop-prices.com)
    "fanatical",        # Fanatical (fanatical.com)
    "funpay",           # FunPay (funpay.com)
    "g2a",              # G2A (g2a.com)
    "g2g",              # G2G (g2g.com)
    "gamivo",           # Gamivo (gamivo.com)
    "ggsel",            # GGsel (ggsel.net)
    "gmg",              # Green Man Gaming (greenmangaming.com)
    "gog",              # GOG.com (gog.com)
    "humble",           # Humble Bundle (humblebundle.com)
    "instant_gaming",   # Instant Gaming (instant-gaming.com)
    "isthereanydeal",   # IsThereAnyDeal (isthereanydeal.com)
    "k4g",              # K4G (k4g.com)
    "kinguin",          # Kinguin (kinguin.net)
    "mtcgame",          # MTCGame (mtcgame.com)
    "offgamers",        # OffGamers (offgamers.com)
    "plati_market",     # Plati.market / Digiseller (plati.io)
    "qiyou_dms",        # 奇游 DMS 加速器 (dms.qiyou.cn)
    "royalcdkeys",      # RoyalCDKeys (royalcdkeys.com)
    "seagm",            # SEAGM (seagm.com)
    "steam_specials",   # Steam 官方特惠基准 (store.steampowered.com)
    "turgame",          # Turgame (turgame.com)
    "wmcentre",         # WMCentre (wmcentre.net)
    "z2u",              # Z2U (z2u.com)
]

# 已核实无可用货源 / 非虚拟商品工具 / 死链 / 纯企业 KYB 硬锁死的屏蔽清单（共 39 个，与 ENABLED_SOURCES 互斥并集 = 260）
EXCLUDED_SOURCES: dict[str, str] = {
    # 原已排除的基础设施/收款/免费权重源（5 个）
    "freemius": "开发者软件收银 MoR 基础设施，无通用可倒卖货源池",
    "paddle": "开发者软件收银 MoR 基础设施，无通用可倒卖货源池",
    "wise": "跨境汇款金融工具，非虚拟商品报价源",
    "payoneer": "跨境收款金融工具，非虚拟商品报价源",
    "civitai": "免费开源 AI 模型权重社区，公开 API 无可倒卖商品价差",
    # 实测非虚拟商品卖场（工具软件/评测索引/导购博客/众包/网盘/开发者数据 API，10 个）
    "anderro": "实测为 SaaS 商家联盟追踪软件（Affiliate Software），无任何商品目录",
    "affiliate_watch": "实测为联盟计划佣金评测索引目录，本身不售卖商品",
    "naifei": "实测主域 naifei.net 为 2024 年导购博客文章站点，无结构化商品目录（已有银河录像局/环球巴士/GamsGo）",
    "fiverr": "人工外包众包服务平台（非标准化虚拟商品），且强 CAPTCHA 拦截",
    "ctfile": "诚通网盘（传文件赚下载收益），非虚拟商品货源目录",
    "jisuapi": "开发者底层数据 API（驾驶证识别/火车查询/基站等），非可倒卖虚拟商品",
    "juhe": "开发者底层数据 API（身份证/手机停机核验等，话费接口限企业），非虚拟商品货源",
    "tianapi": "开发者天气/星座/新闻 API，非虚拟商品货源且无公开目录",
    "rapidapi": "海外开发者 API 集市，非消费者可倒卖虚拟商品且无公开目录",
    "aliyun_market": "企业云应用与底层接口市场，非个人可倒卖虚拟品且无公开目录",
    # 纯发卡收银 SaaS 工具壳（4 个）
    "catfk": "实测定位为 1.8% 费率卖家发卡收银 SaaS 工具，非上游公开货源池",
    "kuaifaka": "实测定位为卖家自动发卡收银 SaaS 工具，非上游公开货源池",
    "faka5188": "实测为寄售收银 SaaS 空白登录壳，非上游公开货源池",
    "qxwjs": "实测为虚拟卡密寄售收银 SaaS 工具，非上游公开货源池",
    # 死站 / 官方终止返佣 / 仅不可提现 Credits / 查重工具（4 个）
    "burstpro": "实测直连 DNS 解析失败 (NXDOMAIN)、代理断连，域名已彻底失效",
    "hetzner": "官方已于 2026 年中正式终止常规推荐返佣计划，官网原价无倒卖空间",
    "digitalocean": "官方推荐仅返不可提现 Cloud Credits，官网原价无个人倒卖空间",
    "paperyy": "论文查重工具（无公开商品目录，须线下谈 OEM 分站且存在合规边界）",
    # 海外纯企业 KYB / 欧盟 VAT 硬锁死平台（3 个）
    "reloadly": "纯 B2B 平台，官方条款明确拒绝个人及免费邮箱，须企业域名邮箱 + KYB 审核",
    "codeswholesale": "强制要求海外/欧盟企业营业执照与 VAT 税号，个人无法通过审核",
    "ezpin": "强制要求海外企业商业执照 + B2B 预存首充 $100+，个人无法开通",
    # 开发者 PaaS / 免费模型社区 / 建站工具 / CDN / 原始推理 API 文档（13 个）
    "coze": "扣子智能体开发平台，纯空白开发后台无商品目录",
    "liblib": "免费 AI 模型分享社区（类似 Civitai，主打免费模型下载），非商品货源",
    "tensorart": "海外 AI 模型绘图社区（类似 Civitai/Liblib）且 CF 403 拦截，非商品货源",
    "runninghub": "ComfyUI 工作流算力平台，返佣仅站内算力币不可提现，无商品列表",
    "dify": "开源 LLMOps 开发者工作流编排 SaaS（$590/$1590 企业云），非可倒卖虚拟商品",
    "vercel": "前端代码部署 PaaS 开发者平台，无公开商品目录",
    "shopify": "独立站建站工具 SaaS，无虚拟商品货源（页面仅营销示例网店）",
    "bunny_net": "开发者 CDN 按量计费（$0.01/GB），非可倒卖虚拟商品",
    "fal_ai": "原始开发者多模态推理 API 文档（无现金联盟，已被 DeepInfra/OpenRouter 覆盖）",
    "groq": "原始开发者 LPU 推理 API 文档（无现金联盟，已被 OpenRouter/Together AI 覆盖）",
    "fireworks_ai": "原始开发者推理 API 文档（无现金联盟，已被 OpenRouter/DeepInfra 覆盖）",
    "replicate": "原始开发者按秒 GPU 推理文档（无现金联盟，已被 RunPod/Vast.ai/Shadeform 覆盖）",
    "deepseek_api": "DeepSeek 官方开发者 API 文档（无现金联盟，已被 OpenRouter/硅基流动/HappyAPI 覆盖）",
}


# ==============================================================================
# 3. 公开前台展示与独立商品库策略（由 run_web.py 启动，与上游爬虫解耦）
# ==============================================================================
# - "monetized_only": 默认独立展示模式 —— 公开前台只展示你在工作台手工上架的独立商品(manual_db)
#                     以及下方显式配置了真实购买链接的 SHOP_LISTINGS / CPS_SOURCES，不往公网乱塞未筛选抓取数据
# - "preview_all"   : 仅限本地全量预览对照时使用
PUBLISH_MODE: str = "monetized_only"

# 如希望在代码里固定配置加价/跳转清单，可写在这里；平时推荐直接在 127.0.0.1:8889/storefront 界面维护
SHOP_LISTINGS: list[dict[str, object]] = []

# 纯佣金直跳参数（按 source_id 或域名配置推广参数，例如 {"nf_video": {"aff": "你的推广码"}}）
CPS_SOURCES: dict[str, dict[str, str]] = {}


# ==============================================================================
# 4. 自动化 API 密钥（如仅做拉取比价与展示，保持留空即可；需要自动调接口采购时再填写）
# ==============================================================================
API_SOURCES: dict[str, dict[str, str]] = {
    "fivesim": {"api_key": ""},
    "grizzlysms": {"api_key": ""},
    "zhanghaoya": {"extract_key": ""},
    "openrouter": {"api_key": ""},
    "happyapi": {"api_key": ""},
}

LOCAL_API_URL: str = "http://127.0.0.1:8317/v1"
LOCAL_API_KEY: str = ""
