from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from src.modules.analyze_bot.analytics import StudentRiskSignals
from src.modules.analyze_bot.constants import (
    CRITICAL_GRADE_THRESHOLD,
    DECLINING_TREND_THRESHOLD,
    FLOOR_CRITICAL_GRADE_EARLY,
    FLOOR_CRITICAL_GRADE_FULL,
    FLOOR_INACTIVE_CRITICAL,
    FLOOR_MISSED_MAJORITY,
    FLOOR_MODERATE_WARNING,
    INACTIVE_CRITICAL_DAYS,
    INACTIVE_WARNING_DAYS,
    LOW_COMPLETION_WARNING_THRESHOLD,
    LOW_GRADE_WARNING_THRESHOLD,
    MAX_RISK_REASONS,
    MISSED_MAJORITY_MIN_DUE,
    MISSED_MAJORITY_RATIO,
    ML_DRIVER_MIN_CONTRIB,
    PEER_GAP_WARNING_DELTA,
    RISK_TIER_HIGH_MIN,
    RISK_TIER_MEDIUM_MIN,
)
from src.modules.analyze_bot.risk_model.train_risk_model import (
    DEFAULT_MODEL_PATH,
    FEATURE_NAMES,
    train_and_save,
)
from src.modules.analyze_bot.schemas import EvaluationBasis, RiskTier

# Nhãn giải thích cho các tín hiệu rủi ro từ đóng góp log-odds
_DRIVER_LABELS = {
    "grade_percent_norm": "Điểm trung bình tích lũy thấp",
    "has_grade": "Chưa có dữ liệu điểm số",
    "completion_rate": "Tỷ lệ hoàn thành hoạt động thấp",
    "missed_ratio": "Bỏ lỡ nhiều bài tập/quiz quá hạn",
    "late_ratio": "Thường xuyên nộp bài trễ hạn",
    "days_inactive_norm": "Thời gian dài không truy cập khóa học",
    "score_trend_slope": "Xu hướng điểm số đang giảm dần",
    "peer_gap": "Kết quả thấp hơn đáng kể so với trung bình lớp",
}


