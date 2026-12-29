import argparse
import json
import logging
from pathlib import Path
import re
import unicodedata

import joblib
from sentence_transformers import SentenceTransformer
from sklearn.model_selection import StratifiedKFold, cross_validate
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

logger = logging.getLogger(__name__)

EMBEDDING_MODEL_NAME = "all-MiniLM-L6-v2"
VALID_LABELS: tuple[int, ...] = (1, 2, 3)

# Định nghĩa đường dẫn tuyệt đối theo vị trí module (không phụ thuộc CWD)
_BASE_DIR = Path(__file__).resolve().parent
DEFAULT_MODEL_PATH = _BASE_DIR / "model_storage" / "intent_classifier.pkl"
DEFAULT_DATASET_PATH = _BASE_DIR / "data" / "intent_dataset.json"

# Alias tương thích ngược cho tests / caller cũ
MODEL_PATH = DEFAULT_MODEL_PATH
DATASET_PATH = DEFAULT_DATASET_PATH

# Chuẩn hóa tên hoạt động Moodle dạng ghép (vd: Quiz1-AlgorithmComplexity -> quiz 1, Assignment2_Pointer -> assignment 2)
# để từ khóa chuyên ngành trong tên bài không kéo nhầm câu Query (hạn nộp, điểm số) về nhánh RAG.
_COMPOUND_ACTIVITY_RE = re.compile(
    r"(?i)\b(quizz?|assignment|assign|btl|lab|bkt|kt|test|exam)\s*(\d+)\s*[-_]\s*[a-z0-9_+.#-]+"
)
_ATTACHED_ACTIVITY_NUM_RE = re.compile(
    r"(?i)\b(quizz?|assignment|assign|btl|lab|bkt|kt|test|exam)(\d+)\b"
)


def normalize_intent_text(text: str) -> str:
    """Chuẩn hóa nhẹ văn bản trước khi mã hóa: Unicode NFC, tách định danh hoạt động ghép, gom khoảng trắng và chữ thường."""
    cleaned = unicodedata.normalize("NFC", str(text or ""))
    cleaned = _COMPOUND_ACTIVITY_RE.sub(r"\1 \2", cleaned)
    cleaned = _ATTACHED_ACTIVITY_NUM_RE.sub(r"\1 \2", cleaned)
    return " ".join(cleaned.strip().split()).lower()


def load_intent_dataset(
    dataset_path: str | Path = DEFAULT_DATASET_PATH,
) -> tuple[list[str], list[int]]:
    """
    Nạp và kiểm tra hợp lệ tập dữ liệu intent JSON (mỗi phần tử gồm {"text", "label" in {1, 2, 3}}).
    Trả về (normalized_texts, labels).
    """
    path = Path(dataset_path)
    if not path.exists():
        raise FileNotFoundError(f"Intent dataset not found at {path}")

    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, list) or not data:
        raise ValueError(f"Intent dataset at {path} must be a non-empty JSON list.")

    texts: list[str] = []
    labels: list[int] = []
    seen_texts: set[str] = set()
    duplicate_count = 0

    for idx, item in enumerate(data):
        if not isinstance(item, dict) or "text" not in item or "label" not in item:
            raise ValueError(
                f"Entry #{idx} in {path} must be an object with 'text' and 'label' keys."
            )
        label = item["label"]
        if isinstance(label, bool) or not isinstance(label, int) or label not in VALID_LABELS:
            raise ValueError(
                f"Entry #{idx} in {path} has invalid label {label!r}; expected one of {VALID_LABELS}."
            )
        normalized = normalize_intent_text(item["text"])
        if not normalized:
            raise ValueError(f"Entry #{idx} in {path} has empty normalized text.")
        if normalized in seen_texts:
            duplicate_count += 1
        seen_texts.add(normalized)
        texts.append(normalized)
        labels.append(label)

    unique_labels = set(labels)
    if unique_labels != set(VALID_LABELS):
        raise ValueError(
            f"Intent dataset at {path} must contain all labels {VALID_LABELS}, found: {sorted(unique_labels)}."
        )

    if duplicate_count > 0:
        logger.warning(
            "Found %d duplicate normalized entries in intent dataset %s.",
            duplicate_count,
            path,
        )

    return texts, labels


def build_intent_pipeline() -> Pipeline:
    """Tạo pipeline chuẩn hóa + SVM dùng chung cho huấn luyện và đánh giá."""
    return make_pipeline(StandardScaler(), SVC(gamma="auto", probability=True))


def train_and_save(
    model_path: str | Path = DEFAULT_MODEL_PATH,
    dataset_path: str | Path = DEFAULT_DATASET_PATH,
    *,
    embedder: SentenceTransformer | None = None,
    run_cv: bool = False,
    random_state: int = 42,
) -> Pipeline:
    """Huấn luyện mô hình phân loại Intent (MiniLM embeddings + StandardScaler + SVC) và lưu ra đĩa."""
    logger.info("Starting intent classifier training process...")

    texts, labels = load_intent_dataset(dataset_path)
    model_embedder = embedder or SentenceTransformer(EMBEDDING_MODEL_NAME)

    logger.info("Encoding %d training texts to vectors...", len(texts))
    embeddings = model_embedder.encode(texts)

    if run_cv:
        min_class_count = min(labels.count(lbl) for lbl in VALID_LABELS)
        n_splits = min(5, min_class_count)
        if n_splits >= 2:
            cv = StratifiedKFold(
                n_splits=n_splits, shuffle=True, random_state=random_state
            )
            cv_res = cross_validate(
                build_intent_pipeline(),
                embeddings,
                labels,
                cv=cv,
                scoring=("accuracy", "f1_macro"),
            )
            print("=== Intent Classifier Cross-Validation ===")
            print(
                f"{n_splits}-fold Accuracy : "
                f"{cv_res['test_accuracy'].mean():.4f} +/- {cv_res['test_accuracy'].std():.4f}"
            )
            print(
                f"{n_splits}-fold Macro-F1 : "
                f"{cv_res['test_f1_macro'].mean():.4f} +/- {cv_res['test_f1_macro'].std():.4f}"
            )

    logger.info("Fitting SVM classifier on %d samples...", len(texts))
    clf = build_intent_pipeline()
    clf.fit(embeddings, labels)

    output_path = Path(model_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(clf, output_path)
    logger.info(
        "Intent classifier training completed and model saved to %s", output_path
    )
    return clf


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(
        description="Train and save the SVM intent classifier model."
    )
    parser.add_argument(
        "--dataset-path",
        type=str,
        default=str(DEFAULT_DATASET_PATH),
        help="Path to intent dataset JSON file.",
    )
    parser.add_argument(
        "--model-path",
        type=str,
        default=str(DEFAULT_MODEL_PATH),
        help="Output path for trained scikit-learn pipeline (.pkl).",
    )
    parser.add_argument(
        "--skip-cv",
        action="store_true",
        help="Skip 5-fold Stratified CV summary before fitting on the full dataset.",
    )
    parser.add_argument(
        "--random-state",
        type=int,
        default=42,
        help="Random seed for StratifiedKFold cross-validation.",
    )
    args = parser.parse_args()

    train_and_save(
        model_path=Path(args.model_path),
        dataset_path=Path(args.dataset_path),
        run_cv=not args.skip_cv,
        random_state=args.random_state,
    )
    print(f"Training completed and model saved to: {args.model_path}")
