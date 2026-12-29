from datetime import UTC, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

from src.core.config import settings

DEFAULT_TIMEZONE_NAME = "Asia/Ho_Chi_Minh"
_VN_FALLBACK_TZ = timezone(timedelta(hours=7))


def get_app_timezone(tz_name: str | None = None) -> tzinfo:
    """Trả về tzinfo chuẩn IANA (mặc định Asia/Ho_Chi_Minh), có fallback UTC+7 nếu thiếu tzdata."""
    name = (tz_name or settings.APP_TIMEZONE or DEFAULT_TIMEZONE_NAME).strip()
    try:
        return ZoneInfo(name)
    except Exception:
        if name.upper() == "UTC":
            return UTC
        return _VN_FALLBACK_TZ


APP_TZ: tzinfo = get_app_timezone()


def now_app() -> datetime:
    """Trả về thời điểm hiện tại theo múi giờ chuẩn của ứng dụng (Asia/Ho_Chi_Minh)."""
    return datetime.now(tz=APP_TZ)


def fromtimestamp_app(timestamp: int | float) -> datetime:
    """Chuyển đổi Unix timestamp (giây) sang datetime mang múi giờ chuẩn của ứng dụng."""
    return datetime.fromtimestamp(float(timestamp), tz=APP_TZ)


def format_datetime_vn(timestamp: int | float, fmt: str = "%H:%M %d/%m/%Y") -> str:
    """Định dạng Unix timestamp sang chuỗi ngày giờ theo múi giờ chuẩn ứng dụng (mặc định Asia/Ho_Chi_Minh)."""
    return fromtimestamp_app(int(timestamp)).strftime(fmt)
