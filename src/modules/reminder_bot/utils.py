import re

from src.core.text_utils import strip_markdown_code_fence
from src.core.timezone import APP_TZ, format_datetime_vn

# Alias giữ tương thích ngược cho toàn bộ module reminder_bot và tests
VN_TZ = APP_TZ

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def format_time_vn(timestamp: int) -> str:
    """Định dạng Unix timestamp sang giờ Việt Nam (Asia/Ho_Chi_Minh, UTC+7), an toàn khi chạy trong Docker."""
    return format_datetime_vn(int(timestamp), "%H:%M %d/%m/%Y")


def clean_plain_reminder(raw_text: str | None) -> str:
    """Làm sạch kết quả LLM thành văn bản thuần từng dòng tương thích với chatbot.js."""
    text = strip_markdown_code_fence(raw_text)
    if not text:
        return ""
    text = _HTML_TAG_RE.sub("", text)
    text = text.replace("**", "").replace("__", "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)
