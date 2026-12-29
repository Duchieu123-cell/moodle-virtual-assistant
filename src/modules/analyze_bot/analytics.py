from collections.abc import Sequence
from dataclasses import dataclass
import math
import statistics as py_stats

from src.modules.analyze_bot.constants import (
    BOTTLENECK_CLOSED_AVG_WEIGHT,
    BOTTLENECK_CLOSED_LATE_WEIGHT,
    BOTTLENECK_CLOSED_MISSED_WEIGHT,
    BOTTLENECK_CLOSED_PASS_WEIGHT,
    BOTTLENECK_CLOSED_SUBMISSION_WEIGHT,
    BOTTLENECK_LATE_MIN_COUNT,
    BOTTLENECK_LATE_MIN_RATIO,
    BOTTLENECK_LOW_AVG_THRESHOLD,
    BOTTLENECK_LOW_PASS_THRESHOLD,
    BOTTLENECK_LOW_SUBMISSION_THRESHOLD,
    BOTTLENECK_MIN_SAMPLE,
    BOTTLENECK_MISSED_MIN_COUNT,
    BOTTLENECK_MISSED_MIN_RATIO,
    BOTTLENECK_OPEN_AVG_WEIGHT,
    BOTTLENECK_OPEN_PASS_WEIGHT,
    BOTTLENECK_OPEN_SAMPLE_RATIO,
    BOTTLENECK_SELF_PACED_AVG_WEIGHT,
    BOTTLENECK_SELF_PACED_PASS_WEIGHT,
    BOTTLENECK_SELF_PACED_SAMPLE_RATIO,
    DEFAULT_BOTTLENECK_TOP_K,
    DEFAULT_MISSING_GRADE_NORM,
    EARLY_MATURITY_RATIO,
    INACTIVE_WARNING_DAYS,
    LEGACY_GRADE_WEIGHTS,
    LEGACY_NO_GRADE_PEER_DIFF,
    MAX_BOTTLENECK_REASONS,
    MAX_INACTIVE_NORM_DAYS,
    MID_MATURITY_RATIO,
    NEUTRAL_COMPLETION_RATE,
    NEUTRAL_GRADE_NORM,
    PASS_GRADE_THRESHOLD,
    TREND_NORMALIZATION_DELTA,
)
from src.modules.analyze_bot.schemas import (
    ActivityStat,
    BottleneckActivity,
    CourseKPIs,
    CourseSnapshotPoint,
    CourseStudentMetric,
    EvaluationBasis,
    EvaluationScope,
    Info,
    Stats,
)

__all__ = [
    "StudentRiskSignals",
    "build_student_feature_vector",
    "compute_course_kpis",
    "compute_score_trend_slope",
    "estimate_legacy_mean_grade",
    "infer_evaluation_scope",
    "is_legacy_all_no_grade",
    "rank_bottlenecks",
    "resolve_evaluation_basis",
]


@dataclass(frozen=True, slots=True)
class StudentRiskSignals:
    """Parameter Object gom toàn bộ tín hiệu đầu vào khi dự báo rủi ro học viên."""

    grade_percent: float | None = None
    completion_percent: float = 0.0
    completion_tracking_enabled: bool = True
    days_inactive: int = 0
    never_accessed: bool = False
    missed_count: int = 0
    late_count: int = 0
    total_activities: int = 0
    class_mean_percent: float = 0.0
    trend_slope: float = 0.0
    due_activities: int | None = None
    graded_activities_count: int | None = None
    submitted_ungraded_count: int = 0
    has_completion_baseline: bool = True
    in_grace_period: bool = False
    evaluation_basis: EvaluationBasis | None = None
    peer_diff_override: float | None = None

    @property
    def resolved_evaluation_basis(self) -> EvaluationBasis:
        if self.evaluation_basis is not None:
            return self.evaluation_basis
        return resolve_evaluation_basis(
            grade_percent=self.grade_percent,
            due_activities=self.due_activities,
            missed_count=self.missed_count,
            submitted_ungraded_count=self.submitted_ungraded_count,
            graded_activities_count=self.graded_activities_count,
        )

    @property
    def effective_due_activities(self) -> int:
        return (
            self.due_activities
            if self.due_activities is not None
            else self.total_activities
        )

    @property
    def peer_diff(self) -> float:
        if self.peer_diff_override is not None:
            return self.peer_diff_override
        if self.grade_percent is not None and self.class_mean_percent > 0:
            return round(self.grade_percent - self.class_mean_percent, 2)
        if self.resolved_evaluation_basis == "full" and self.grade_percent is None:
            return LEGACY_NO_GRADE_PEER_DIFF
        return 0.0


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def is_legacy_all_no_grade(statistics: Stats) -> bool:
    """Kiểm tra payload thống kê legacy có rơi vào trạng thái 100% học viên chưa có điểm hay không."""
    return (
        statistics.total_students > 0
        and statistics.no_grade >= statistics.total_students
        and statistics.good == 0
        and statistics.average == 0
        and statistics.poor == 0
    )


