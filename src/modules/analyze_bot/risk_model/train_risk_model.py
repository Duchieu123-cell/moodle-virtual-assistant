import argparse
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

FEATURE_NAMES = [
    "grade_percent_norm",
    "has_grade",
    "completion_rate",
    "missed_ratio",
    "late_ratio",
    "days_inactive_norm",
    "score_trend_slope",
    "peer_gap",
]

DEFAULT_MODEL_PATH = (
    Path(__file__).resolve().parents[1] / "model_storage" / "risk_predictor.pkl"
)


def generate_training_dataset(
    n_samples: int = 3000, random_state: int = 42
) -> tuple[pd.DataFrame, np.ndarray]:
    """
    Tạo tập dữ liệu hành vi học tập chuẩn hóa trên miền LMS để huấn luyện mô hình
    LogisticRegression dự đoán nguy cơ học viên gặp khó khăn/bỏ học.
    """
    rng = np.random.default_rng(random_state)
    rows = []

    # Chia theo các nhóm hồ sơ học viên thực tế trên LMS
    n_per_group = n_samples // 5
    remainder = n_samples - n_per_group * 5

    # 1. Học viên ổn định / tích cực
    for _ in range(n_per_group + remainder):
        grade = float(np.clip(rng.normal(0.80, 0.10), 0.55, 1.0))
        class_mean = float(np.clip(rng.normal(0.70, 0.08), 0.45, 0.85))
        rows.append(
            {
                "grade_percent_norm": grade,
                "has_grade": 1.0,
                "completion_rate": float(np.clip(rng.normal(0.85, 0.12), 0.5, 1.0)),
                "missed_ratio": float(np.clip(rng.beta(1.0, 12.0), 0.0, 0.25)),
                "late_ratio": float(np.clip(rng.beta(1.2, 8.0), 0.0, 0.35)),
                "days_inactive_norm": float(np.clip(rng.exponential(0.10), 0.0, 0.30)),
                "score_trend_slope": float(np.clip(rng.normal(0.10, 0.18), -0.3, 0.8)),
                "peer_gap": grade - class_mean,
            }
        )

    # 2. Học viên điểm khá nhưng đang có dấu hiệu bỏ bê / giảm dần (Silent Dropout)
    for _ in range(n_per_group):
        grade = float(np.clip(rng.normal(0.68, 0.12), 0.40, 0.90))
        class_mean = float(np.clip(rng.normal(0.70, 0.07), 0.50, 0.85))
        rows.append(
            {
                "grade_percent_norm": grade,
                "has_grade": 1.0,
                "completion_rate": float(np.clip(rng.normal(0.35, 0.15), 0.05, 0.65)),
                "missed_ratio": float(np.clip(rng.uniform(0.25, 0.70), 0.2, 0.8)),
                "late_ratio": float(np.clip(rng.uniform(0.10, 0.45), 0.0, 0.6)),
                "days_inactive_norm": float(np.clip(rng.uniform(0.40, 1.0), 0.35, 1.0)),
                "score_trend_slope": float(np.clip(rng.normal(-0.35, 0.20), -1.0, 0.0)),
                "peer_gap": grade - class_mean,
            }
        )

    # 3. Học viên yếu về học thuật (nộp đủ nhưng điểm thấp)
    for _ in range(n_per_group):
        grade = float(np.clip(rng.normal(0.36, 0.11), 0.05, 0.55))
        class_mean = float(np.clip(rng.normal(0.68, 0.08), 0.50, 0.85))
        rows.append(
            {
                "grade_percent_norm": grade,
                "has_grade": 1.0,
                "completion_rate": float(np.clip(rng.normal(0.62, 0.18), 0.20, 0.95)),
                "missed_ratio": float(np.clip(rng.beta(1.8, 5.0), 0.0, 0.5)),
                "late_ratio": float(np.clip(rng.beta(2.0, 5.0), 0.0, 0.6)),
                "days_inactive_norm": float(np.clip(rng.uniform(0.05, 0.45), 0.0, 0.6)),
                "score_trend_slope": float(np.clip(rng.normal(-0.15, 0.25), -0.8, 0.4)),
                "peer_gap": grade - class_mean,
            }
        )

    # 4. Học viên chưa có điểm / không tương tác (Zero-grade / Inactive)
    for _ in range(n_per_group):
        rows.append(
            {
                "grade_percent_norm": 0.5,
                "has_grade": 0.0,
                "completion_rate": float(np.clip(rng.exponential(0.10), 0.0, 0.35)),
                "missed_ratio": float(np.clip(rng.uniform(0.40, 1.0), 0.3, 1.0)),
                "late_ratio": 0.0,
                "days_inactive_norm": float(np.clip(rng.uniform(0.45, 1.0), 0.4, 1.0)),
                "score_trend_slope": 0.0,
                "peer_gap": -0.35,
            }
        )

    # 5. Nhóm ranh giới (Borderline / Trung bình)
    for _ in range(n_per_group):
        grade = float(np.clip(rng.normal(0.58, 0.12), 0.35, 0.80))
        class_mean = float(np.clip(rng.normal(0.66, 0.08), 0.48, 0.82))
        rows.append(
            {
                "grade_percent_norm": grade,
                "has_grade": 1.0,
                "completion_rate": float(np.clip(rng.normal(0.58, 0.18), 0.20, 0.90)),
                "missed_ratio": float(np.clip(rng.uniform(0.0, 0.35), 0.0, 0.45)),
                "late_ratio": float(np.clip(rng.uniform(0.0, 0.40), 0.0, 0.50)),
                "days_inactive_norm": float(np.clip(rng.uniform(0.05, 0.45), 0.0, 0.55)),
                "score_trend_slope": float(np.clip(rng.normal(0.0, 0.22), -0.6, 0.6)),
                "peer_gap": grade - class_mean,
            }
        )

    df = pd.DataFrame(rows, columns=FEATURE_NAMES)

    # Log-odds sư phạm để gán nhãn xác suất kèm nhiễu ngẫu nhiên thực tế
    logits = (
        -3.2 * (df["grade_percent_norm"] - 0.55) * df["has_grade"]
        + 1.3 * (1.0 - df["has_grade"])
        - 1.9 * (df["completion_rate"] - 0.55)
        + 3.4 * df["missed_ratio"]
        + 1.2 * df["late_ratio"]
        + 2.6 * df["days_inactive_norm"]
        - 1.6 * df["score_trend_slope"]
        - 1.4 * df["peer_gap"]
        - 0.6
        + rng.normal(0.0, 0.35, size=len(df))
    )
    probs = 1.0 / (1.0 + np.exp(-logits))
    labels = (rng.uniform(0.0, 1.0, size=len(df)) < probs).astype(int)
    return df, labels


