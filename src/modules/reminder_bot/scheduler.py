import logging
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from src.modules.reminder_bot.schemas import ArmState
from src.modules.reminder_bot.utils import VN_TZ

logger = logging.getLogger(__name__)

SMOOTH = 1.0
RED_URGENT_THRESHOLD_HOURS = 8
ORANGE_URGENT_THRESHOLD_HOURS = 16

MIN_SAFETY_BUFFER_SEC = 3600      # Đệm an toàn ít nhất 1 giờ trước hạn đóng
DEFAULT_QUIZ_DURATION_SEC = 1800  # Ước lượng 30 phút khi Moodle quiz_timelimit == 0
BREAK_TIME_SEC = 900              # Nghỉ giải lao 15 phút giữa các quiz
WAKE_HOUR = 8                     # 08:00 giờ Việt Nam
SLEEP_HOUR = 22                   # 22:00 giờ Việt Nam

# Định nghĩa 5 "Arms" (chiến lược Multi-Armed Bandit)
STRATEGIES: dict[int, dict[str, float]] = {
    1: {"w_time": 0.8, "w_missed": 0.2},  # Ưu tiên Thời gian
    2: {"w_time": 0.7, "w_missed": 0.3},  # Hơi ưu tiên Thời gian
    3: {"w_time": 0.5, "w_missed": 0.5},  # Cân bằng
    4: {"w_time": 0.3, "w_missed": 0.7},  # Hơi ưu tiên Thói quen (bỏ lỡ quiz)
    5: {"w_time": 0.2, "w_missed": 0.8},  # Ưu tiên Thói quen
}


def choose_best_arm(
    arms_state: list[ArmState] | list[dict[str, Any]],
) -> tuple[int, dict[str, float]]:
    """
    Chọn Arm tốt nhất cho user dựa trên Thompson Sampling Beta(alpha, beta).
    An toàn trước dữ liệu alpha/beta <= 0, armid ngoài phạm vi 1..5 hoặc danh sách rỗng.
    """
    best_arm_id = -1
    max_sample_value = -1.0

    for arm in arms_state or []:
        if isinstance(arm, ArmState):
            arm_id = arm.armid
            alpha = arm.alpha
            beta = arm.beta
        elif isinstance(arm, dict):
            arm_id = arm.get("armid")
            alpha = arm.get("alpha")
            beta = arm.get("beta")
        else:
            continue

        if arm_id not in STRATEGIES:
            logger.warning("Ignoring unknown bandit armid=%r", arm_id)
            continue

        try:
            alpha_f = float(alpha)
            beta_f = float(beta)
        except (TypeError, ValueError):
            logger.warning("Ignoring bandit armid=%r with non-numeric alpha/beta", arm_id)
            continue

        if alpha_f <= 0 or beta_f <= 0 or not np.isfinite(alpha_f) or not np.isfinite(beta_f):
            logger.warning(
                "Ignoring bandit armid=%r with invalid alpha=%r beta=%r",
                arm_id,
                alpha,
                beta,
            )
            continue

        sample = float(np.random.beta(alpha_f, beta_f))
        if sample > max_sample_value:
            max_sample_value = sample
            best_arm_id = int(arm_id)

    # Mặc định dùng Arm 3 (Cân bằng) nếu không có arm hợp lệ nào
    if best_arm_id not in STRATEGIES:
        best_arm_id = 3

    return best_arm_id, STRATEGIES[best_arm_id]


def compute_quiz_priority(
    time_close: int,
    missed_count: int,
    total_quizzes: int,
    time_now: int,
    w_time: float,
    w_missed: float,
) -> tuple[float, int]:
    """Tính điểm ưu tiên quiz và mức độ khẩn cấp (-1: white, 0: orange, 1: red)."""
    time_left_sec = max(time_close - time_now, 0)
    time_left_hours = time_left_sec / 3600.0
    max_time_window_hours = 72.0

    t = min(time_left_hours, max_time_window_hours)
    time_urgency = 1.0 - (t / max_time_window_hours)

    safe_total = max(0, int(total_quizzes))
    safe_missed = max(0, int(missed_count))
    if safe_total > 0:
        safe_missed = min(safe_missed, safe_total)

    missed_score = (safe_missed + SMOOTH) / (safe_total + 2 * SMOOTH)
    missed_score = max(0.0, min(1.0, missed_score))

    bonus = 0.0
    severity_level = -1  # white alert (normal)
    if time_left_hours <= RED_URGENT_THRESHOLD_HOURS:
        bonus = 0.15
        severity_level = 1  # red alert (high)
    elif time_left_hours <= ORANGE_URGENT_THRESHOLD_HOURS:
        bonus = 0.10
        severity_level = 0  # orange alert (medium)

    score = w_time * time_urgency + w_missed * missed_score + bonus
    return score, severity_level


