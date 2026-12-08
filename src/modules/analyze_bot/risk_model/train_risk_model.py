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

TARGET_COLUMN = "at_risk"
PROFILE_GROUP_COLUMN = "profile_group"

PROFILE_GROUPS = (
    "stable_active",
    "silent_dropout",
    "academic_struggling",
    "zero_grade_inactive",
    "borderline",
)

DEFAULT_DATASET_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "risk_dataset.csv"
)

DEFAULT_MODEL_PATH = (
    Path(__file__).resolve().parents[1] / "model_storage" / "risk_predictor.pkl"
)


def build_synthetic_dataframe(
    n_samples: int = 3000, random_state: int = 42
) -> pd.DataFrame:
    """
    Tạo tập dữ liệu hành vi học tập chuẩn hóa trên miền LMS (gồm 8 đặc trưng,
    nhãn at_risk và cột mô tả profile_group cho 5 nhóm hồ sơ) để xuất CSV hoặc huấn luyện.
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
                PROFILE_GROUP_COLUMN: "stable_active",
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
                PROFILE_GROUP_COLUMN: "silent_dropout",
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
                PROFILE_GROUP_COLUMN: "academic_struggling",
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
                PROFILE_GROUP_COLUMN: "zero_grade_inactive",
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
                PROFILE_GROUP_COLUMN: "borderline",
            }
        )

    df = pd.DataFrame(rows, columns=[*FEATURE_NAMES, PROFILE_GROUP_COLUMN])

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
    df[TARGET_COLUMN] = (rng.uniform(0.0, 1.0, size=len(df)) < probs).astype(int)

    return df[[*FEATURE_NAMES, TARGET_COLUMN, PROFILE_GROUP_COLUMN]]


def generate_training_dataset(
    n_samples: int = 3000, random_state: int = 42
) -> tuple[pd.DataFrame, np.ndarray]:
    """
    Trả về (X[FEATURE_NAMES], y) từ bộ sinh dữ liệu mô phỏng (giữ tương thích ngược).
    """
    full_df = build_synthetic_dataframe(
        n_samples=n_samples, random_state=random_state
    )
    X = full_df[FEATURE_NAMES].copy()
    y = full_df[TARGET_COLUMN].astype(int).to_numpy()
    return X, y


def export_synthetic_dataset(
    dataset_path: Path = DEFAULT_DATASET_PATH,
    n_samples: int = 3000,
    random_state: int = 42,
) -> Path:
    """Sinh tập dữ liệu mô phỏng (kèm cột profile_group) và xuất ra file CSV."""
    output_path = Path(dataset_path)
    full_df = build_synthetic_dataframe(
        n_samples=n_samples, random_state=random_state
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    full_df.to_csv(output_path, index=False, float_format="%.6f")

    total = len(full_df)
    at_risk_total = int(full_df[TARGET_COLUMN].sum())
    print(f"Exported synthetic risk dataset to: {output_path}")
    print(
        f"Total rows: {total} | Low Risk (0): {total - at_risk_total} | "
        f"At Risk (1): {at_risk_total} ({(at_risk_total / total) * 100:.1f}%)"
    )
    for group in PROFILE_GROUPS:
        grp_df = full_df[full_df[PROFILE_GROUP_COLUMN] == group]
        if len(grp_df) > 0:
            grp_risk = int(grp_df[TARGET_COLUMN].sum())
            print(
                f"  - {group:<20}: {len(grp_df):4d} rows | "
                f"At Risk: {grp_risk:4d} ({(grp_risk / len(grp_df)) * 100:5.1f}%)"
            )
    return output_path


def load_training_dataset(csv_path: str | Path) -> tuple[pd.DataFrame, np.ndarray]:
    """
    Nạp và kiểm tra hợp lệ tập dữ liệu CSV (chỉ yêu cầu 8 cột FEATURE_NAMES + at_risk;
    các cột mô tả tùy chọn như profile_group sẽ được bỏ qua khi huấn luyện).
    """
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Training dataset not found: {path}")

    raw_df = pd.read_csv(path)
    if raw_df.empty:
        raise ValueError(f"Training dataset is empty: {path}")

    required_columns = [*FEATURE_NAMES, TARGET_COLUMN]
    missing_cols = [col for col in required_columns if col not in raw_df.columns]
    if missing_cols:
        raise ValueError(f"Missing required columns in {path}: {missing_cols}")

    x_cols: dict[str, pd.Series] = {}
    for col in FEATURE_NAMES:
        numeric_col = pd.to_numeric(raw_df[col], errors="coerce")
        if numeric_col.isna().any():
            raise ValueError(
                f"Column '{col}' in {path} contains missing or non-numeric values."
            )
        if not np.isfinite(numeric_col.to_numpy(dtype=float)).all():
            raise ValueError(f"Column '{col}' in {path} contains infinite values.")
        x_cols[col] = numeric_col.astype(float)
    X = pd.DataFrame(x_cols, columns=FEATURE_NAMES)

    target_numeric = pd.to_numeric(raw_df[TARGET_COLUMN], errors="coerce")
    if target_numeric.isna().any():
        raise ValueError(
            f"Target column '{TARGET_COLUMN}' in {path} contains missing or non-numeric values."
        )
    target_floats = target_numeric.to_numpy(dtype=float)
    if not np.isfinite(target_floats).all():
        raise ValueError(
            f"Target column '{TARGET_COLUMN}' in {path} contains infinite values."
        )
    valid_mask = np.isin(target_floats, [0.0, 1.0])
    if not np.all(valid_mask):
        invalid_vals = sorted(set(target_floats[~valid_mask].tolist()))
        raise ValueError(
            f"Target column '{TARGET_COLUMN}' in {path} must contain only 0 or 1, found: {invalid_vals}"
        )

    y = target_floats.astype(int)
    unique_classes = set(np.unique(y).tolist())
    if unique_classes != {0, 1}:
        raise ValueError(
            f"Target column '{TARGET_COLUMN}' in {path} must contain both classes 0 and 1, found: {sorted(unique_classes)}"
        )

    return X, y


def train_and_save(
    model_path: Path = DEFAULT_MODEL_PATH,
    csv_path: str | Path | None = None,
    regenerate_data: bool = False,
    n_samples: int = 3000,
    random_state: int = 42,
) -> Pipeline:
    """Huấn luyện Pipeline (StandardScaler + LogisticRegression) từ CSV và lưu ra đĩa."""
    if csv_path is not None and regenerate_data:
        raise ValueError(
            "Cannot combine custom 'csv_path' with 'regenerate_data=True' "
            "to avoid overwriting custom/real datasets."
        )

    if csv_path is not None:
        dataset_path = Path(csv_path)
    else:
        dataset_path = DEFAULT_DATASET_PATH
        if regenerate_data or not dataset_path.exists():
            export_synthetic_dataset(
                dataset_path=dataset_path,
                n_samples=n_samples,
                random_state=random_state,
            )

    X, y = load_training_dataset(dataset_path)
    print(f"Loaded training dataset from: {dataset_path} ({len(X)} rows)")

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=random_state, stratify=y
    )

    pipeline = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "clf",
                LogisticRegression(
                    class_weight="balanced",
                    max_iter=1000,
                    random_state=random_state,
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

    output_model_path = Path(model_path)
    output_model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, output_model_path)
    print(f"Saved risk predictor model to: {output_model_path}")
    return pipeline


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Export dataset and/or train student risk predictor model."
    )
    parser.add_argument(
        "--csv-path",
        type=str,
        default=None,
        help="Optional custom CSV export (defaults to src/modules/analyze_bot/data/risk_dataset.csv).",
    )
    parser.add_argument(
        "--model-path",
        type=str,
        default=str(DEFAULT_MODEL_PATH),
        help="Output path for trained scikit-learn pipeline (.pkl).",
    )
    parser.add_argument(
        "--regenerate-data",
        action="store_true",
        help="Regenerate default synthetic risk_dataset.csv before training.",
    )
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Only export/regenerate default risk_dataset.csv without retraining the model.",
    )
    parser.add_argument(
        "--n-samples",
        type=int,
        default=3000,
        help="Number of synthetic samples when exporting/regenerating data.",
    )
    parser.add_argument(
        "--random-state",
        type=int,
        default=42,
        help="Random seed for synthetic data generation and train/test split.",
    )
    args = parser.parse_args()

    if args.export_only:
        if args.csv_path is not None:
            raise ValueError(
                "Cannot combine '--export-only' with '--csv-path' "
                "to avoid overwriting custom/real datasets."
            )
        export_synthetic_dataset(
            dataset_path=DEFAULT_DATASET_PATH,
            n_samples=args.n_samples,
            random_state=args.random_state,
        )
    else:
        train_and_save(
            model_path=Path(args.model_path),
            csv_path=args.csv_path,
            regenerate_data=args.regenerate_data,
            n_samples=args.n_samples,
            random_state=args.random_state,
        )
