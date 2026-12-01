# -*- coding: utf-8 -*-
"""写入首批跨品类扁平测试数据：python -m catalog.seed [--reset]"""
from __future__ import annotations

import sys

from catalog.schema import Item
from catalog.store import ItemStore, StoreError, mask_mongo_uri, resolve_mongo_config

SAMPLE_ITEMS: list[Item] = [
    Item(
        slug="chatgpt-plus-solo",
        title="ChatGPT Plus 独立账号",
        summary="独立邮箱可改密 · 适合日常高频对话与写代码",
        category="AI服务",
        tags=["自动交付", "个人独享", "月度"],
        price="¥38/月",
        url="https://example.com/go/chatgpt-plus-solo",
        content=(
            "> **注意事项**：需自备可访问 OpenAI 的网络环境；首登后建议及时修改密码；30天内非违规原因异常可联系处理。\n\n"
            "| 项目 | 说明 |\n"
            "| --- | --- |\n"
            "| 使用方式 | 独立邮箱 + 密码登录 |\n"
            "| 支持端 | 网页端 / iOS / Android 官方应用 |\n"
            "| 有效周期 | 30天 |\n\n"
            "### 使用步骤\n"
            "1. 购买后获取账号与邮箱凭证。\n"
            "2. 登录官方客户端并修改密码。\n"
            "3. 正常开始使用。\n\n"
            "联系支持：微信 `virtual_shop_help`"
        ),
    ),
    Item(
        slug="python-clean-guide",
        title="Python 工程化实战手册",
        summary="从项目结构到异步服务的系统梳理 · 附带全部示例代码",
        category="电子书",
        tags=["PDF / EPUB", "含示例源码", "即下即看"],
        price="¥19.9",
        url="https://example.com/go/python-clean-guide",
        content=(
            "> 包含 PDF、EPUB 双格式及配套 Git 示例仓库，适合有基础 Python 语法的开发者。\n\n"
            "| 属性 | 内容 |\n"
            "| --- | --- |\n"
            "| 文件格式 | PDF / EPUB / 源码压缩包 |\n"
            "| 总页数 | 约 240 页 |\n"
            "| 版本 | 2026 修订版 |\n\n"
            "### 目录概览\n"
            "- 第一章：目录分层与依赖边界\n"
            "- 第二章：配置、日志与错误处理\n"
            "- 第三章：FastAPI 与数据库实战\n\n"
            "链接失效补发联系：`books@example.com`"
        ),
    ),
    Item(
        slug="json-format-tool",
        title="JSON 格式化与对比工具",
        summary="本地浏览器直接运行 · 数据不上传服务器",
        category="在线工具",
        tags=["免费", "免登录", "浏览器直用"],
        price="免费",
        url="https://example.com/go/json-format-tool",
        content=(
            "> 所有解析与对比都在本地浏览器完成，不会上传任何文本内容。\n\n"
            "### 主要能力\n"
            "- 一键格式化、压缩、Unicode 转中文\n"
            "- 左右双栏结构差异高亮对比\n"
            "- 支持导出清洗后的 JSON 文件\n\n"
            "无需注册登录，点击上方按钮即可打开使用。"
        ),
    ),
    Item(
        slug="sci-fi-anthology",
        title="深空回响 · 科幻短篇集",
        summary="十二篇独立成章的硬核宇宙故事 · 精校排版",
        category="小说",
        tags=["长篇完结", "精校排版", "多端阅读"],
        price="¥9.9 全集",
        url="https://example.com/go/sci-fi-anthology",
        content=(
            "> 全本约 18 万字，支持 TXT / EPUB 多端阅读。\n\n"
            "### 内容简介\n"
            "收录十二篇围绕深空航行、时间信号与人工智能伦理展开的短篇故事，适合通勤或睡前独立阅读。\n\n"
            "### 收录篇目节选\n"
            "1. 《沉默的轨道站》\n"
            "2. 《第 14 次信号回传》\n"
            "3. 《休眠舱外》"
        ),
    ),
]


def seed_sample_items(store: ItemStore, reset: bool = False) -> int:
    """确保索引并幂等写入测试数据；reset=True 时先清空集合。"""
    store.ping()
    if reset:
        store.clear_collection()
    store.ensure_indexes()
    return store.upsert_items(SAMPLE_ITEMS)


def main() -> int:
    reset = "--reset" in sys.argv[1:]
    config = resolve_mongo_config()
    store = ItemStore(config=config)
    try:
        written = seed_sample_items(store, reset=reset)
        action = "重置并写入" if reset else "写入"
        print(
            f"[seed] 已{action} {written} 条数据到 "
            f"{mask_mongo_uri(config.uri)} / {config.db}.{config.collection}"
        )
        return 0
    except StoreError as exc:
        print(f"[seed] 写入失败：{exc}", file=sys.stderr)
        print(
            "[seed] 请检查 MongoDB 连接配置：可设置环境变量 VIRTUAL_SHOP_MONGO_URI，"
            "或复制 config.example.json 为 config.local.json 并填入 mongodb.uri。",
            file=sys.stderr,
        )
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
