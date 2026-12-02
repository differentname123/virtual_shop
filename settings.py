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
    "driffle",         # Driffle (游戏/订阅/礼品卡)
    "plati_market",    # Plati.market (Digiseller 海外自动发卡)
    "stacksocial",     # StackSocial (正版软件 / 工具特惠)
    # 免履约 CPS 合租联盟
    "nf_video",        # 银河录像局
    "goingbus",        # 环球巴士
    "gamsgo",          # GamsGo
    # API 自动化通道
    "fivesim",         # 5sim 接码
    "grizzlysms",      # GrizzlySMS 接码
    "zhanghaoya",      # 账号鸭 (OAuth2 邮箱/账号)
    "openrouter",      # OpenRouter (全球大模型统一 API)
    "happyapi",        # HappyAPI (老牌中转 API)
]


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
