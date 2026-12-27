import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.core.text_utils import strip_markdown_code_fence

try:
    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    VN_TZ = timezone(timedelta(hours=7))

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def format_time_vn(timestamp: int) -> str:
    """Định dạng Unix timestamp sang giờ Việt Nam (UTC+7), an toàn khi chạy trong Docker UTC."""
    dt = datetime.fromtimestamp(int(timestamp), tz=VN_TZ)
    return dt.strftime("%H:%M %d/%m/%Y")


def clean_plain_reminder(raw_text: str | None) -> str:
    """Làm sạch kết quả LLM thành văn bản thuần từng dòng tương thích với chatbot.js."""
    text = strip_markdown_code_fence(raw_text)
    if not text:
        return ""
    text = _HTML_TAG_RE.sub("", text)
    text = text.replace("**", "").replace("__", "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)