class RiskPredictor:
    """
    Bộ dự đoán nguy cơ học tập kết hợp mô hình scikit-learn (LogisticRegression)
    và các ngưỡng bảo vệ tất định (safety floor rules) có nhận thức thời gian.
    """

    def __init__(self, model_path: Path = DEFAULT_MODEL_PATH):
        self.model_path = model_path
        if self.model_path.exists():
            self.pipeline = joblib.load(self.model_path)
        else:
            self.pipeline = train_and_save(model_path=self.model_path)

    @staticmethod
    def _apply_safety_floors(risk_score: int, signals: StudentRiskSignals) -> int:
        basis = signals.resolved_evaluation_basis

        if signals.grade_percent is not None and signals.grade_percent < CRITICAL_GRADE_THRESHOLD:
            if basis == "full":
                risk_score = max(risk_score, FLOOR_CRITICAL_GRADE_FULL)
            elif basis == "early_graded":
                risk_score = max(risk_score, FLOOR_CRITICAL_GRADE_EARLY)

        if not signals.in_grace_period:
            if signals.days_inactive >= INACTIVE_CRITICAL_DAYS or (
                signals.never_accessed and signals.days_inactive <= 0
            ):
                risk_score = max(risk_score, FLOOR_INACTIVE_CRITICAL)
            elif signals.days_inactive >= INACTIVE_WARNING_DAYS:
                risk_score = max(risk_score, FLOOR_MODERATE_WARNING)

        effective_due = signals.effective_due_activities
        if (
            effective_due >= MISSED_MAJORITY_MIN_DUE
            and (signals.missed_count / effective_due) >= MISSED_MAJORITY_RATIO
        ):
            risk_score = max(risk_score, FLOOR_MISSED_MAJORITY)
        if signals.missed_count >= 1:
            risk_score = max(risk_score, FLOOR_MODERATE_WARNING)

        return max(0, min(100, risk_score))

    @staticmethod
    def _classify_risk_tier(risk_score: int) -> RiskTier:
        if risk_score >= RISK_TIER_HIGH_MIN:
            return "high"
        if risk_score >= RISK_TIER_MEDIUM_MIN:
            return "medium"
        return "low"

    def predict(
        self,
        features: dict[str, float],
        *,
        signals: StudentRiskSignals | None = None,
        grade_percent: float | None = None,
        completion_percent: float = 0.0,
        completion_tracking_enabled: bool = True,
        days_inactive: int = 0,
        never_accessed: bool = False,
        missed_count: int = 0,
        late_count: int = 0,
        total_activities: int = 0,
        trend_slope: float = 0.0,
        peer_diff: float = 0.0,
        due_activities: int | None = None,
        evaluation_basis: EvaluationBasis = "full",
        submitted_ungraded_count: int = 0,
        has_completion_baseline: bool = True,
        in_grace_period: bool = False,
    ) -> dict:
        resolved_signals = signals or StudentRiskSignals(
            grade_percent=grade_percent,
            completion_percent=completion_percent,
            completion_tracking_enabled=completion_tracking_enabled,
            days_inactive=days_inactive,
            never_accessed=never_accessed,
            missed_count=missed_count,
            late_count=late_count,
            total_activities=total_activities,
            trend_slope=trend_slope,
            due_activities=due_activities,
            submitted_ungraded_count=submitted_ungraded_count,
            has_completion_baseline=has_completion_baseline,
            in_grace_period=in_grace_period,
            evaluation_basis=evaluation_basis,
            peer_diff_override=peer_diff,
        )

        row_df = pd.DataFrame(
            [[float(features.get(name, 0.0)) for name in FEATURE_NAMES]],
            columns=FEATURE_NAMES,
        )
        ml_prob = float(self.pipeline.predict_proba(row_df)[0][1])
        risk_score = self._apply_safety_floors(int(round(ml_prob * 100)), resolved_signals)
        risk_tier = self._classify_risk_tier(risk_score)
        reasons = self._build_reasons(row_df, resolved_signals, risk_score)

        return {
            "risk_score": risk_score,
            "risk_tier": risk_tier,
            "ml_probability": round(ml_prob, 4),
            "evaluation_basis": resolved_signals.resolved_evaluation_basis,
            "risk_reasons": reasons,
        }

    def _build_reasons(
        self,
        row_df: pd.DataFrame,
        signals: StudentRiskSignals,
        risk_score: int,
    ) -> list[str]:
        basis = signals.resolved_evaluation_basis
        reasons: list[str] = []

        if not signals.in_grace_period:
            if signals.never_accessed and (
                signals.days_inactive >= INACTIVE_WARNING_DAYS
                or signals.days_inactive <= 0
            ):
                if signals.days_inactive >= INACTIVE_WARNING_DAYS:
                    reasons.append(
                        f"Chưa từng truy cập khóa học ({signals.days_inactive} ngày)"
                    )
                else:
                    reasons.append("Chưa từng truy cập khóa học")
            elif signals.days_inactive >= INACTIVE_WARNING_DAYS:
                reasons.append(f"Không truy cập {signals.days_inactive} ngày")

        if basis == "full":
            if signals.grade_percent is None and signals.submitted_ungraded_count == 0:
                reasons.append("Chưa có điểm số nào được ghi nhận")
            elif (
                signals.grade_percent is not None
                and signals.grade_percent < LOW_GRADE_WARNING_THRESHOLD
            ):
                reasons.append(
                    f"Điểm hiện tại thấp ({round(signals.grade_percent, 1)}%)"
                )
        elif basis == "early_graded":
            if (
                signals.grade_percent is not None
                and signals.grade_percent < LOW_GRADE_WARNING_THRESHOLD
            ):
                reasons.append(
                    f"Điểm bài làm sớm còn thấp ({round(signals.grade_percent, 1)}%) — nên ôn lại trước khi hết hạn"
                )

        if signals.missed_count > 0:
            reasons.append(f"Bỏ lỡ {signals.missed_count} hoạt động quá hạn")
        if signals.late_count > 0:
            reasons.append(f"Nộp trễ {signals.late_count} hoạt động")

        if (
            basis == "full"
            and signals.has_completion_baseline
            and signals.completion_tracking_enabled
            and signals.completion_percent < LOW_COMPLETION_WARNING_THRESHOLD
        ):
            reasons.append(
                f"Hoàn thành học liệu thấp ({round(signals.completion_percent, 1)}%)"
            )

        if basis != "engagement_only" and signals.trend_slope <= DECLINING_TREND_THRESHOLD:
            reasons.append("Điểm/tiến độ đang có xu hướng giảm")

        if (
            basis == "full"
            and signals.grade_percent is not None
            and signals.peer_diff <= PEER_GAP_WARNING_DELTA
        ):
            reasons.append(f"Thấp hơn TB lớp {abs(round(signals.peer_diff, 1))}%")

        # Bổ sung từ đóng góp log-odds của mô hình ML khi học viên thực sự có dấu hiệu rủi ro
        if not reasons and basis != "engagement_only" and risk_score >= RISK_TIER_MEDIUM_MIN:
            scaler = self.pipeline.named_steps["scaler"]
            clf = self.pipeline.named_steps["clf"]
            z_vals = scaler.transform(row_df)[0]
            contribs = clf.coef_[0] * z_vals
            top_indices = np.argsort(contribs)[::-1]
            for idx in top_indices[:2]:
                if contribs[idx] > ML_DRIVER_MIN_CONTRIB:
                    reasons.append(_DRIVER_LABELS[FEATURE_NAMES[idx]])

        return reasons[:MAX_RISK_REASONS]


class RiskPredictorSingleton:
    _instance: RiskPredictor | None = None

    @staticmethod
    def get() -> RiskPredictor:
        if RiskPredictorSingleton._instance is None:
            RiskPredictorSingleton._instance = RiskPredictor()
        return RiskPredictorSingleton._instance
