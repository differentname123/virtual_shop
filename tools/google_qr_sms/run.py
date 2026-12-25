"""直接运行本文件即可解析 Google 验证短链接（可选一键通过 TextVerified 发短信）。

运行方式：
- 在 IDE 中直接点击运行本文件；或
- 终端执行：python tools/google_qr_sms/run.py
"""

from __future__ import annotations

from pathlib import Path
import sys

# 允许直接运行 `python tools/google_qr_sms/run.py` 或在子目录中运行，无需额外配置 PYTHONPATH
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.google_qr_sms.extractor import SmsExtractionError, extract_sms_sync
from tools.google_qr_sms.parser import classify_sms_target
from tools.google_qr_sms.textverified_sender import (
    TextVerifiedError,
    TextVerifiedSender,
    load_textverified_config,
)

# ==================== 直接在这里改参数后运行 ====================
URL = "https://g.co/verify/uN4Gd5NL"
PROXY = "http://127.0.0.1:7891"  # 建议与登录端保持同一美区代理；不走代理改为 None
KEEP_ALIVE_SECONDS = 0           # 仅测解析保持 0；实战发短信时可改 180 等待 Google 确认
DEBUG = False                    # 需要看跳转和按钮日志时改为 True

# 第二步发短信开关（默认 False 仅解析不扣钱；明天充完值配好 config.local.json 后改 True 即可自动发）
SEND_VIA_TEXTVERIFIED = False
AUTO_RENT_NEW_CARD = False       # False=只复用已有 1 天卡；True=没活跃卡时自动花 $2.00 租一张 1 天卡
# ===============================================================


def main() -> None:
    try:
        result = extract_sms_sync(
            URL,
            proxy=PROXY,
            keep_alive_seconds=KEEP_ALIVE_SECONDS,
            debug=DEBUG,
        )
    except SmsExtractionError as exc:
        print(f"[解析失败:{exc.code}] {exc.message}")
        raise SystemExit(1)

    target = classify_sms_target(result.recipient)
    print("收信号码:", result.recipient)
    print("短信正文:", result.body)
    print("号码判定:", ("✅ " if target.textverified_compatible else "⚠️ ") + target.hint)
    if target.send_to:
        print("美卡发信格式 (send_to):", target.send_to)

    if not SEND_VIA_TEXTVERIFIED:
        return

    if not target.textverified_compatible:
        print("[已拦截] 非美区目标号，已中止发信以防浪费余额。")
        raise SystemExit(2)

    sender = TextVerifiedSender(load_textverified_config(proxy=PROXY))
    try:
        dispatch = sender.send_sms(
            result.recipient,
            result.body,
            auto_rent=AUTO_RENT_NEW_CARD,
        )
    except TextVerifiedError as exc:
        print(f"[发信失败:{exc.code}] {exc.message}")
        raise SystemExit(1)

    print(
        f"[发信成功] reservation_id={dispatch.reservation_id} | sender={dispatch.sender_number or '-'} "
        f"| send_to={dispatch.send_to} | rented_new={dispatch.rented_new}"
    )


if __name__ == "__main__":
    main()