def estimate_legacy_mean_grade(statistics: Stats) -> float:
    """Ước lượng điểm trung bình từ phân bố % legacy khi không có danh sách học viên chi tiết."""
    good_w, avg_w, poor_w = LEGACY_GRADE_WEIGHTS
    return round(
        (
            statistics.good_percent * good_w
            + statistics.average_percent * avg_w
            + statistics.poor_percent * poor_w
        )
        / 100.0,
        2,
    )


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

    # Độ dốc mỗi bước trên thang 0..100 -> chuẩn hóa tương đối theo mức biến động chuẩn
    slope_per_step = (
        sum((i - x_mean) * (y - y_mean) for i, y in enumerate(clean)) / denom
    )
    normalized = (slope_per_step * (n - 1)) / TREND_NORMALIZATION_DELTA
    return _clamp(round(normalized, 4), -1.0, 1.0)


def resolve_evaluation_basis(
    *,
    grade_percent: float | None,
    due_activities: int | None,
    missed_count: int = 0,
    submitted_ungraded_count: int = 0,
    graded_activities_count: int | None = None,
) -> EvaluationBasis:
    """
    Xác định cơ sở bằng chứng đánh giá của học viên tại thời điểm hiện tại:
    - 'engagement_only': Chưa có hoạt động đến hạn và chưa có điểm, hoặc đã nộp đủ bài đến hạn nhưng đang chờ GV chấm.
    - 'early_graded': Chưa có hoạt động đến hạn nhưng học viên đã chủ động làm sớm và có điểm chấm thực tế.
    - 'full': Có dữ liệu đánh giá đầy đủ trên các hoạt động đã đến hạn (hoặc payload legacy không phân tách due_activities).
    """
    if due_activities is None:
        if grade_percent is None and missed_count == 0 and submitted_ungraded_count > 0:
            return "engagement_only"
        return "full"

    if due_activities <= 0:
        if grade_percent is not None or (graded_activities_count or 0) > 0:
            return "early_graded"
        return "engagement_only"

    if grade_percent is None and missed_count == 0 and submitted_ungraded_count > 0:
        return "engagement_only"

    return "full"


def infer_evaluation_scope(
    activities: Sequence[ActivityStat | Info],
    *,
    has_graded_data: bool = False,
    has_completion_baseline: bool = True,
    existing_scope: EvaluationScope | None = None,
) -> EvaluationScope:
    """
    Suy luận đối tượng EvaluationScope từ danh sách hoạt động (giữ nguyên metadata
    nếu client đã gửi sẵn evaluation_scope).
    """
    if existing_scope is not None:
        return existing_scope

    counts = {
        "closed": 0,
        "open": 0,
        "due_soon": 0,
        "upcoming": 0,
        "no_deadline": 0,
    }
    for act in activities:
        status = getattr(act, "time_status", "closed")
        if status in counts:
            counts[status] += 1

    total = len(activities)
    due = counts["closed"]

    if total == 0:
        maturity = "mature" if has_graded_data else "no_due_activities"
    elif due == 0:
        maturity = "no_due_activities"
    else:
        ratio = due / total
        if ratio < EARLY_MATURITY_RATIO:
            maturity = "early"
        elif ratio < MID_MATURITY_RATIO:
            maturity = "mid"
        else:
            maturity = "mature"

    return EvaluationScope(
        total_activities=total,
        due_activities=due,
        open_activities=counts["open"],
        due_soon_activities=counts["due_soon"],
        upcoming_activities=counts["upcoming"],
        no_deadline_activities=counts["no_deadline"],
        has_graded_data=has_graded_data,
        has_completion_baseline=has_completion_baseline,
        assessment_maturity=maturity,
    )