def train_and_save(
    model_path: Path = DEFAULT_MODEL_PATH,
    csv_path: str | None = None,
) -> Pipeline:
    """Huấn luyện Pipeline (StandardScaler + LogisticRegression) và lưu ra đĩa."""
    if csv_path:
        raw_df = pd.read_csv(csv_path)
        X = raw_df[FEATURE_NAMES]
        y = raw_df["at_risk"].astype(int).to_numpy()
    else:
        X, y = generate_training_dataset()

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )

    pipeline = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "clf",
                LogisticRegression(
                    class_weight="balanced",
                    max_iter=1000,
                    random_state=42,
                ),
            ),
        ]
    )
    pipeline.fit(X_train, y_train)

    y_pred = pipeline.predict(X_test)
    y_prob = pipeline.predict_proba(X_test)[:, 1]
    roc = roc_auc_score(y_test, y_prob)

    print("=== Risk Predictor Evaluation ===")
    print(f"ROC-AUC: {roc:.4f}")
    print(classification_report(y_test, y_pred, target_names=["Low Risk", "At Risk"]))

    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, model_path)
    print(f"Saved risk predictor model to: {model_path}")
    return pipeline


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train student risk predictor model.")
    parser.add_argument("--csv-path", type=str, default=None, help="Optional real CSV export.")
    args = parser.parse_args()
    train_and_save(csv_path=args.csv_path)
