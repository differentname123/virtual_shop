# -*- coding: utf-8 -*-
"""
全站总配置文件（直接修改这里的 Python 变量，保存后重新运行 run.py 即可生效，无需任何命令行参数）。
"""
from __future__ import annotations

# ==============================================================================
# 1. 网站与基础环境
# ==============================================================================
SITE_TITLE: str = "Virtual Shop"
HOST: str = "0.0.0.0"
PORT: int = 8888

# 本地网络代理（如无需代理，改为 None 即可直连）
PROXY_URL: str | None = "http://127.0.0.1:7890"

# 本地内部选品与监控工作台（严格只绑定 127.0.0.1，不暴露上游成本给公网访客）
WORKBENCH_ENABLED: bool = True
WORKBENCH_HOST: str = "127.0.0.1"
WORKBENCH_PORT: int = 8889

# MongoDB 数据库连接（uri 留空时默认沿用 config.local.json 里的账号配置，或直接在此填写如 "mongodb://127.0.0.1:27017"）
MONGODB: dict[str, str] = {
    "uri": "",
    "db": "virtual_shop",
    "collection": "products",
}


# ==============================================================================
# 2. 后台自动拉取与上架同步（运行 run.py 时生效）
# ==============================================================================
AUTO_SYNC_ENABLED: bool = True            # True = 后台定时自动抓最新报价并更新到前台网页
AUTO_SYNC_ON_STARTUP: bool = False        # False = 启动瞬间秒开网页，到间隔后更新；True = 启动时立刻后台刷一轮
AUTO_SYNC_INTERVAL_MINUTES: int = 120     # 后台刷新间隔（分钟）
AUTO_SYNC_WORKERS: int = 4                # 并发抓取线程数
AUTO_SYNC_TIMEOUT_SECONDS: float = 25.0   # 单请求超时（秒）

# 当前启用的供货源头（直接在这里增删或加 `#` 注释即可控制要拉取哪些来源）
ENABLED_SOURCES: list[str] = [
    # 国内全网 AI 底价雷达 & 一手卡网
    "openprice",       # OpenPrice (ChatGPT/Claude/Gemini/Cursor 全网底价雷达)
    "aiapiprice",      # 别买贵 (国内发卡铺与中转雷达)
    "cccrad",          # CC 卡网 (ChatGPT Plus 官充 / Pro)
    "ai_iq6",          # IQ6 AI (GPT Go 埃及区 / Plus 官充)
    "qifeng_ai",       # 奇风 AI (Claude KYC 过认证一手站)
    "catcard",         # 猫咔 AI (Claude 过 KYC 普号 / 代过)
    "zhanghao66",      # 张号66 (Claude KYC / 官充 / Gemini 成品)
    # 海外高毛利激活码 & 正版软件
    "driffle",         # Driffle (Perplexity / LinkedIn / Notion 极低价激活码)
    "plati_market",    # Plati.market (Digiseller 海外自动发卡大市)
    "stacksocial",     # StackSocial (1~2折正版 Windows / AdGuard / 工具)
    # 免履约 CPS 合租联盟（配合下方 AFFILIATE_QUERY_PARAMS 填你的推广码赚钱）
    "nf_video",        # 银河录像局
    "goingbus",        # 环球巴士
    "gamsgo",          # GamsGo
    # API 自动化通道（可公开抓价；自动买号/提卡需在下方 API_SOURCES 填密钥）
    "fivesim",         # 5sim 接码
    "grizzlysms",      # GrizzlySMS 接码
    "zhanghaoya",      # 账号鸭 (OAuth2 邮箱/账号)
    "openrouter",      # OpenRouter (全球大模型统一 API)
    "happyapi",        # HappyAPI (老牌中转 API)
]


# ==============================================================================
# 3. 两条变现闭环配置（前台上架发布策略 + 链动小铺加价清单 + CPS 佣金参数）
# ==============================================================================
# 前台公开商品库发布模式：
# - "preview_all"   : 本地体验/对照模式 —— 手工独立库(manual_db) + SHOP_LISTINGS 置顶展示 + 其余活跃源商品预览展示
# - "monetized_only": 正式对外 Fail-Closed 模式 —— 只发布你在工作台「前台独立商品库」上架的商品(manual_db)、
#                     配好 buy_url 的 SHOP_LISTINGS 与已填推广码的 CPS_SOURCES，后台拉取绝不向公网投喂杂乱货源
PUBLISH_MODE: str = "preview_all"

