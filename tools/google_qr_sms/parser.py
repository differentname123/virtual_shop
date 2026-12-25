"""Pure stdlib parsers and validators for Google device-phone-verification SMS links.

Single source of truth (SSOT) for:
1. Input URL normalization & strict Google host allowlist validation.
2. Parsing ``sms:``, ``smsto:``, and Android ``intent:`` URIs.
3. Parsing Google Wiz ``batchexecute`` XSSI responses for the ``MTflnb`` RPC.
4. Classifying Google verification error and completion states.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

# Input upper bound prevents unbounded regex/memory work on malformed pastes.
MAX_INPUT_LENGTH = 4096

# Only Google verification hosts are allowed when launching a browser session,
# preventing SSRF or unintended navigation to arbitrary third-party URLs.
ALLOWED_INPUT_HOSTS = frozenset({"g.co", "accounts.google.com"})

# Allowed hosts/suffixes during browser navigation and subresource loading.
GOOGLE_NAV_HOSTS = frozenset(
    {
        "g.co",
        "accounts.google.com",
        "myaccount.google.com",
        "google.com",
        "www.google.com",
    }
)
GOOGLE_RESOURCE_SUFFIXES = (
    ".google.com",
    ".gstatic.com",
    ".googleapis.com",
    ".googleusercontent.com",
)

XSSI_PREFIX_RE = re.compile(r"^\)\]\}'\s*")
CHUNK_LEN_RE = re.compile(r"^(\d{1,9})\s*")

# Google RPC arrays sometimes start with flow markers (e.g. "consent", "generic",
# "v2", locale codes) instead of actual SMS body text; filter those out so we never
# report internal flow tokens as the SMS message.
NON_BODY_TOKEN_RE = re.compile(
    r"^(?:generic|consent|v2|zh-CN|zh-TW|zh|en-US|en|CN|US|[A-Z]{2,4}|\d+)$",
    re.IGNORECASE,
)

# TextVerified verified Google US shortcodes (official FAQ 2026-12-25).
US_GOOGLE_SHORTCODES = frozenset({"244444", "22000", "96831", "7664400"})

# Explicit completion patterns; negative phrasing is rejected first (Fail-Closed).
VERIFIED_URL_SEGMENTS = ("/complete", "/completed", "/success", "/verified")
NEGATIVE_COMPLETION_RE = re.compile(
    r"失败|未完成|未验证|尚未|错误|过期|failed|not verified|incomplete|expired|error",
    re.IGNORECASE,
)
POSITIVE_COMPLETION_LINE_RE = re.compile(
    r"(?:phone number verified|verification complete|your phone number is verified|"
    r"验证完成|验证成功|已完成验证|号码已验证|您的手机号已验证)[。.!！]?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SmsInstruction:
    """Authoritative SMS send instruction extracted from Google verification."""

    recipient: str
    body: str
    source: str  # "direct_uri" | "mtflnb" | "sms_uri" | "dom"
    raw_uri: str | None = None


@dataclass(frozen=True)
class SmsUriReading:
    """Result of inspecting a single ``sms:``, ``smsto:``, or ``intent:`` URI."""

    instruction: SmsInstruction | None = None
    partial_recipient: str | None = None
    issue: str = ""


@dataclass(frozen=True)
class SmsTargetClassification:
    """Single source of truth for whether a recipient is compatible with TextVerified US SIMs."""

    kind: str  # "us_shortcode" | "us_long_number" | "non_us_long_number" | "other_shortcode" | "invalid"
    textverified_compatible: bool
    send_to: str  # Pure digits expected by TextVerified API v2 POST /api/pub/v2/sms/send (empty if incompatible)
    hint: str


def classify_sms_target(recipient: str) -> SmsTargetClassification:
    """Classify an extracted SMS recipient and normalize it for TextVerified API v2.

    Fail-Closed: only verified Google US shortcodes (244444/22000/96831/7664400) and
    10-digit US/NANP long numbers (+1XXXXXXXXXX / XXXXXXXXXX) are marked compatible with
    TextVerified US SIM rentals, preventing wasted spend on Belgian (+32) or foreign shortcodes.
    """
    cleaned = clean_phone(str(recipient or ""))
    if not is_phone_like(cleaned):
        return SmsTargetClassification(
            kind="invalid",
            textverified_compatible=False,
            send_to="",
            hint="目标号码格式无效，无法发送",
        )

    digits = cleaned.lstrip("+")
    has_plus = cleaned.startswith("+")

    if not has_plus and digits in US_GOOGLE_SHORTCODES:
        return SmsTargetClassification(
            kind="us_shortcode",
            textverified_compatible=True,
            send_to=digits,
            hint=f"美区 Google 官方短码（{digits}），可直接通过 TextVerified 美区实卡发送",
        )

    # NANP / US 10-digit long number: +1NXXXXXXXXX, 1NXXXXXXXXX, or bare NXXXXXXXXX (N in 2-9).
    if len(digits) == 11 and digits.startswith("1") and digits[1] in "23456789":
        us_ten = digits[1:]
        return SmsTargetClassification(
            kind="us_long_number",
            textverified_compatible=True,
            send_to=us_ten,
            hint=f"美区 10 位长号（{us_ten}），可直接通过 TextVerified 美区实卡发送",
        )
    if not has_plus and len(digits) == 10 and digits[0] in "23456789":
        return SmsTargetClassification(
            kind="us_long_number",
            textverified_compatible=True,
            send_to=digits,
            hint=f"美区 10 位长号（{digits}），可直接通过 TextVerified 美区实卡发送",
        )

    if has_plus or len(digits) >= 9:
        return SmsTargetClassification(
            kind="non_us_long_number",
            textverified_compatible=False,
            send_to="",
            hint=(
                f"非美区国际长号（{cleaned}），TextVerified 美区实卡不可发；"
                "请确认登录阶段使用美国节点 + 无痕窗口 + 英文登录页（?hl=en-US）重新生成短链"
            ),
        )

    return SmsTargetClassification(
        kind="other_shortcode",
        textverified_compatible=False,
        send_to="",
        hint=(
            f"非美区短码（{cleaned}），不在 TextVerified 已验证美区 Google 短码列表中；"
            "请确认登录阶段使用美国节点 + 英文登录页（?hl=en-US）重新生成短链"
        ),
    )


def clean_phone(value: str) -> str:
    """Normalize formatting characters in a recipient number while preserving leading '+'."""
    return re.sub(r"[ ().\-]", "", value.strip())


def is_phone_like(value: Any) -> bool:
    """Validate whether a value looks like a real SMS recipient (shortcode or E.164).

    Requires 4-20 digits (covering 4-6 digit carrier shortcodes like 244444 as well as
    international E.164 numbers) so flow tokens like 'consent' are never mistaken for numbers.
    """
    if not isinstance(value, str):
        return False
    raw = value.strip()
    if not raw or len(raw) > 28:
        return False
    cleaned = clean_phone(raw)
    return bool(re.fullmatch(r"\+?[0-9]{4,20}", cleaned))


def normalize_input(raw: str) -> tuple[str, str]:
    """Validate and classify user input.

    Returns:
        ``(kind, normalized_value)`` where ``kind`` is ``"sms_uri"`` or ``"google_url"``.

    Raises:
        ValueError: If input is empty, malformed, or outside the Google verification allowlist.
    """
    if not isinstance(raw, str):
        raise ValueError("输入必须为字符串。")
    text = raw.strip()
    if not text or len(text) > MAX_INPUT_LENGTH:
        raise ValueError("输入为空或超过长度上限。")
    if re.search(r"[\x00-\x1f\x7f\\]", text):
        raise ValueError("输入包含非法控制字符。")

    lower = text.lower()
    if lower.startswith(("sms:", "smsto:", "intent:")):
        return "sms_uri", text

    if re.search(r"\s", text):
        raise ValueError("验证链接中不能包含空白字符。")

    # Google QR codes sometimes omit https:// and encode bare g.co/verify/<token>.
    if lower.startswith("g.co/"):
        text = "https://" + text

    parts = urlsplit(text)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError("仅支持 Google HTTPS 验证链接（g.co/verify/... 或 accounts.google.com/devicephoneverification/...）或短信链接。")

    host = parts.hostname.lower().rstrip(".")
    if host not in ALLOWED_INPUT_HOSTS or "@" in parts.netloc or parts.port not in (None, 443):
        raise ValueError("仅允许访问 Google 账号手机验证域名（g.co 或 accounts.google.com）。")

    path = parts.path.lower()
    if any(unquote(seg) in {".", ".."} for seg in path.split("/")):
        raise ValueError("链接路径包含非法跳转片段。")

    if host == "g.co" and re.match(r"^/verify/[^/]+", path):
        return "google_url", text
    if host == "accounts.google.com" and re.match(r"^/devicephoneverification(?:/|$)", path):
        return "google_url", text

    raise ValueError("请提供完整的 g.co/verify/... 短链接或 accounts.google.com/devicephoneverification/... 链接。")


def _extract_intent_fields(raw: str) -> tuple[str, str] | None:
    """Parse Android ``intent://...#Intent;scheme=sms;...;S.sms_body=...;end`` URIs."""
    lower = raw.lower()
    if not lower.startswith("intent:") or "#intent;" not in lower:
        return None
    before_hash, _, fragment = raw.partition("#")
    body_part = before_hash[len("intent:") :]

    params: dict[str, str] = {}
    for item in fragment.split(";"):
        if "=" in item:
            k, _, v = item.partition("=")
            params[k.strip()] = unquote(v)

    scheme = params.get("scheme", "").lower()
    if scheme not in ("sms", "smsto", "mms"):
        return None

    # Recipient may live in the authority/path after intent:// or in S.address.
    address = body_part.lstrip("/")
    if "?" in address:
        address_head, _, q = address.partition("?")
        query = parse_qs(q, keep_blank_values=True)
    else:
        address_head = address
        query = {}

    recipient = unquote(address_head.rstrip("/;")) or params.get("S.address", "")
    body = (
        params.get("S.sms_body")
        or params.get("S.body")
        or _first_query_body(query)
        or ""
    )
    return recipient, body


