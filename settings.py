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

# 并行清洗打标与同品分组定时任务（独立锁运行，不阻塞上方采集循环；启动即处理库内历史数据，拉取后自动唤醒）
AUTO_CLASSIFY_ENABLED: bool = True        # 是否开启自动清洗打标分组定时任务
AUTO_CLASSIFY_INTERVAL_MINUTES: int = 15  # 定时巡检未打标数据的间隔（分钟）
AUTO_CLASSIFY_BATCH_SIZE: int = 30        # 单次发给大模型的去重标题数（建议 25~40）
AUTO_CLASSIFY_WORKERS: int = 2            # 大模型批量清洗并发批数
AUTO_CLASSIFY_MODEL_GROUP: str = "low"    # 默认模型组（仅传 low/medium/high 由网关调度，不指定具体模型）
AUTO_CLASSIFY_TIMEOUT_SECONDS: int = 180  # 单批大模型请求超时（秒）

# 当前启用的供货源头（73 个全量高价值/低价差/未完全重复货源；上游全量拉取不过滤，下游可在工作台按“自动化/可货源对接类型”筛选）
# 说明：其余 193 个已 100% 确认淘汰、纯官网原价及用户明确排除的中转站写入下方 EXCLUDED_SOURCES；遇盾/未配密钥源保持启用并如实落盘。
ENABLED_SOURCES: list[str] = [
    # --- 1. 聚合比价与卡网货源对接雷达（8 个，含大量链动小铺 wzyp/ldxp、16688 卡网、云猫、异次元可一键对接店）---
    "openprice",        # OpenPrice (openprice.club)
    "cardnav",          # 卡网大全 CardNav (cardnav.xyz)
    "aiapiprice",       # 别买贵 (aiapiprice.com)
    "quanqusou",        # 全渠搜 (quanqusou.com)
    "aiguangchang",     # AI 广场 (aiguangchang.cn)
    "gpuprice",         # GPU价网 (gpuprice.cn)
    "esims_io",         # eSIMs.io 全球 eSIM 比价 (esims.io)
    "apppricelens",     # AppPriceLens (apppricelens.com)
    # --- 2. 海外批发账号 / 批发邮箱（4 个）---
    "accsmarket",       # AccsMarket (accsmarket.com)
    "darkstore",        # DarkStore (dark.shopping)
    "firstmail",        # FirstMail (firstmail.ltd)
    "zhanghaoya",       # 账号鸭 (zhanghaoya.com)
    # --- 3. 全球全自动接码 API（8 个）---
    "fivesim",          # 5sim 接码 (5sim.net)
    "grizzlysms",       # GrizzlySMS (grizzlysms.com)
    "onlinesim",        # OnlineSim (onlinesim.io)
    "smspva",           # SMSPVA (smspva.com)
    "herosms",          # HeroSMS (hero-sms.com)
    "textverified",     # TextVerified (textverified.com)
    "juicysms",         # JuicySMS (juicysms.com)
    "sms_man",          # SMS-Man (sms-man.com)
    # --- 4. 海外/俄区低价多品类发卡、跨区礼品卡与软件 Key 集市（18 个）---
    "bitrefill",        # Bitrefill (bitrefill.com)
    "plati_market",     # Plati.market / Digiseller (plati.io)
    "wmcentre",         # WMCentre (wmcentre.net)
    "ggsel",            # GGsel (ggsel.net)
    "driffle",          # Driffle (driffle.com)
    "k4g",              # K4G (k4g.com)
    "mtcgame",          # MTCGame (mtcgame.com)
    "royalcdkeys",      # RoyalCDKeys (royalcdkeys.com)
    "g2g",              # G2G (g2g.com)
    "funpay",           # FunPay (funpay.com)
    "g2a",              # G2A (g2a.com)
    "eneba",            # Eneba (eneba.com)
    "kinguin",          # Kinguin (kinguin.net)
    "gamivo",           # Gamivo (gamivo.com)
    "coinsbee",         # Coinsbee (coinsbee.com)
    "seagm",            # SEAGM (seagm.com)
    "turgame",          # Turgame (turgame.com)
    "offgamers",        # OffGamers (offgamers.com)
    # --- 5. 海外软件终身买断 / 商业源码 / PLR 可转售素材 / 数字集市（12 个）---
    "stacksocial",      # StackSocial (stacksocial.com)
    "dealmirror",       # DealMirror (dealmirror.com)
    "codecanyon",       # CodeCanyon (codecanyon.net)
    "themeforest",      # ThemeForest (themeforest.net)
    "resellready",      # ResellReady PLR (resellready.co)
    "systemdigitalstudio",  # System Digital Studio (systemdigitalstudio.com)
    "idplr",            # IDPLR (idplr.com)
    "plr_me",           # PLR.me (plr.me)
    "gumroad",          # Gumroad Discover (gumroad.com)
    "appsumo",          # AppSumo (appsumo.com)
    "whop",             # Whop Marketplace (whop.com)
    "apsdai",           # 软代 (apsdai.com)
    # --- 6. 域名地板价 / SSL 批发 / 代理 IP / 性价比与高佣 VPS / eSIM 雷达（16 个）---
    "porkbun",          # Porkbun 域名 (porkbun.com)
    "gogetssl",         # GoGetSSL (gogetssl.com)
    "proxy_seller",     # Proxy-Seller (proxy-seller.com)
    "decodo",           # Decodo 原Smartproxy (decodo.com)
    "webshare",         # Webshare (webshare.io)
    "bandwagonhost",    # 搬瓦工 BandwagonHost (bwh81.net)
    "racknerd",         # RackNerd (racknerd.com)
    "dmit",             # DMIT (dmit.io)
    "contabo",          # Contabo (contabo.com)
    "iproyal",          # IPRoyal (iproyal.com)
    "saily",            # Saily eSIM (saily.com)
    "mobimatter",       # MobiMatter eSIM (mobimatter.com)
    "esimdb",           # eSIMDB (esimdb.com)
    "geopriced",        # GeoPriced (geopriced.com)
    "namecheap",        # Namecheap (namecheap.com)
    "namesilo",         # NameSilo (namesilo.com)
    # --- 7. 长尾多品类合租 & 可对接发卡单站 & 出海联盟（7 个）---
    "goingbus",         # 环球巴士 (goingbus.com)
    "gamsgo",           # GamsGo (gamsgo.com)
    "nf_video",         # 银河录像局 (nf.video)
    "kelie_faka",       # 可列卡网 (123456787kelie.top)
    "tuzifaka",         # 兔子发卡 (tuzifaka.net)
    "qifeng_ai",        # 奇风 AI (shop.qifeng-ai.com)
    "partnershare",     # PartnerShare (partnershare.net)
]