# 路线 1 · 抽象化后的固定标准商品清单（买家只看这几款，接单后你在 8889 工作台点开看谁家有货且最便宜去买）
# - 每个商品固定一个永久 slug（/p/<slug>），对买家隐藏上游商家与进货底价
# - upstream 支持显式主备列表 ["主源:id1", "备源:id2"]；match 支持按关键词自动扫全网在库备选
# - buy_url 留空时默认【不会】发布到公网前台（防止未建品误跳）；你在链动小铺建好商品后填入购买链接，
#   再把上面 PUBLISH_MODE 改成 "monetized_only"，买家端 8888 就会立刻只展示这批精选标准品！
SHOP_LISTINGS: list[dict[str, object]] = [
    {
        "slug": "chatgpt-plus-official-1m",
        "title": "ChatGPT Plus 官方直充月卡（质保30天）",
        "category": "AI 订阅",
        "sell_price": 139.0,
        "currency": "CNY",
        "billing_cycle": "monthly",
        "buy_url": "",
        "upstream": ["cccrad:1", "ai_iq6:1", "zhanghao66:51", "qifeng_ai:1", "catcard:46"],
        "match": {"include_all": ["chatgpt|gpt", "plus", "官充|官方|直充"], "exclude": ["free", "日抛", "未接", "pro", "team", "半价资格"]},
        "summary": "正规独享官方订阅（非合租车位），新开或续费均可，质保30天。",
        "tags": ["官方直充", "30天质保"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 10.0,
        "enabled": True,
    },
    {
        "slug": "chatgpt-plus-account-1m",
        "title": "ChatGPT Plus 独享成品账号（质保月度订阅）",
        "category": "AI 订阅",
        "sell_price": 89.0,
        "currency": "CNY",
        "billing_cycle": "monthly",
        "buy_url": "",
        "upstream": ["zhanghao66:84", "cccrad:4"],
        "summary": "独立整号直接登录使用，质保当月订阅与封号风险。",
        "tags": ["独享成品", "月度质保"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 15.0,
        "enabled": True,
    },
    {
        "slug": "chatgpt-go-1m",
        "title": "ChatGPT Go 官方充值月卡（高性价比入门版）",
        "category": "AI 订阅",
        "sell_price": 39.0,
        "currency": "CNY",
        "billing_cycle": "monthly",
        "buy_url": "",
        "upstream": ["ai_iq6:7", "cccrad:8"],
        "match": {"include_all": ["chatgpt|gpt", "go"], "exclude": ["free", "普号", "plus", "gopay", "google", "pro", "日抛"], "min_price": 20.0},
        "summary": "官方充值入门级 Plus 替代套餐，适合轻中度日常使用，质保订阅期。",
        "tags": ["官方充值", "高性价比"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 15.0,
        "enabled": True,
    },
    {
        "slug": "claude-kyc-verify",
        "title": "Claude 账号过 KYC 身份认证服务",
        "category": "AI 订阅",
        "sell_price": 118.0,
        "currency": "CNY",
        "billing_cycle": "",
        "buy_url": "",
        "upstream": ["zhanghao66:762", "catcard:84", "qifeng_ai:31", "qifeng_ai:32"],
        "match": {"include_all": ["claude|kyc", "kyc|persona|门户"], "exclude": ["未过kyc", "legion", "人机邮箱", "free"], "min_price": 50.0},
        "summary": "解决 Claude 新号风控验证问题，支持卡密自助或代提认证链接。",
        "tags": ["KYC认证", "高成功率"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 12.0,
        "enabled": True,
    },
    {
        "slug": "claude-pro-1m",
        "title": "Claude Pro 官方直充月卡",
        "category": "AI 订阅",
        "sell_price": 168.0,
        "currency": "CNY",
        "billing_cycle": "monthly",
        "buy_url": "",
        "upstream": ["zhanghao66:46", "qifeng_ai:29", "qifeng_ai:30"],
        "match": {"include_all": ["claude", "pro"], "exclude": ["镜像", "周卡", "三人车", "free", "池", "api", "max"], "min_price": 100.0},
        "summary": "独享 Claude Pro 官方月度订阅（非多人共享镜像），写代码稳定主力。",
        "tags": ["官方直充", "独享月卡"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 10.0,
        "enabled": True,
    },
    {
        "slug": "gemini-pro-1m",
        "title": "Gemini Pro 1个月会员（独享 / 家庭席位）",
        "category": "AI 订阅",
        "sell_price": 38.0,
        "currency": "CNY",
        "billing_cycle": "monthly",
        "buy_url": "",
        "upstream": ["zhanghao66:513", "zhanghao66:16"],
        "match": {"include_all": ["gemini", "pro|family|家庭组"], "exclude": ["ultra", "free", "api", "无售后"], "min_price": 15.0},
        "summary": "可使用最新 Gemini 模型，提供独立成品或高稳席位方案。",
        "tags": ["Gemini Pro", "月度订阅"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 15.0,
        "enabled": True,
    },
    {
        "slug": "grok-plus-1m",
        "title": "Grok Plus 会员月卡",
        "category": "AI 订阅",
        "sell_price": 55.0,
        "currency": "CNY",
        "billing_cycle": "monthly",
        "buy_url": "",
        "match": {"include_all": ["grok", "plus|super"], "exclude": ["free", "普号", "api"], "min_price": 20.0},
        "summary": "X / Grok Plus 月度订阅，支持实时信息检索与编程对话。",
        "tags": ["Grok Plus", "月卡"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 15.0,
        "enabled": True,
    },
    {
        "slug": "perplexity-pro-1y",
        "title": "Perplexity Pro 1年订阅激活码（适合预囤卡密自动发）",
        "category": "AI 订阅",
        "sell_price": 15.0,
        "currency": "CNY",
        "billing_cycle": "yearly",
        "buy_url": "",
        "upstream": ["driffle:690806"],
        "summary": "1年期全球试用兑换激活码（成本约 $0.59 美元，建议提前备货导入链动小铺卡密库秒发）。",
        "tags": ["年卡激活码", "高毛利"],
        "auto_hide_when_oos": True,
        "min_margin_pct": 20.0,
        "enabled": True,
    },
]

# 路线 2 · 免建品 CPS 纯佣金联盟参数（不走链动小铺，点「前往查看」自动拼参数直接跳去对方官网成交）：
# 支持按 source_id（如 "nf_video"）或网址域名（如 "stacksocial.com"）匹配，留空字典则未启用 CPS 过滤。
# 示例：
# CPS_SOURCES: dict[str, dict[str, str]] = {
#     "nf_video": {"aff": "你的银河推广码"},
#     "goingbus": {"channelCode": "你的巴士渠道码"},
#     "gamsgo": {"share": "你的gamsgo邀请码"},
#     "stacksocial.com": {"aid": "你的stacksocial联盟ID"},
# }
CPS_SOURCES: dict[str, dict[str, str]] = {}

# 兼容旧字段：若你临时在 preview_all 模式想按原站链接快速覆写几个外跳地址，可写在这里；
# 正式加价商品建议统一写到上方 SHOP_LISTINGS。
CUSTOM_OUTBOUND_URLS: dict[str, str] = {}
AFFILIATE_QUERY_PARAMS: dict[str, dict[str, str]] = CPS_SOURCES


# ==============================================================================
# 4. 自动化 API 密钥（如仅做展示和跳转，以下全保持留空即可；需要自动调 API 再填）
# ==============================================================================
API_SOURCES: dict[str, dict[str, str]] = {
    "fivesim": {"api_key": ""},
    "grizzlysms": {"api_key": ""},
    "zhanghaoya": {"extract_key": ""},
    "openrouter": {"api_key": ""},
    "happyapi": {"api_key": ""},
}

# 可选：本地 AI 网关与工具配置
LOCAL_API_URL: str = "http://127.0.0.1:8317/v1"
LOCAL_API_KEY: str = ""