def _normalize_inactivity(
    days_inactive: int, never_accessed: bool, in_grace_period: bool
) -> float:
    if in_grace_period:
        return 0.0
    if never_accessed:
        return (
            min(float(days_inactive), MAX_INACTIVE_NORM_DAYS) / MAX_INACTIVE_NORM_DAYS
            if days_inactive > 0
            else 1.0
        )
    if days_inactive < 0:
        return 1.0
    return min(float(days_inactive), MAX_INACTIVE_NORM_DAYS) / MAX_INACTIVE_NORM_DAYS


def build_student_feature_vector(
    signals: StudentRiskSignals | None = None,
    *,
    grade_percent: float | None = None,
    completion_percent: float = 0.0,
    days_inactive: int = 0,
    never_accessed: bool = False,
    missed_count: int = 0,
    late_count: int = 0,
    total_activities: int = 0,
    class_mean_percent: float = 0.0,
    trend_slope: float = 0.0,
    due_activities: int | None = None,
    evaluation_basis: EvaluationBasis = "full",
    submitted_ungraded_count: int = 0,
    has_completion_baseline: bool = True,
    in_grace_period: bool = False,
) -> dict[str, float]:
    """
    Chuẩn bị 8 đặc trưng chuẩn hóa (nhận thức thời gian) cho RiskPredictor.
    Hỗ trợ cả truyền trực tiếp StudentRiskSignals lẫn chữ ký keyword arguments legacy.
    """
    if signals is None:
        signals = StudentRiskSignals(
            grade_percent=grade_percent,
            completion_percent=completion_percent,
            days_inactive=days_inactive,
            never_accessed=never_accessed,
            missed_count=missed_count,
            late_count=late_count,
            total_activities=total_activities,
            class_mean_percent=class_mean_percent,
            trend_slope=trend_slope,
            due_activities=due_activities,
            submitted_ungraded_count=submitted_ungraded_count,
            has_completion_baseline=has_completion_baseline,
            in_grace_period=in_grace_period,
            evaluation_basis=evaluation_basis,
        )

    basis = signals.resolved_evaluation_basis
    inactive_norm = _normalize_inactivity(
        signals.days_inactive, signals.never_accessed, signals.in_grace_period
    )

    # Chế độ chỉ đánh giá tương tác (đầu khóa chưa có bài đến hạn / đã nộp chờ chấm)
    if basis == "engagement_only":
        effective_comp = (
            signals.completion_percent / 100.0
            if (signals.has_completion_baseline or signals.submitted_ungraded_count > 0)
            else NEUTRAL_COMPLETION_RATE
        )
        return {
            "grade_percent_norm": NEUTRAL_GRADE_NORM,
            "has_grade": 1.0,
            "completion_rate": _clamp(effective_comp),
            "missed_ratio": 0.0,
            "late_ratio": 0.0,
            "days_inactive_norm": _clamp(inactive_norm),
            "score_trend_slope": 0.0,
            "peer_gap": 0.0,
        }

    # Chế độ làm sớm bài chưa đến hạn (đánh giá điểm thực tế, không phạt hoàn thành/bỏ lỡ)
    if basis == "early_graded":
        has_grade = 1.0 if signals.grade_percent is not None else 0.0
        effective_grade = (
            (signals.grade_percent / 100.0)
            if signals.grade_percent is not None
            else NEUTRAL_GRADE_NORM
        )
        effective_comp = (
            max(NEUTRAL_COMPLETION_RATE, signals.completion_percent / 100.0)
            if signals.has_completion_baseline
            else 1.0
        )
        peer_gap = (
            ((signals.grade_percent - signals.class_mean_percent) / 100.0)
            if (signals.grade_percent is not None and signals.class_mean_percent > 0)
            else 0.0
        )
        return {
            "grade_percent_norm": _clamp(effective_grade),
            "has_grade": has_grade,
            "completion_rate": _clamp(effective_comp),
            "missed_ratio": 0.0,
            "late_ratio": 0.0,
            "days_inactive_norm": _clamp(inactive_norm),
            "score_trend_slope": _clamp(signals.trend_slope, -1.0, 1.0),
            "peer_gap": _clamp(peer_gap, -1.0, 1.0),
        }

    # Chế độ đầy đủ (due-scoped)
    has_grade = 1.0 if signals.grade_percent is not None else 0.0
    effective_grade = (
        (signals.grade_percent / 100.0)
        if signals.grade_percent is not None
        else DEFAULT_MISSING_GRADE_NORM
    )
    effective_due = signals.effective_due_activities
    missed_ratio = (signals.missed_count / effective_due) if effective_due > 0 else 0.0
    late_denom = max(effective_due, signals.late_count)
    late_ratio = (signals.late_count / late_denom) if late_denom > 0 else 0.0
    effective_comp = (
        (signals.completion_percent / 100.0)
        if signals.has_completion_baseline
        else NEUTRAL_COMPLETION_RATE
    )
    peer_gap = (
        ((signals.grade_percent - signals.class_mean_percent) / 100.0)
        if signals.grade_percent is not None
        else (LEGACY_NO_GRADE_PEER_DIFF / 100.0)
    )

    return {
        "grade_percent_norm": _clamp(effective_grade),
        "has_grade": has_grade,
        "completion_rate": _clamp(effective_comp),
        "missed_ratio": _clamp(missed_ratio),
        "late_ratio": _clamp(late_ratio),
        "days_inactive_norm": _clamp(inactive_norm),
        "score_trend_slope": _clamp(signals.trend_slope, -1.0, 1.0),
        "peer_gap": _clamp(peer_gap, -1.0, 1.0),
    }


