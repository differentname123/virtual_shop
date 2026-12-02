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
# - "preview_all"   : 本地体验/对照模式 —— 你配置好的 SHOP_LISTINGS 置顶展示 + 其余活跃源商品照常展示
# - "monetized_only": 正式对外 Fail-Closed 模式 —— 只发布你在 SHOP_LISTINGS 里建好的加价品 + 已填推广码的 CPS_SOURCES，
#                     杜绝白送未变现流量
PUBLISH_MODE: str = "preview_all"

# 路线 1 · 己方平台（如链动小铺）加价商品清单（手动/未来 API 履约都在这里配置）：
# - 每个商品固定一个永久 slug（/p/<slug>），对买家隐藏上游商家与进货底价
# - upstream 支持单上游 "source_id:external_id" 或多上游主备切换 ["主源:id1", "备源:id2"]
# - auto_hide_when_oos=True 时，若绑定的全部上游均缺货/下架，同步时自动下线防超卖
# - 在工作台 http://127.0.0.1:8889 上点「复制上架代码」即可一键生成可直接粘贴进来的字典项！
#
# 完整示例：
# SHOP_LISTINGS: list[dict[str, object]] = [
#     {
#         "slug": "chatgpt-plus-30d",
#         "title": "ChatGPT Plus 官方月卡（质保30天）",
#         "category": "AI 订阅",
#         "sell_price": 139.0,
#         "currency": "CNY",
#         "billing_cycle": "monthly",
#         "buy_url": "https://你的链动小铺购买链接/xxx",
#         "upstream": ["ai_iq6:chatgpt-plus-monthly", "cccrad:gpt-plus"],
#         "summary": "正规独享官方订阅，下单后按指引兑换或代充，质保30天。",
#         "content": "### 商品说明\n- 质保30天稳定订阅\n- 需自备合规网络访问",
#         "tags": ["官方直充", "30天质保"],
#         "auto_hide_when_oos": True,
#         "min_margin_pct": 10.0,
#         "enabled": True,
#     },
# ]
SHOP_LISTINGS: list[dict[str, object]] = []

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
