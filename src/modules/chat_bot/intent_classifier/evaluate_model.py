import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import seaborn as sns
from sentence_transformers import SentenceTransformer
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split

from src.modules.chat_bot.intent_classifier.train_intent_model import (
    DEFAULT_DATASET_PATH,
    EMBEDDING_MODEL_NAME,
    build_intent_pipeline,
    load_intent_dataset,
)

_BASE_DIR = Path(__file__).resolve().parent
_DEFAULT_REPORT_IMAGE_PATH = _BASE_DIR / "confusion_matrix_report.png"


def run_evaluation(
    dataset_path: Path = DEFAULT_DATASET_PATH,
    report_image_path: Path = _DEFAULT_REPORT_IMAGE_PATH,
    *,
    show_plot: bool = True,
) -> None:
    """Đánh giá offline Intent Classifier (80/20 stratified split) và xuất biểu đồ ma trận nhầm lẫn."""
    print(f"Đang đọc dữ liệu từ {dataset_path}...")
    texts, labels = load_intent_dataset(dataset_path)

    # Chia tập Train / Test (80% Train, 20% Test), stratify đảm bảo cân bằng 3 lớp
    X_train_text, X_test_text, y_train, y_test = train_test_split(
        texts, labels, test_size=0.2, random_state=42, stratify=labels
    )

    print("Đang mã hóa văn bản (Embedding)...")
    embedder = SentenceTransformer(EMBEDDING_MODEL_NAME)
    X_train = embedder.encode(X_train_text)
    X_test = embedder.encode(X_test_text)

    print("Đang huấn luyện mô hình SVM...")
    clf = build_intent_pipeline()
    clf.fit(X_train, y_train)

    print("Đang đánh giá mô hình...")
    y_pred = clf.predict(X_test)

    target_names = ["Label 1 (RAG)", "Label 2 (Query)", "Label 3 (Talk)"]

    print("\n" + "=" * 50)
    print("BẢNG BÁO CÁO ĐÁNH GIÁ MÔ HÌNH - INTENT CLASSIFIER")
    print("=" * 50)
    print(classification_report(y_test, y_pred, target_names=target_names))

    cm = confusion_matrix(y_test, y_pred)

    plt.figure(figsize=(8, 6))
    sns.heatmap(
        cm,
        annot=True,
        fmt="d",
        cmap="Blues",
        xticklabels=target_names,
        yticklabels=target_names,
        annot_kws={"size": 14},
    )

    plt.xlabel("Intent mô hình dự đoán", fontsize=12, fontweight="bold")
    plt.ylabel("Intent thực tế", fontsize=12, fontweight="bold")
    plt.title(
        "Ma trận nhầm lẫn - Intent Classifier", fontsize=14, fontweight="bold", pad=20
    )
    plt.tight_layout()

    report_image_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(report_image_path, dpi=300)
    print(f"\n-> Đã lưu ảnh ma trận nhầm lẫn thành công tại: '{report_image_path}'")

    if show_plot:
        plt.show()
    else:
        plt.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Evaluate the SVM intent classifier and export a confusion matrix report."
    )
    parser.add_argument(
        "--dataset-path",
        type=str,
        default=str(DEFAULT_DATASET_PATH),
        help="Path to intent dataset JSON file.",
    )
    parser.add_argument(
        "--report-path",
        type=str,
        default=str(_DEFAULT_REPORT_IMAGE_PATH),
        help="Output path for the confusion matrix PNG.",
    )
    parser.add_argument(
        "--no-show",
        action="store_true",
        help="Save confusion matrix PNG without opening an interactive matplotlib window.",
    )
    args = parser.parse_args()

    run_evaluation(
        dataset_path=Path(args.dataset_path),
        report_image_path=Path(args.report_path),
        show_plot=not args.no_show,
    )