def compute_course_kpis(
    students: list[CourseStudentMetric],
    statistics: Stats,
    previous_snapshot: CourseSnapshotPoint | None = None,
    high_risk_count: int = 0,
    evaluation_scope: EvaluationScope | None = None,
) -> CourseKPIs:
    """Tính các chỉ số thống kê mô tả của khóa học và chênh lệch so với snapshot trước."""
    grades = [s.grade_percent for s in students if s.grade_percent is not None]
    baseline_completions = [
        s.completion_percent for s in students if s.has_completion_baseline
    ]

    if grades:
        has_graded_data = True
        mean_grade = round(sum(grades) / len(grades), 2)
        median_grade = round(py_stats.median(grades), 2)
        std_dev = round(py_stats.pstdev(grades), 2) if len(grades) > 1 else 0.0
        pass_rate = round(
            sum(1 for g in grades if g >= PASS_GRADE_THRESHOLD) / len(grades) * 100.0,
            1,
        )
    elif students or is_legacy_all_no_grade(statistics):
        has_graded_data = False
        mean_grade = 0.0
        median_grade = 0.0
        std_dev = 0.0
        pass_rate = 0.0
    else:
        # Fallback khi client gửi payload tối giản kiểu cũ không kèm danh sách students
        has_graded_data = True
        mean_grade = estimate_legacy_mean_grade(statistics)
        median_grade = mean_grade
        std_dev = 0.0
        pass_rate = round(statistics.good_percent + statistics.average_percent, 1)

    if students:
        has_completion_baseline = bool(baseline_completions)
        avg_completion = (
            round(sum(baseline_completions) / len(baseline_completions), 1)
            if baseline_completions
            else 0.0
        )
    else:
        has_completion_baseline = (
            evaluation_scope.has_completion_baseline
            if evaluation_scope is not None
            else True
        )
        avg_completion = 0.0

    inactive_7d = sum(
        1
        for s in students
        if not s.in_grace_period
        and (s.never_accessed or s.days_inactive >= INACTIVE_WARNING_DAYS)
    )
    no_grade_count = (
        sum(1 for s in students if s.grade_percent is None)
        if students
        else statistics.no_grade
    )

    due_activities = evaluation_scope.due_activities if evaluation_scope else 0
    total_activities = evaluation_scope.total_activities if evaluation_scope else 0

    mean_delta = None
    comp_delta = None
    risk_delta = None
    if previous_snapshot is not None:
        if has_graded_data:
            mean_delta = round(mean_grade - previous_snapshot.mean_grade, 2)
        if has_completion_baseline:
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
        due_activities=due_activities,
        total_activities=total_activities,
        has_graded_data=has_graded_data,
        has_completion_baseline=has_completion_baseline,
        mean_grade_delta=mean_delta,
        avg_completion_delta=comp_delta,
        high_risk_delta=risk_delta,
    )


