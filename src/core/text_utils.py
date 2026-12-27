import re
from typing import Any

_CODE_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?([\s\S]*?)\n?```\s*$")


def strip_markdown_code_fence(raw_text: str | None) -> str:
    """Loại bỏ markdown code fence bọc ngoài (nếu LLM lỡ sinh ra) và chuẩn hóa biên chuỗi."""
    cleaned = (raw_text or "").strip()
    match = _CODE_FENCE_RE.match(cleaned)
    if match:
        return match.group(1).strip()
    return cleaned


def clamp_text(text: str | None, max_len: int) -> str:
    """Chuẩn hóa khoảng trắng và cắt gọn văn bản theo giới hạn độ dài."""
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(normalized) <= max_len:
        return normalized
    if max_len <= 3:
        return normalized[:max_len]
    return normalized[: max_len - 3].rstrip() + "..."


def safe_int(value: Any, default: int = 0) -> int:
    """Chuyển đổi giá trị sang int an toàn, trả về default nếu None hoặc không hợp lệ."""
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def safe_float(value: Any, default: float = 0.0) -> float:
    """Chuyển đổi giá trị sang float an toàn, trả về default nếu None hoặc không hợp lệ."""
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