def _first_query_body(query: dict[str, list[str]]) -> str:
    for key, values in query.items():
        if key.lower() in ("body", "sms_body") and values:
            return values[0]
    return ""


def _extract_sms_fields(raw: str) -> tuple[str, str]:
    """Split recipient and body before unquoting so reserved chars inside body stay intact."""
    lower = raw.lower()
    if lower.startswith("intent:"):
        parsed = _extract_intent_fields(raw)
        if parsed is None:
            raise ValueError("非短信类 intent 链接")
        return parsed

    if lower.startswith("smsto:"):
        address, sep, text = raw[6:].partition(":")
        if sep and not re.search(r"[?&;]|/(?:sms_)?body=", address, re.IGNORECASE):
            return unquote(address.lstrip("/")), unquote(text)

    parts = urlsplit(raw)
    # Handle sms://+12025550123/&body=hello where recipient is in netloc and body in path.
    address = (parts.netloc + parts.path).lstrip("/")
    fields = re.split(r"[;/&](?:sms_)?body=", address, maxsplit=1, flags=re.IGNORECASE)
    recipient = unquote(fields[0].rstrip(";/"))
    query = parse_qs(parts.query, keep_blank_values=True)
    body = _first_query_body(query)
    if not body and len(fields) == 2:
        body = unquote(fields[1])
    return recipient, body


