import logging
import sys
from datetime import datetime

from src.core.config import settings
from src.core.timezone import APP_TZ


class _AppTimezoneFormatter(logging.Formatter):
    """Formatter luôn hiển thị mốc thời gian log theo múi giờ ứng dụng (Asia/Ho_Chi_Minh)."""

    def converter(self, timestamp: float | None):
        ts = timestamp if timestamp is not None else datetime.now(tz=APP_TZ).timestamp()
        return datetime.fromtimestamp(ts, tz=APP_TZ).timetuple()


def setup_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        _AppTimezoneFormatter(
            "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
        )
    )
    logging.basicConfig(
        level=settings.LOG_LEVEL,
        handlers=[handler],
        force=True,
    )

    # Giảm nhiễu từ thư viện bên thứ ba
    for name in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)