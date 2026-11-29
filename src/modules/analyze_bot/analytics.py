import statistics as py_stats

from src.modules.analyze_bot.schemas import (
    ActivityStat,
    BottleneckActivity,
    CourseKPIs,
    CourseSnapshotPoint,
    CourseStudentMetric,
    Stats,
)

_PRACTICE_KEYWORDS = {
    "lab",
    "thực hành",
    "thí nghiệm",
    "lập trình",
    "programming",
    "python",
    "c++",
    "java",
    "sql",
    "code",
    "coding",
    "oop",
    "cấu trúc dữ liệu",
    "giải thuật",
    "web",
    "android",
    "docker",
    "linux",
    "mạng máy tính",
}

_THEORY_KEYWORDS = {
    "lý thuyết",
    "triết học",
    "nhập môn",
    "tư tưởng",
    "lịch sử",
    "nguyên lý",
    "pháp luật",
    "kinh tế",
    "quản trị",
}


def infer_course_type(course_name: str, activity_names: list[str] | None = None) -> str:
    """
    Suy luận loại hình môn học dựa trên cả tên môn học lẫn danh sách tên quiz/assignment.
    """
    combined = " ".join([course_name] + (activity_names or [])).lower()
    has_practice = any(kw in combined for kw in _PRACTICE_KEYWORDS)
    has_theory = any(kw in combined for kw in _THEORY_KEYWORDS)

    if has_practice and has_theory:
        return "Kết hợp Lý thuyết & Thực hành (Cân bằng khái niệm nền tảng và kỹ năng lập trình/thực hành)"
    if has_practice:
        return "Thực hành / Thí nghiệm / Lập trình (Thiên về kỹ năng thao tác, công cụ, code, thực tế)"
    return "Lý thuyết (Thiên về khái niệm, tư duy, phương pháp luận)"


def compute_score_trend_slope(points: list[float]) -> float:
    """
    Tính độ dốc xu hướng chuẩn hóa về [-1.0, 1.0] từ chuỗi điểm số/tiến độ theo thời gian.
    """
    clean = [float(p) for p in points if p is not None]
    if len(clean) < 2:
        return 0.0

    n = len(clean)
    x_mean = (n - 1) / 2.0
    y_mean = sum(clean) / n
    denom = sum((i - x_mean) ** 2 for i in range(n))
    if denom == 0:
        return 0.0

    # Độ dốc mỗi bước trên thang 0..100 -> chuẩn hóa tương đối theo mức biến động 25 điểm
    slope_per_step = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(clean)) / denom
    normalized = (slope_per_step * (n - 1)) / 25.0
    return max(-1.0, min(1.0, round(normalized, 4)))


def build_student_feature_vector(
    *,
    grade_percent: float | None,
    completion_percent: float,
    days_inactive: int,
    never_accessed: bool,
    missed_count: int,
    late_count: int,
    total_activities: int,
    class_mean_percent: float,
    trend_slope: float,
) -> dict[str, float]:
    """Chuẩn bị 8 đặc trưng chuẩn hóa cho RiskPredictor."""
    has_grade = 1.0 if grade_percent is not None else 0.0
    effective_grade = (grade_percent / 100.0) if grade_percent is not None else 0.5
    denom = max(total_activities, 1)

    if never_accessed or days_inactive < 0:
        inactive_norm = 1.0
    else:
        inactive_norm = min(float(days_inactive), 30.0) / 30.0

    peer_gap = (
        ((grade_percent - class_mean_percent) / 100.0)
        if grade_percent is not None
        else -0.25
    )

    return {
        "grade_percent_norm": max(0.0, min(1.0, effective_grade)),
        "has_grade": has_grade,
        "completion_rate": max(0.0, min(1.0, completion_percent / 100.0)),
        "missed_ratio": max(0.0, min(1.0, missed_count / denom)),
        "late_ratio": max(0.0, min(1.0, late_count / denom)),
        "days_inactive_norm": max(0.0, min(1.0, inactive_norm)),
        "score_trend_slope": max(-1.0, min(1.0, trend_slope)),
        "peer_gap": max(-1.0, min(1.0, peer_gap)),
    }