def parse_sms_uri(raw: str, *, source: str = "sms_uri") -> SmsUriReading:
    """Parse an ``sms:``, ``smsto:``, or Android ``intent:`` URI into an ``SmsUriReading``."""
    if not isinstance(raw, str) or not raw.lower().startswith(("sms:", "smsto:", "intent:")):
        return SmsUriReading()
    try:
        recipient_raw, body = _extract_sms_fields(raw)
    except ValueError as exc:
        return SmsUriReading(issue=f"短信链接格式异常：{exc}")

    recipient = clean_phone(recipient_raw)
    if not recipient and not body.strip():
        return SmsUriReading(issue="短信链接缺少接收号码和短信正文")
    if not recipient:
        return SmsUriReading(issue="短信链接缺少接收号码")
    if not is_phone_like(recipient):
        return SmsUriReading(issue="接收号码格式不支持，需要 4 至 20 位数字号码")
    if not body.strip():
        return SmsUriReading(issue="短信链接缺少短信正文", partial_recipient=recipient)

    return SmsUriReading(
        instruction=SmsInstruction(
            recipient=recipient,
            body=body,
            source=source,
            raw_uri=raw,
        )
    )


def _parse_xssi_by_byte_length(src: str) -> list[Any]:
    """Primary XSSI parser: slices chunks strictly by UTF-8 byte length prefix."""
    raw_bytes = src.encode("utf-8")
    total = len(raw_bytes)
    pos = 0
    chunks: list[Any] = []

    while pos < total:
        while pos < total and raw_bytes[pos] in (9, 10, 13, 32):  # \t \n \r space
            pos += 1
        if pos >= total:
            break

        head = raw_bytes[pos : pos + 16].decode("ascii", errors="ignore")
        match = CHUNK_LEN_RE.match(head)
        if not match:
            return []
        chunk_len = int(match.group(1))
        pos += len(match.group(0))

        while pos < total and raw_bytes[pos] in (10, 13):
            pos += 1
        if chunk_len <= 0 or pos + chunk_len > total:
            return []

        slice_bytes = raw_bytes[pos : pos + chunk_len]
        try:
            chunks.append(json.loads(slice_bytes.decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return []
        pos += chunk_len

    return chunks


def _parse_xssi_by_line(src: str) -> list[Any]:
    """Fallback XSSI parser: attempts JSON decoding line by line."""
    chunks: list[Any] = []
    for raw_line in src.splitlines():
        line = raw_line.strip()
        if not line or line.isdigit():
            continue
        if not line.startswith(("[", "{")):
            continue
        try:
            chunks.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return chunks


def parse_xssi_chunks(response_text: str) -> list[Any]:
    """Decode Google ``batchexecute`` XSSI-prefixed response into JSON chunks."""
    if not isinstance(response_text, str) or not response_text.strip():
        return []
    stripped = XSSI_PREFIX_RE.sub("", response_text, count=1)
    strict = _parse_xssi_by_byte_length(stripped)
    if strict:
        return strict
    return _parse_xssi_by_line(stripped)


def parse_mtflnb_response(response_text: str, *, rpc_id: str = "MTflnb") -> SmsInstruction | None:
    """Extract ``(recipient, body)`` from a Google ``batchexecute`` ``MTflnb`` response.

    Google's ``devicephoneverification`` consent page calls ``batchexecute?rpcids=MTflnb``
    and receives an XSSI envelope containing:
        ``[["wrb.fr", "MTflnb", "[\"<recipient>\",\"<body>\",...]", ...]]``

    Returns ``None`` if the response does not contain a complete, validated SMS pair.
    """
    chunks = parse_xssi_chunks(response_text)
    if not chunks:
        return None

    for chunk in chunks:
        if not isinstance(chunk, list):
            continue
        for item in chunk:
            if not isinstance(item, list) or len(item) < 3:
                continue
            if item[0] != "wrb.fr":
                continue
            if rpc_id and str(item[1]).lower() != rpc_id.lower():
                continue

            payload = item[2]
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except json.JSONDecodeError:
                    continue

            instruction = _extract_sms_from_rpc_payload(payload)
            if instruction is not None:
                return instruction
    return None


def _extract_sms_from_rpc_payload(payload: Any) -> SmsInstruction | None:
    """Extract validated ``(recipient, body)`` from decoded ``MTflnb`` inner payload."""
    if not isinstance(payload, list):
        return None

    strings = [v.strip() for v in payload if isinstance(v, str) and v.strip()]
    if len(strings) < 2:
        return None

    phone_raw = next((s for s in strings if is_phone_like(s)), None)
    if not phone_raw:
        return None

    body = next(
        (
            s
            for s in strings
            if s != phone_raw
            and not is_phone_like(s)
            and len(s) >= 2
            and not NON_BODY_TOKEN_RE.match(s)
        ),
        None,
    )
    if not body:
        return None

    return SmsInstruction(
        recipient=clean_phone(phone_raw),
        body=body,
        source="mtflnb",
    )


def is_google_error_page(current_url: str) -> bool:
    """Return True if Google redirected to an expired/error verification page."""
    path = urlsplit(current_url).path.lower()
    return "/devicephoneverification/error" in path or path.endswith("/error")


def is_google_verified_page(current_url: str, body_text: str = "") -> bool:
    """Return True only on explicit, unambiguous verification completion signals."""
    if is_google_error_page(current_url):
        return False
    if body_text and NEGATIVE_COMPLETION_RE.search(body_text):
        return False
    path = urlsplit(current_url).path.lower().rstrip("/")
    if path.endswith(VERIFIED_URL_SEGMENTS):
        return True
    if body_text:
        return any(
            POSITIVE_COMPLETION_LINE_RE.fullmatch(line.strip())
            for line in body_text.splitlines()
            if line.strip()
        )
    return False