def _estimate_graded_sample(act: ActivityStat, eligible: int | None) -> int | None:
    if act.graded_count is not None:
        return act.graded_count
    if eligible and act.avg_percent is not None:
        return int(round((act.submission_rate / 100.0) * eligible))
    return None


def _score_open_or_self_paced_activity(
    act: ActivityStat,
    eligible: int | None,
    *,
    sample_ratio: float,
    small_class_min_sample: int,
    avg_weight: float,
    pass_weight: float,
    reason_prefix: str = "",
) -> tuple[float, list[str]]:
    graded = _estimate_graded_sample(act, eligible)
    if eligible is not None and eligible > 0:
        min_sample = (
            max(BOTTLENECK_MIN_SAMPLE, math.ceil(sample_ratio * eligible))
            if eligible >= BOTTLENECK_MIN_SAMPLE
            else small_class_min_sample
        )
    else:
        min_sample = BOTTLENECK_MIN_SAMPLE

    if graded is None or graded < min_sample:
        return 0.0, []

    severity = 0.0
    reasons: list[str] = []

    if act.avg_percent is not None and act.avg_percent < BOTTLENECK_LOW_AVG_THRESHOLD:
        severity += (BOTTLENECK_LOW_AVG_THRESHOLD - act.avg_percent) * avg_weight
        reasons.append(
            f"{reason_prefix}Điểm TB {'nhóm đã làm ' if reason_prefix else ''}thấp ({round(act.avg_percent, 1)}%)"
        )

    if act.pass_rate is not None and act.pass_rate < BOTTLENECK_LOW_PASS_THRESHOLD:
        severity += (BOTTLENECK_LOW_PASS_THRESHOLD - act.pass_rate) * pass_weight
        if not reasons:
            reasons.append(
                f"{reason_prefix}Tỷ lệ đạt {'nhóm đã làm ' if reason_prefix else ''}thấp ({round(act.pass_rate, 1)}%)"
            )

    return severity, reasons