# 已 100% 确定淘汰及用户明确排除的 193 个数据源（保留审计记录，防止后续重复接入踩坑）
EXCLUDED_SOURCES: dict[str, str] = {
    # --- 1A. 非商品 / 假价格噪音 / 开发者按次接口 / 博客 / 仅 1~2 条口号残片（31 个）---
    "affiliate_watch": "非可售商品：联盟返佣目录（把推广佣金金额当价格）",
    "digistore24": "假价格噪音：官网宣传数字（$5.1B+）被误抓，非实际商品",
    "epidemic": "假价格噪音：官网宣传数字（$60,000）被误抓，非有效商品",
    "anderro": "非虚拟货源：联盟 SaaS 工具官网介绍页",
    "mbd": "非目标货源：仅抓到连载漫画章节且无有效售价",
    "qianxiquan": "无价目目录：仅抓到无价格品类名目（price=None）",
    "ziniao": "抓取无效：官网宣传页仅 1 条无价差标语",
    "bitbrowser": "抓取无效：官网常见问题页仅 1 条",
    "rainyun": "抓取无效：首页标语误抓 1 条，非完整云主机清单",
    "monica": "抓取无效：官网功能介绍页仅 1 条",
    "west_cn": "抓取无效：首页仅 1 条推荐（域名基准已有 Porkbun 900 档）",
    "runninghub": "抓取无效：仅 1 条黑五活动文案",
    "groq": "抓取无效：仅 1 条官网宣传页",
    "fal_ai": "抓取无效：仅 1 条官网占位价",
    "volcengine": "抓取无效：活动页仅 2 条促销词",
    "shopify": "非可倒卖货源：建站平台月费介绍页",
    "holafly": "抓取残留：仅抓到 2 条导航促销提示，未展开实际套餐",
    "spliiit": "抓取残留：仅抓到 1 条泛入口，合租已被 GoingBus/GamsGo 覆盖",
    "juhe": "开发者接口按次计费：国内 OCR/审核 API，非可倒卖虚拟商品",
    "jisuapi": "开发者接口按次计费：国内身份证/驾驶证识别 API，非可倒卖虚拟商品",
    "aliyun_market": "开发者底层接口市场，非可倒卖虚拟商品",
    "rapidapi": "开发者底层 API 市场，非可倒卖虚拟商品",
    "tianapi": "开发者底层接口站，非可倒卖虚拟商品",
    "paperyy": "论文查重服务（严格合规禁区，非可倒卖虚拟品）",
    "payoneer": "跨境银行开户 CPA，非商品货源",
    "wise": "跨境汇款开户 CPA，非商品货源",
    "civitai": "开源免费模型社区，无付费商品目录",
    "naifei": "主域为 WordPress 导购博客，无真实商品目录",
    "qiniu": "国内云存储/流量基础单价，无倒卖空间",
    "bunny_net": "CDN 基础流量透明计费，无倒卖空间",
    "replicate": "海外按秒底层 GPU 算力计费文档，非可转售货源",
    # --- 1B. 国内餐饮红海 / 淘宝客外卖拉新 / 知识付费专栏 / 云手机远控 / 需登传统数卡池（38 个）---
    "kaquanjishi": "国内餐饮券红海（肯德基/麦当劳等日用红海，无信息差）",
    "kaquanwang": "国内权益红海（0.01 引流教程且商家 100% 与 kaquanjishi 重复）",
    "alimama": "国内淘客 CPS 联盟（需登录授权，主做淘宝实物/大众券）",
    "jd_union": "国内京东联盟（需登录授权，主做京东 CPS）",
    "pdd_jinbao": "国内拼多多多多进宝（需登录授权，虚拟卡券风控严）",
    "dataoke": "国内淘客选品库（需登录，无差异化虚拟品）",
    "tuiquanke": "国内淘客 CPS 选品库（需登录）",
    "haojingke": "国内好京客淘客返佣（需登录授权）",
    "jutuike": "国内聚推客外卖/电影拉新 CPS（需登录且属红海大众券）",
    "yzcps": "国内云瞻霸王餐/外卖 CPS（需登录且属本地生活红海）",
    "fengxiaotui": "国内网盘/应用拉新平台（需登录）",
    "lingyang": "国内推客任务平台（无免登公开 API）",
    "qingchuang": "国内轻创任务平台（无免登公开列表）",
    "rentuibang": "国内任推邦网盘拉新（需登录）",
    "xingzi": "国内短剧/小说推客平台（需登录）",
    "ctfile": "诚通网盘下载 CPA（需登录）",
    "ali1688": "1688 虚拟类目（强登录与滑块拦截且属国内红海货盘）",
    "csdn": "国内 IT 课程分销（无价差，难自动化）",
    "geektime": "国内极客时间课程（HTTP 451 且无倒卖优势）",
    "imooc": "国内慕课网课程（JS 混淆拦截且无价差）",
    "htknow": "国内知识付费分销（需登录）",
    "xiaobot": "国内小报童专栏（需登录）",
    "xiaoe": "国内小鹅通知识店铺 SaaS（需登录）",
    "zsxq": "国内知识星球 CPS（需登录）",
    "hongshouzhi": "国内红手指云手机官网透明价，无目录价差",
    "ldcloud": "国内雷电云手机官网透明价，无目录价差",
    "sunlogin": "国内向日葵远程控制官网透明价，无倒卖空间",
    "todesk": "国内 ToDesk 远程控制官网透明价，无倒卖空间",
    "bfsup": "国内传统数卡后台（需登录，主营红海日用视频/餐饮权益）",
    "lcsup": "国内传统数卡后台（需登录，主营红海日用权益）",
    "wanmahui": "国内万码惠数卡中心（需商户登录）",
    "yikequanyi": "国内易客权益后台（强跳 /login，主营红海权益）",
    "catfk": "国内发卡寄售 SaaS 平台，非直接低价货源",
    "faka5188": "国内发卡 SaaS 壳（Vite 空壳需登录）",
    "kuaifaka": "国内卖家寄售工具 SaaS（需登录）",
    "onepvf": "国内轻舟寄售 SaaS（需登录）",
    "qxwjs": "国内千寻网寄售 SaaS（需登录）",
    "qiyou_dms": "国内奇游加速器分销后台（需登录）",
    # --- 1C. 纯欧美区 PC/主机游戏店与游戏打赏（打不过国区 Steam，12 个）---
    "allkeyshop": "纯欧美 PC/主机游戏 Key 比价雷达，欧元价打不过国区 Steam",
    "cheapshark": "纯欧美 Steam/GOG 等游戏折扣雷达，美元价打不过国区",
    "eshop_prices": "Switch 跨区比价（国内工具已泛滥且极卷）",
    "gog": "纯欧美正版游戏原价商城，无国区价格优势",
    "steam_specials": "Steam 美元区特惠基准，高于国区常态价无倒卖空间",
    "instant_gaming": "纯欧美 PC 游戏 Key 站，欧元定价无价格优势",
    "humble": "欧美游戏慈善包精选，无明显转卖利润",
    "gmg": "Green Man Gaming 欧美正版游戏 Key 站，且已被 CheapShark 覆盖",
    "fanatical": "欧美正版游戏捆绑包站（CF 403 且打不过国区）",
    "isthereanydeal": "欧美正版游戏全网打折雷达，无国区价格优势",
    "eldorado": "美欧服游戏代练账号市场（含分类错位且非通用高需虚拟品）",
    "z2u": "当前公开接口仅抓到 Steam 主页随机打赏/等级提升，非高毛利核心货源",
    # --- 1D. 个人 100% 进不去的企业 KYB/VAT 硬墙 + 死站/SSL 损坏 + 纯联盟登录后台（23 个）---
    "codeswholesale": "强制海外/欧盟企业营业执照与 VAT 税号，个人 100% 无法通过",
    "ezpin": "强制企业商业执照 + 首次预存充值，个人 100% 无法开通",
    "reloadly": "纯 B2B 平台明确拒绝个人，须企业邮箱 + KYB 审核",
    "fulu": "头部企业级数字权益 API 池（需企业资质且返回 HTTP 405）",
    "chengquan": "企业级数字权益 API 池（需企业资质）",
    "kashangyun": "企业级数字权益 API 池（需企业资质）",
    "ofcard": "企业级数字权益 API 池（且当前证书过期）",
    "quancangyun": "企业级数字权益 API 池（需企业资质）",
    "supcn": "企业级数字权益 API 池（需企业资质）",
    "laohugua": "企业级数字权益 API 池（且当前证书过期）",
    "feedov": "SSL 证书过期且旧域名超时（死站）",
    "boundlessplr": "服务器主动断连（死站）",
    "freemius": "海外开发者 MoR 后台返回 HTTP 520（非公开货源）",
    "yiquanyi": "商城端长期 502/504 且需企业权限",
    "lunaproxy": "当前出口长期连接失败（unreachable）",
    "awin": "海外纯联盟后台（无免登公开商品目录）",
    "cj": "海外纯联盟后台（无免登公开商品目录）",
    "clickbank": "海外纯联盟后台（无免登公开商品目录）",
    "impact": "海外纯联盟后台（无免登公开商品目录）",
    "jvzoo": "海外纯联盟后台（无免登公开商品目录）",
    "paddle": "海外支付 MoR/联盟后台（无公开目录）",
    "partnerstack": "海外纯联盟后台（无免登公开商品目录）",
    "warriorplus": "海外纯联盟后台（CF 403 且无免登公开目录）",
    # --- 2. 实测 85%~100% 几乎完全是别人已有站的重复（23 个）---
    "aibijia": "实测 92.2% 商品与 openprice/cardnav/aiapiprice 重复（仅 16 条残余）",
    "shadeform": "实测 95.1% GPU 型号被 gpuprice 覆盖，独有仅 14 条老卡",
    "tehuio": "实测 100.0% 已被核心聚合池覆盖",
    "ai_iq6": "实测 100.0% 已被核心聚合池（openprice/aiapiprice）覆盖",
    "ai302": "实测 100.0% 公开模型已被 OpenRouter 对齐，且站级已被 TokenPrice 收录",
    "aixuvo": "实测 98.8% 商品（含各国批号）已被 cardnav/openprice 收录",
    "aisou_pro": "实测 93.8% 商品已被 aiapiprice/openprice/cardnav 收录（仅余 2 条教程）",
    "catcard": "实测 91.3% 商品已被核心聚合池收录",
    "salad": "实测 92.9% 实例已被 gpuprice 收录同店价格",
    "runpod": "实测 91.5% 实例已被 gpuprice 收录同店价格",
    "vast_ai": "实测 91.4% 实例已被 gpuprice 收录同店价格",
    "dalooai": "实测 86.5% 被核心聚合池覆盖，且与张号66高度同源",
    "onlyai": "实测 88.6% 被核心聚合池覆盖，且与张号66高度同源",
    "zhanghao66": "实测 89.2% 被 aiapiprice/openprice 覆盖",
    "xxxyan": "实测 88.5% 被 openprice/quanqusou 覆盖",
    "airalo": "实测 87.1% 套餐与目的地已被 eSIMs.io 覆盖",
    "cccrad": "实测 85.7% 已被 openprice/aiapiprice 覆盖",
    "aliyun_bailian": "实测与 aliyun 抓取同一通用活动页，100% 重复且无价差",
    "ldxp": "单站遇 WAF 需登录，但 openprice/aiapiprice/quanqusou 已直接收其 2,108 条商品",
    "ccdawang": "单站遇 CF 盾 0 条，但 aiapiprice/quanqusou 已收录其报价",
    "burstpro": "域名 DNS 失效，且 aiguangchang 已收录其报价",
    "closeai": "单站需登录 0 条，且 tokenprice 已收录",
    "tencent_cloud": "单站 JS 挑战 0 条，且 gpuprice 已收录（且国内云透明原价无差价）",
    # --- 3. 无竞争力单一品牌官网透明原价页 & 国内透明正版零售（用户可自购，无价差意义，57 个）---
    "webflow": "单一品牌官网透明订阅原价，用户可自购无倒卖空间",
    "envato": "单一素材站官网透明订阅原价，无倒卖空间",
    "tradingview": "单一品牌官网透明原价，无跨境价差",
    "invideo": "单一 AI 视频官网透明原价（含误抓噪音），无明显套利空间",
    "elevenlabs": "单一语音 AI 官网透明原价，且聚合/GamsGo 已有低价方案",
    "proton": "单一隐私工具官网透明原价，无信息差",
    "hellorf": "站酷海洛国内企业正版图库高价透明官网，无倒卖空间",
    "bitwarden": "单一密码管理器官网透明低价，无倒卖利润",
    "morelogin": "国内指纹浏览器官网透明价，客户可直购",
    "dolphin_anty": "指纹浏览器官网透明价，受众窄无差价",
    "adspower": "国内指纹浏览器官网透明价，客户可直购",
    "suno": "单一音乐 AI 官网透明原价，成品/合租已被聚合池覆盖",
    "runwayml": "单一视频 AI 官网透明原价，合租已被银河录像局/聚合覆盖",
    "n8n": "单一工作流 SaaS 官网 EUR 原价，开源可自建无差价",
    "descript": "单一剪辑 SaaS 官网原价，无倒卖价值",
    "apify": "爬虫平台官网透明计费项，属工具非倒卖货源",
    "opus": "单一 AI 剪辑官网原价，无差价",
    "lovable": "单一 AI 编程官网原价，无差价",
    "heygen": "单一数字人官网原价，低价款已被卡网聚合覆盖",
    "framer": "单一建站工具官网原价，无差价",
    "setapp": "正版 Mac 订阅官网原价 $14.99，无优势",
    "vultr": "海外主流云官网透明标价，用户可自购无价格优势",
    "linode": "Akamai Linode 官网透明标价，无价格优势",
    "digitalocean": "DigitalOcean 官网透明标价，无价格优势",
    "hetzner": "Hetzner 官网透明标价，注册风控极严难转售",
    "cloudcone": "常规低端 VPS 官网标价 6 条残片，无稀缺性",
    "hostinger": "海外虚拟主机官网高价套餐 1 条，无吸引力",
    "aliyun": "国内阿里云官网透明活动页，用户可直购无差价",
    "baidu_cloud": "国内百度智能云官网透明价，用户可直购无差价",
    "deepseek_api": "DeepSeek 官方开放平台透明定价，无中间加价空间",
    "fireworks_ai": "海外推理官网透明算力宣传价 5 条，已有 GPUPrice 覆盖",
    "dify": "Dify 企业版官网 $590/$1590 透明价，无倒卖需求",
    "lizhi": "国内数码荔枝正版软件官网透明零售价，淘宝/官网同价无差价",
    "mairuan": "国内麦软网正版软件官网透明零售价，认知透明无加价空间",
    "aiviy": "国内艾维商城代理软件官网零售价 5 条，无套利价差",
    "adguard": "单一软件官网原价页（且无结构化价格；StackSocial 常有 1 折终身版）",
    "adobe": "Adobe 官网高价正版订阅页（WAF 403，且低价方案已有卡网代开）",
    "artlist": "正版音视频素材官网原价（CF 403）",
    "brightdata": "企业级代理官网透明价（无公开低价货盘）",
    "canva": "Canva 官网正版原价页（CF 403，团队席位已有卡网低价）",
    "codashop": "官方标准直充原价渠道，无明显套利空间",
    "coze": "扣子国内官网计费页，无公开目录价差",
    "creativemarket": "正版设计素材官网原价（CF 403）",
    "fiverr": "海外人工外包自由职业平台（验证码拦截且非标准化虚拟品）",
    "gamma": "Gamma 官网正版原价页（CF 403）",
    "gaoding": "稿定设计国内官网原价页（JS 挑战）",
    "gpushare": "恒源云官网（需登录，且 GPUPrice 已覆盖其核心机型公开比价）",
    "liblib": "哩布哩布国内官网透明计费页，无倒卖差价",
    "oxylabs": "企业级住宅代理官网原价页，个人无明显差价",
    "shutterstock": "Shutterstock 正版图库官网高价页（403）",
    "sider": "Sider AI 官网正版原价页（CF 403）",
    "surfshark": "Surfshark VPN 官网原价页，无稀缺货源优势",
    "synthesia": "Synthesia 官网企业高价数字人页，无目录价",
    "tensorart": "Tensor.Art 官网（CF 403 且算力对比已被覆盖）",
    "ui8": "正版 UI 素材官网原价页（CF 403）",
    "vercel": "Vercel 前端云官网原价页，无倒卖需求",
    "apsgo": "国内软购商城（PoW 反爬，且同属国内透明正版软件零售无价差）",
    # --- 4. 用户明确排除：AI API 中转站与按 Token 计价模型推理接口（9 个）---
    "tokenprice": "用户明确排除：纯 AI API 中转站倍率榜（不做中转站赛道）",
    "openrouter": "用户明确排除：大模型 API 按 Token 路由计价基准（不做中转/Token 赛道）",
    "happyapi": "用户明确排除：AI API 中转站（不做中转站赛道）",
    "aihubmix": "用户明确排除：AI API 中转站（不做中转站赛道）",
    "api2d": "用户明确排除：AI API 中转站（不做中转站赛道）",
    "dmxapi": "用户明确排除：AI API 中转站（不做中转站赛道）",
    "deepinfra": "用户明确排除：大模型按 Token 计价推理 API（不做 API/Token 赛道）",
    "together_ai": "用户明确排除：大模型按 Token 计价推理 API（不做 API/Token 赛道）",
    "siliconflow": "用户明确排除：国内大模型按 Token 计价推理 API（不做 API/Token 赛道）",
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

# 纯佣金直跳参数（按 source_id 或域名配置推广参数；推荐直接在 127.0.0.1:8889/automation 保存到 config.local.json，实时热生效）
CPS_SOURCES: dict[str, dict[str, str]] = {}


# ==============================================================================
# 4. 自动化 API 密钥（推荐直接在 127.0.0.1:8889/automation 填入并保存到 config.local.json，避免明文进代码）
# ==============================================================================
API_SOURCES: dict[str, dict[str, str]] = {
    "fivesim": {"api_key": ""},
    "grizzlysms": {"api_key": ""},
    "onlinesim": {"api_key": ""},
    "smspva": {"apikey": ""},
    "gogetssl": {"user": "", "pass": ""},
    "proxy_seller": {"api_key": ""},
    "zhanghaoya": {"extract_key": ""},
    "herosms": {"api_key": ""},
    "sms_man": {"token": ""},
    "textverified": {"api_key": ""},
    "juicysms": {"api_key": ""},
}

LOCAL_API_URL: str = "http://127.0.0.1:8317/v1"
LOCAL_API_KEY: str = ""
