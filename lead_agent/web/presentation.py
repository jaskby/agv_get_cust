from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo


SHANGHAI = ZoneInfo("Asia/Shanghai")
_PHONE_SEPARATOR = re.compile(r"[,，/;；\r\n]+")
_PHONE_FORMATTING = re.compile(r"[\s()（）\-]+")
SALES_STAGE_LABELS = {
    "pending": "待联系",
    "contacted": "已联系",
    "interested": "有意向",
    "quoting": "报价中",
    "won": "已成交",
    "deferred": "暂缓",
    "invalid": "无效客户",
}


def normalize_public_phone(value: object) -> str:
    """Return a conservative dialable value for one public phone number."""
    raw = "" if value is None else str(value).strip()
    if not raw:
        return ""
    first = _PHONE_SEPARATOR.split(raw, maxsplit=1)[0].strip()
    normalized = _PHONE_FORMATTING.sub("", first)
    if not re.fullmatch(r"\+?[0-9]+", normalized):
        return ""
    if normalized.startswith("+"):
        dial_value = normalized
    elif normalized.startswith("0"):
        dial_value = f"+86{normalized[1:]}"
    elif len(normalized) == 11:
        dial_value = f"+86{normalized}"
    else:
        dial_value = normalized
    digit_count = len(dial_value.removeprefix("+"))
    return dial_value if 7 <= digit_count <= 15 else ""


def format_local_datetime(value: object) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        return "—"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")


def sales_stage_label(value: object) -> str:
    stage = "" if value is None else str(value).strip()
    return SALES_STAGE_LABELS.get(stage, stage or "未知阶段")
