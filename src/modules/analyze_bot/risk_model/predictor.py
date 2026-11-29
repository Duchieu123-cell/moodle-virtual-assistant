from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from src.modules.analyze_bot.risk_model.train_risk_model import (
    DEFAULT_MODEL_PATH,
    FEATURE_NAMES,
    train_and_save,
)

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
    và các ngưỡng bảo vệ tất định (safety floor rules) để giải thích minh bạch.
    """

    def __init__(self, model_path: Path = DEFAULT_MODEL_PATH):
        self.model_path = model_path
        if self.model_path.exists():
            self.pipeline = joblib.load(self.model_path)
        else:
            self.pipeline = train_and_save(model_path=self.model_path)

    def predict(
        self,
        features: dict[str, float],
        *,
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
    ) -> dict:
        row_df = pd.DataFrame(
            [[float(features.get(name, 0.0)) for name in FEATURE_NAMES]],
            columns=FEATURE_NAMES,
        )
        ml_prob = float(self.pipeline.predict_proba(row_df)[0][1])
        risk_score = int(round(ml_prob * 100))

        # --- Deterministic Safety Floor Guards ---
        if grade_percent is not None and grade_percent < 40.0:
            risk_score = max(risk_score, 70)
        if never_accessed or days_inactive >= 14:
            risk_score = max(risk_score, 68)
        if total_activities >= 2 and (missed_count / total_activities) >= 0.5:
            risk_score = max(risk_score, 65)
        if days_inactive >= 7 or missed_count >= 1:
            risk_score = max(risk_score, 40)

        risk_score = max(0, min(100, risk_score))

        if risk_score >= 65:
            risk_tier = "high"
        elif risk_score >= 35:
            risk_tier = "medium"
        else:
            risk_tier = "low"

        reasons = self._build_reasons(
            row_df=row_df,
            grade_percent=grade_percent,
            completion_percent=completion_percent,
            completion_tracking_enabled=completion_tracking_enabled,
            days_inactive=days_inactive,
            never_accessed=never_accessed,
            missed_count=missed_count,
            late_count=late_count,
            trend_slope=trend_slope,
            peer_diff=peer_diff,
        )

        return {
            "risk_score": risk_score,
            "risk_tier": risk_tier,
            "ml_probability": round(ml_prob, 4),
            "risk_reasons": reasons,
        }

    def _build_reasons(
        self,
        *,
        row_df: pd.DataFrame,
        grade_percent: float | None,
        completion_percent: float,
        completion_tracking_enabled: bool,
        days_inactive: int,
        never_accessed: bool,
        missed_count: int,
        late_count: int,
        trend_slope: float,
        peer_diff: float,
    ) -> list[str]:
        reasons: list[str] = []

        if never_accessed:
            reasons.append("Chưa từng truy cập khóa học")
        elif days_inactive >= 7:
            reasons.append(f"Không truy cập {days_inactive} ngày")

        if grade_percent is None:
            reasons.append("Chưa có điểm số nào được ghi nhận")
        elif grade_percent < 50.0:
            reasons.append(f"Điểm hiện tại thấp ({round(grade_percent, 1)}%)")

        if missed_count > 0:
            reasons.append(f"Bỏ lỡ {missed_count} hoạt động quá hạn")
        if late_count > 0:
            reasons.append(f"Nộp trễ {late_count} hoạt động")

        if completion_tracking_enabled and completion_percent < 50.0:
            reasons.append(f"Hoàn thành học liệu thấp ({round(completion_percent, 1)}%)")

        if trend_slope <= -0.15:
            reasons.append("Điểm/tiến độ đang có xu hướng giảm")

        if peer_diff <= -15.0:
            reasons.append(f"Thấp hơn TB lớp {abs(round(peer_diff, 1))}%")

        # Bổ sung từ đóng góp log-odds của mô hình ML nếu chưa có lý do cụ thể nào
        if not reasons:
            scaler = self.pipeline.named_steps["scaler"]
            clf = self.pipeline.named_steps["clf"]
            z_vals = scaler.transform(row_df)[0]
            contribs = clf.coef_[0] * z_vals
            top_indices = np.argsort(contribs)[::-1]
            for idx in top_indices[:2]:
                if contribs[idx] > 0.15:
                    reasons.append(_DRIVER_LABELS[FEATURE_NAMES[idx]])

        return reasons[:4]


class RiskPredictorSingleton:
    _instance: RiskPredictor | None = None

    @staticmethod
    def get() -> RiskPredictor:
        if RiskPredictorSingleton._instance is None:
            RiskPredictorSingleton._instance = RiskPredictor()
        return RiskPredictorSingleton._instance
