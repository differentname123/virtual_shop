"""模块 2（短链解析）：直接改顶部 URL 运行，输出收信号码与短信正文（不碰发短信）。"""

from __future__ import annotations

from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.google_qr_sms.extractor import SmsExtractionError, extract_sms_sync
from tools.google_qr_sms.parser import classify_sms_target

# ==================== 直接改下面参数后运行 ====================
URL = "https://g.co/verify/uN4Gd5NL"
PROXY = "http://127.0.0.1:7891"  # 走美区代理；直连改为 None
KEEP_ALIVE_SECONDS = 0           # 0=解析完立即退出；需要保活等发短信时可改 90~180
DEBUG = False
# ===============================================================


def main() -> None:
    try:
        res = extract_sms_sync(
            URL,
            proxy=PROXY,
            keep_alive_seconds=KEEP_ALIVE_SECONDS,
            debug=DEBUG,
        )
    except SmsExtractionError as exc:
        print(f"[解析失败:{exc.code}] {exc.message}")
        raise SystemExit(1)

    target = classify_sms_target(res.recipient)
    print("收信号码:", res.recipient)
    print("短信正文:", res.body)
    print("号码判定:", ("✅ " if target.textverified_compatible else "⚠️ ") + target.hint)
    if target.send_to:
        print("美卡发信格式:", target.send_to)
    if res.keep_alive_state:
        print("页面保活结果:", res.keep_alive_state)


if __name__ == "__main__":
    main()
