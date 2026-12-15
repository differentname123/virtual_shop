# -*- coding: utf-8 -*-
"""验证控制台的网页壳。

真本事都在 ``tools.verify_account``：

    from tools.verify_account import verify_account
    r = verify_account(r"W:\\temp\\google_checkin_accounts\\xxx_gmail_com")
    r.passed, r.reason, r.evidence

这里只是把它包成一个网页（``python -m tools.verify_console``）。
"""
from tools.verify_account import VerifyResult, verify_account

__all__ = ["VerifyResult", "verify_account"]