def compute_course_kpis(
    students: list[CourseStudentMetric],
    statistics: Stats,
    previous_snapshot: CourseSnapshotPoint | None = None,
    high_risk_count: int = 0,
) -> CourseKPIs:
    """Tính các chỉ số thống kê mô tả của khóa học và chênh lệch so với snapshot trước."""
    grades = [s.grade_percent for s in students if s.grade_percent is not None]
    completions = [s.completion_percent for s in students]

    if grades:
        mean_grade = round(sum(grades) / len(grades), 2)
        median_grade = round(py_stats.median(grades), 2)
        std_dev = round(py_stats.pstdev(grades), 2) if len(grades) > 1 else 0.0
        pass_rate = round(sum(1 for g in grades if g >= 50.0) / len(grades) * 100.0, 1)
    else:
        # Fallback khi client gửi payload tối giản kiểu cũ không kèm danh sách students
        mean_grade = round(
            (statistics.good_percent * 85 + statistics.average_percent * 60 + statistics.poor_percent * 25)
            / 100.0,
            2,
        )
        median_grade = mean_grade
        std_dev = 0.0
        pass_rate = round(statistics.good_percent + statistics.average_percent, 1)

    avg_completion = round(sum(completions) / len(completions), 1) if completions else 0.0
    inactive_7d = sum(1 for s in students if s.never_accessed or s.days_inactive >= 7)
    no_grade_count = sum(1 for s in students if s.grade_percent is None)

    mean_delta = None
    comp_delta = None
    risk_delta = None
    if previous_snapshot is not None:
        mean_delta = round(mean_grade - previous_snapshot.mean_grade, 2)
        comp_delta = round(avg_completion - previous_snapshot.avg_completion, 1)
        risk_delta = high_risk_count - previous_snapshot.high_risk_count

    return CourseKPIs(
        total_students=statistics.total_students,
        mean_grade=mean_grade,
        median_grade=median_grade,
        std_dev=std_dev,
        pass_rate=pass_rate,
        avg_completion=avg_completion,
        inactive_7d_count=inactive_7d,
        no_grade_count=no_grade_count,
        high_risk_count=high_risk_count,
        mean_grade_delta=mean_delta,
        avg_completion_delta=comp_delta,
        high_risk_delta=risk_delta,
    )


def rank_bottlenecks(activities: list[ActivityStat], top_k: int = 3) -> list[BottleneckActivity]:
    """
    Xác định các quiz/assignment gây nghẽn (điểm TB thấp, tỷ lệ nộp thấp, bỏ lỡ nhiều).
    """
    scored: list[tuple[float, BottleneckActivity]] = []

    for act in activities:
        reasons = []
        severity = 0.0

        if act.avg_percent is not None and act.avg_percent < 60.0:
            severity += (60.0 - act.avg_percent) * 1.4
            reasons.append(f"Điểm TB thấp ({round(act.avg_percent, 1)}%)")

        if act.submission_rate < 75.0:
            severity += (75.0 - act.submission_rate) * 0.9
            reasons.append(f"Tỷ lệ hoàn thành thấp ({round(act.submission_rate, 1)}%)")

        if act.missed_count > 0:
            severity += act.missed_count * 6.0
            reasons.append(f"{act.missed_count} HV bỏ lỡ")

        if act.late_count > 0:
            severity += act.late_count * 3.0
            reasons.append(f"{act.late_count} HV nộp trễ")

        if act.pass_rate is not None and act.pass_rate < 60.0:
            severity += (60.0 - act.pass_rate) * 0.6

        if severity <= 0:
            continue

        scored.append(
            (
                severity,
                BottleneckActivity(
                    name=act.name,
                    activity_type=act.activity_type,
                    course_module_id=act.course_module_id,
                    avg_percent=round(act.avg_percent, 1) if act.avg_percent is not None else None,
                    submission_rate=round(act.submission_rate, 1),
                    pass_rate=round(act.pass_rate, 1) if act.pass_rate is not None else None,
                    missed_count=act.missed_count,
                    late_count=act.late_count,
                    reason=", ".join(reasons[:3]),
                ),
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:top_k]]