def _score_closed_activity(
    act: ActivityStat, eligible: int | None
) -> tuple[float, list[str]]:
    severity = 0.0
    reasons: list[str] = []

    if act.avg_percent is not None and act.avg_percent < BOTTLENECK_LOW_AVG_THRESHOLD:
        severity += (
            BOTTLENECK_LOW_AVG_THRESHOLD - act.avg_percent
        ) * BOTTLENECK_CLOSED_AVG_WEIGHT
        reasons.append(f"Điểm TB thấp ({round(act.avg_percent, 1)}%)")

    if act.submission_rate < BOTTLENECK_LOW_SUBMISSION_THRESHOLD:
        severity += (
            BOTTLENECK_LOW_SUBMISSION_THRESHOLD - act.submission_rate
        ) * BOTTLENECK_CLOSED_SUBMISSION_WEIGHT
        reasons.append(f"Tỷ lệ hoàn thành thấp ({round(act.submission_rate, 1)}%)")

    if act.missed_count > 0:
        missed_significant = (
            (
                act.missed_count >= BOTTLENECK_MISSED_MIN_COUNT
                or (act.missed_count / eligible) >= BOTTLENECK_MISSED_MIN_RATIO
            )
            if (eligible is not None and eligible > 0)
            else True
        )
        if missed_significant:
            severity += act.missed_count * BOTTLENECK_CLOSED_MISSED_WEIGHT
            reasons.append(f"{act.missed_count} HV bỏ lỡ")

    if act.late_count > 0:
        late_significant = (
            (
                act.late_count >= BOTTLENECK_LATE_MIN_COUNT
                or (act.late_count / eligible) >= BOTTLENECK_LATE_MIN_RATIO
            )
            if (eligible is not None and eligible > 0)
            else True
        )
        if late_significant:
            severity += act.late_count * BOTTLENECK_CLOSED_LATE_WEIGHT
            reasons.append(f"{act.late_count} HV nộp trễ")

    if act.pass_rate is not None and act.pass_rate < BOTTLENECK_LOW_PASS_THRESHOLD:
        severity += (
            BOTTLENECK_LOW_PASS_THRESHOLD - act.pass_rate
        ) * BOTTLENECK_CLOSED_PASS_WEIGHT
        if not reasons:
            reasons.append(f"Tỷ lệ đạt thấp ({round(act.pass_rate, 1)}%)")

    return severity, reasons


def rank_bottlenecks(
    activities: list[ActivityStat],
    top_k: int = DEFAULT_BOTTLENECK_TOP_K,
    total_students: int | None = None,
) -> list[BottleneckActivity]:
    """
    Xác định các quiz/assignment gây nghẽn có nhận thức thời gian:
    - upcoming: luôn bỏ qua.
    - open / due_soon: không phạt tỷ lệ nộp/bỏ lỡ; chỉ cảnh báo sớm khi đủ mẫu có điểm thấp.
    - no_deadline: không phạt tỷ lệ nộp/bỏ lỡ; chỉ xét độ khó học thuật khi đủ mẫu.
    - closed: đánh giá đầy đủ (điểm TB, tỷ lệ nộp, bỏ lỡ, nộp trễ, tỷ lệ đạt).
    """
    scored: list[tuple[float, BottleneckActivity]] = []

    for act in activities:
        status = act.time_status
        if status == "upcoming":
            continue

        eligible = (
            act.eligible_students_count
            if act.eligible_students_count is not None
            else total_students
        )

        if status in ("open", "due_soon"):
            severity, reasons = _score_open_or_self_paced_activity(
                act,
                eligible,
                sample_ratio=BOTTLENECK_OPEN_SAMPLE_RATIO,
                small_class_min_sample=BOTTLENECK_MIN_SAMPLE,
                avg_weight=BOTTLENECK_OPEN_AVG_WEIGHT,
                pass_weight=BOTTLENECK_OPEN_PASS_WEIGHT,
                reason_prefix="Cảnh báo sớm (đang mở): ",
            )
        elif status == "no_deadline":
            severity, reasons = _score_open_or_self_paced_activity(
                act,
                eligible,
                sample_ratio=BOTTLENECK_SELF_PACED_SAMPLE_RATIO,
                small_class_min_sample=1,
                avg_weight=BOTTLENECK_SELF_PACED_AVG_WEIGHT,
                pass_weight=BOTTLENECK_SELF_PACED_PASS_WEIGHT,
            )
        else:
            severity, reasons = _score_closed_activity(act, eligible)

        if severity <= 0:
            continue

        scored.append(
            (
                severity,
                BottleneckActivity(
                    name=act.name,
                    activity_type=act.activity_type,
                    course_module_id=act.course_module_id,
                    time_status=status,
                    avg_percent=round(act.avg_percent, 1)
                    if act.avg_percent is not None
                    else None,
                    submission_rate=round(act.submission_rate, 1),
                    pass_rate=round(act.pass_rate, 1)
                    if act.pass_rate is not None
                    else None,
                    missed_count=act.missed_count,
                    late_count=act.late_count,
                    reason=", ".join(reasons[:MAX_BOTTLENECK_REASONS]),
                ),
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:top_k]]
