import json
from pathlib import Path

import matplotlib.pyplot as plt
import seaborn as sns
from sentence_transformers import SentenceTransformer
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

try:
    from src.modules.intent_classifier.main import normalize_intent_text
except ModuleNotFoundError:
    from main import normalize_intent_text

_BASE_DIR = Path(__file__).resolve().parent
_DATASET_PATH = _BASE_DIR / "data" / "intent_dataset.json"
_REPORT_IMAGE_PATH = _BASE_DIR / "confusion_matrix_report.png"


def run_evaluation() -> None:
    # 1. Đọc dữ liệu theo đường dẫn tương đối vị trí module (không phụ thuộc CWD)
    print(f"Đang đọc dữ liệu từ {_DATASET_PATH}...")
    with _DATASET_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)

    texts = [normalize_intent_text(item["text"]) for item in data]
    labels = [item["label"] for item in data]

    # 2. Chia tập Train / Test (80% Train, 20% Test)
    # stratify=labels giúp đảm bảo tỷ lệ Lớp 1,2,3 ở Train và Test là tương đồng nhau
    X_train_text, X_test_text, y_train, y_test = train_test_split(
        texts, labels, test_size=0.2, random_state=42, stratify=labels
    )

    # 3. Vector hóa văn bản bằng MiniLM
    print("Đang mã hóa văn bản (Embedding)...")
    embedder = SentenceTransformer("all-MiniLM-L6-v2")
    X_train = embedder.encode(X_train_text)
    X_test = embedder.encode(X_test_text)

    # 4. Huấn luyện mô hình SVM khớp cấu hình production (probability=True)
    print("Đang huấn luyện mô hình SVM...")
    clf = make_pipeline(StandardScaler(), SVC(gamma="auto", probability=True))
    clf.fit(X_train, y_train)

    # 5. Yêu cầu mô hình dự đoán trên tập Test (dữ liệu nó chưa từng thấy)
    print("Đang đánh giá mô hình...")
    y_pred = clf.predict(X_test)

    # ==========================================
    # PHẦN XUẤT BÁO CÁO (OUTPUTS CHO ĐỒ ÁN)
    # ==========================================
    target_names = ["Label 1 (RAG)", "Label 2 (Query)", "Label 3 (Talk)"]

    # A. In bảng chỉ số (Precision, Recall, F1-Score) ra terminal
    print("\n" + "=" * 50)
    print("BẢNG BÁO CÁO ĐÁNH GIÁ MÔ HÌNH - INTENT CLASSIFIER")
    print("=" * 50)
    print(classification_report(y_test, y_pred, target_names=target_names))

    # B. Vẽ Ma trận nhầm lẫn (Confusion Matrix)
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
    plt.title("Ma trận nhầm lẫn - Intent Classifier", fontsize=14, fontweight="bold", pad=20)
    plt.tight_layout()

    plt.savefig(_REPORT_IMAGE_PATH, dpi=300)
    print(f"\n-> Đã lưu ảnh ma trận nhầm lẫn thành công tại: '{_REPORT_IMAGE_PATH}'")

    plt.show()


if __name__ == "__main__":
    run_evaluation()