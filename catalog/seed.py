# -*- coding: utf-8 -*-
"""写入首批跨品类扁平测试数据（涵盖封面图、纯色兜底、图文混排、表格、引用、代码块）：python -m catalog.seed [--reset]"""
from __future__ import annotations

import sys

from catalog.schema import Item
from catalog.store import ItemStore, StoreError, mask_mongo_uri, resolve_mongo_config

SAMPLE_ITEMS: list[Item] = [
    Item(
        slug="chatgpt-plus-solo",
        title="ChatGPT Plus 独立账号",
        summary="独立邮箱可改密 · 适合日常高频对话与写代码",
        cover="/static/images/cover-ai.svg",
        category="AI服务",
        tags=["自动交付", "个人独享", "月度"],
        price="¥38/月",
        price_value=38.0,
        currency="CNY",
        source_id="seed",
        url="https://example.com/go/chatgpt-plus-solo",
        content=(
            "> **注意事项**：需自备可访问 OpenAI 的网络环境；首登后建议及时修改密码；30天内非违规原因异常可联系处理。\n\n"
            "### 规格一览\n"
            "| 项目 | 说明 |\n"
            "| --- | --- |\n"
            "| 使用方式 | 独立邮箱 + 密码登录 |\n"
            "| 支持端 | 网页端 / iOS / Android 官方应用 |\n"
            "| 有效周期 | 30天 |\n\n"
            "### 使用步骤\n"
            "1. 购买后获取账号与邮箱凭证。\n"
            "2. 打开 [ChatGPT 官网](https://chatgpt.com) 登录并修改密码。\n"
            "3. 建议开启两步验证保护账号安全。\n\n"
            "支持联系：微信 `virtual_shop_help`"
        ),
    ),
    Item(
        slug="python-clean-guide",
        title="Python 工程化实战手册",
        summary="从项目结构到异步服务的系统梳理 · 附带全部示例代码",
        cover="/static/images/cover-book.svg",
        category="电子书",
        tags=["PDF / EPUB", "含示例源码", "即下即看"],
        price="¥19.9",
        price_value=19.9,
        currency="CNY",
        source_id="seed",
        url="https://example.com/go/python-clean-guide",
        content=(
            "> 包含 **PDF / EPUB** 双格式及配套示例源码，适合有基础 Python 语法的开发者阅读。\n\n"
            "### 为什么需要分层结构\n"
            "很多小项目后期难维护，往往不是语法问题，而是数据模型、页面渲染和外部接口全混在同一个脚本里。书里用一套极简的三层图拆解边界：\n\n"
            "![四层架构示意](/static/images/preview-book-arch.svg)\n\n"
            "### 版本参数\n"
            "| 属性 | 内容 |\n"
            "| --- | --- |\n"
            "| 文件格式 | PDF / EPUB / 源码压缩包 |\n"
            "| 总页数 | 约 240 页 |\n"
            "| 版本 | 2026 修订版 |\n\n"
            "### 示例片段预览\n"
            "```python\n"
            "from fastapi import FastAPI\n\n"
            "app = FastAPI()\n\n"
            "@app.get('/healthz')\n"
            "def healthz():\n"
            "    return {'status': 'ok'}\n"
            "```\n\n"
            "### 目录概览\n"
            "- 第一章：目录分层与依赖边界\n"
            "- 第二章：配置、日志与错误处理\n"
            "- 第三章：FastAPI 与 MongoDB 实战\n\n"
            "链接失效补发联系：`books@example.com`"
        ),
    ),
    Item(
        slug="json-format-tool",
        title="JSON 格式化与对比工具",
        summary="本地浏览器直接运行 · 数据不上传服务器",
        cover="",
        category="在线工具",
        tags=["免费", "免登录", "浏览器直用"],
        price="免费",
        price_value=0.0,
        currency="CNY",
        source_id="seed",
        url="https://example.com/go/json-format-tool",
        content=(
            "> 所有解析与对比都在本地浏览器完成，不会上传任何文本内容。\n\n"
            "### 界面效果预览\n"
            "粘贴原始压缩串后，右侧实时输出格式化结果与差异高亮：\n\n"
            "![工具界面预览](/static/images/preview-tool.svg)\n\n"
            "### 常用输入示例\n"
            "```json\n"
            "{\n"
            "  \"slug\": \"json-format-tool\",\n"
            "  \"price\": \"免费\",\n"
            "  \"tags\": [\"免登录\", \"浏览器直用\"]\n"
            "}\n"
            "```\n\n"
            "### 主要能力\n"
            "- 一键格式化、压缩、Unicode 转中文\n"
            "- 左右双栏结构差异高亮对比\n"
            "- 支持导出清洗后的 JSON 文件"
        ),
    ),
    Item(
        slug="sci-fi-anthology",
        title="深空回响 · 科幻短篇集",
        summary="十二篇独立成章的硬核宇宙故事 · 精校排版",
        cover="",
        category="小说",
        tags=["长篇完结", "精校排版", "多端阅读"],
        price="¥9.9 全集",
        price_value=9.9,
        currency="CNY",
        source_id="seed",
        url="https://example.com/go/sci-fi-anthology",
        content=(
            "> 全本约 **18 万字**，包含 TXT 与 EPUB 两种精校排版格式，手机与电纸书均可直接阅读。\n\n"
            "### 故事简介\n"
            "十二篇彼此独立又隐约呼应的短篇：当人类飞船跨越奥尔特星云后，最先收到的不是外星文明问候，而是三百年前自己发出的求救回波。\n\n"
            "### 试读节选（第一章《沉默的轨道站》）\n"
            "休眠舱玻璃上的霜花开始融化时，控制台只剩一盏琥珀色指示灯在规律闪烁。值班记录停在 2140 年的某个凌晨，上一任领航员在日志最后只留下了一句：**“别回头看地球，往信号源反向航行。”**\n\n"
            "### 收录篇目节选\n"
            "1. 《沉默的轨道站》\n"
            "2. 《第 14 次信号回传》\n"
            "3. 《休眠舱外》\n"
            "4. 《慢光速邮差》"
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