def find_next_slot(
    start_search_ts: int,
    time_close_ts: int,
    time_limit_sec: int,
) -> datetime | None:
    """
    Tìm khung giờ làm bài thân thiện (08:00–22:00 giờ Việt Nam, bao gồm cả thời điểm kết thúc)
    đầu tiên sau `start_search_ts` và đảm bảo hoàn thành trước hạn đóng ít nhất 1 giờ đệm.
    """
    effective_duration = (
        int(time_limit_sec)
        if (time_limit_sec and time_limit_sec > 0)
        else DEFAULT_QUIZ_DURATION_SEC
    )
    lsst_ts = time_close_ts - effective_duration - MIN_SAFETY_BUFFER_SEC

    current_dt = datetime.fromtimestamp(int(start_search_ts), tz=VN_TZ)
    current_hour = current_dt.hour

    if current_hour < WAKE_HOUR:
        suggested_dt = current_dt.replace(hour=WAKE_HOUR, minute=0, second=0, microsecond=0)
    elif current_hour >= SLEEP_HOUR:
        suggested_dt = (current_dt + timedelta(days=1)).replace(
            hour=WAKE_HOUR, minute=0, second=0, microsecond=0
        )
    elif current_dt.minute == 0 and current_dt.second == 0:
        suggested_dt = current_dt.replace(microsecond=0)
    else:
        suggested_dt = (current_dt + timedelta(hours=1)).replace(
            minute=0, second=0, microsecond=0
        )

    # Kiểm tra cả giờ bắt đầu và giờ kết thúc bài làm không vượt quá SLEEP_HOUR (22:00 giờ VN)
    sleep_boundary_dt = suggested_dt.replace(
        hour=SLEEP_HOUR, minute=0, second=0, microsecond=0
    )
    if (
        suggested_dt.hour >= SLEEP_HOUR
        or suggested_dt + timedelta(seconds=effective_duration) > sleep_boundary_dt
    ):
        suggested_dt = (suggested_dt + timedelta(days=1)).replace(
            hour=WAKE_HOUR, minute=0, second=0, microsecond=0
        )

    if suggested_dt.timestamp() > lsst_ts:
        return None

    return suggested_dt


def suggest_schedule_for_white_quizzes(
    white_quizzes_sorted: list[dict[str, Any]],
    time_now: int,
    has_urgent_quizzes: bool = False,
) -> dict[int, int | None]:
    """
    Xếp lịch tuần tự không trùng lặp cho các quiz mức bình thường (white alert).
    Khi không có quiz khẩn cấp (red/orange), bắt đầu tìm khe sau 1 giờ;
    khi có quiz khẩn cấp, dời mốc bắt đầu sang sau 6 giờ để ưu tiên hoàn thành bài gấp trước.
    """
    suggestions_map: dict[int, int | None] = {}
    start_offset_sec = 6 * 3600 if has_urgent_quizzes else 3600
    next_available_slot_ts = int(time_now) + start_offset_sec

    for quiz in white_quizzes_sorted:
        time_limit_sec = int(quiz.get("quiz_time_limit") or 0)
        effective_duration = (
            time_limit_sec if time_limit_sec > 0 else DEFAULT_QUIZ_DURATION_SEC
        )
        suggested_dt = find_next_slot(
            next_available_slot_ts,
            int(quiz["quiz_time_close"]),
            time_limit_sec,
        )

        if suggested_dt is not None:
            suggested_ts = int(suggested_dt.timestamp())
            suggestions_map[quiz["quiz_id"]] = suggested_ts
            next_available_slot_ts = suggested_ts + effective_duration + BREAK_TIME_SEC
        else:
            suggestions_map[quiz["quiz_id"]] = None

    return suggestions_map
