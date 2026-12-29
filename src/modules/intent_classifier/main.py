import json
import logging
import re
import unicodedata
from pathlib import Path

import joblib
import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

logger = logging.getLogger(__name__)

# Định nghĩa đường dẫn tuyệt đối theo vị trí module (không phụ thuộc CWD)
_BASE_DIR = Path(__file__).resolve().parent
MODEL_PATH = _BASE_DIR / "model_storage" / "intent_classifier.pkl"
DATASET_PATH = _BASE_DIR / "data" / "intent_dataset.json"
CONFIDENCE_THRESHOLD = 0.75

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


class IntentClassifier:
    def __init__(self) -> None:
        logger.info("Loading Embedding Model for Intent Classification...")
        # Model nhỏ gọn, chạy cực nhanh trên CPU
        self.embedder = SentenceTransformer("all-MiniLM-L6-v2")
        self.clf = None

        # Load model đã train nếu có, nếu không thì train mới
        if MODEL_PATH.exists():
            logger.info("Loading existing intent model from %s", MODEL_PATH)
            self.clf = joblib.load(MODEL_PATH)
        else:
            logger.warning("No existing intent model found at %s. Training a new model...", MODEL_PATH)
            self.train()

    def train(self) -> None:
        """Huấn luyện mô hình phân loại dựa trên dataset"""
        logger.info("Starting intent classifier training process...")

        # 1. Load Dataset
        if not DATASET_PATH.exists():
            raise FileNotFoundError(f"Dataset not found at {DATASET_PATH}")

        with DATASET_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)

        texts = [normalize_intent_text(item["text"]) for item in data]
        labels = [item["label"] for item in data]

        # 2. Convert Text to Vector (Embeddings)
        logger.info("Encoding %d training texts to vectors...", len(texts))
        embeddings = self.embedder.encode(texts)

        # 3. Train Classifier (Support Vector Machine - SVM)
        # SVM hoạt động rất tốt với dữ liệu ít (few-shot) và không gian vector chiều cao
        logger.info("Fitting SVM classifier...")
        clf = make_pipeline(StandardScaler(), SVC(gamma="auto", probability=True))
        clf.fit(embeddings, labels)

        # 4. Save Model
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(clf, MODEL_PATH)
        self.clf = clf
        logger.info("Intent classifier training completed and model saved to %s", MODEL_PATH)

    def predict(self, text: str) -> int:
        """Dự đoán Intent của câu hỏi"""
        if self.clf is None:
            # Fallback nếu chưa có model
            self.train()

        # 1. Chuẩn hóa nhẹ và vector hóa câu hỏi mới
        normalized_text = normalize_intent_text(text)
        embedding = self.embedder.encode([normalized_text])

        # 2. Dự đoán xác suất cho từng class [prob_class_1, prob_class_2, prob_class_3]
        probs = self.clf.predict_proba(embedding)[0]
        classes = self.clf.classes_

        max_prob_index = int(np.argmax(probs))
        predicted_label = int(classes[max_prob_index])
        max_prob = float(probs[max_prob_index])

        logger.debug("Intent probabilities: %s", dict(zip(classes, probs, strict=True)))

        # NGƯỠNG AN TOÀN (Threshold):
        # Chỉ khi model CỰC KỲ CHẮC CHẮN (>= 0.75) đó là hỏi DB (2) hoặc Talk (3) thì mới cho đi.
        # Còn lại nếu lấp lửng, cứ đẩy về RAG (1) để tìm trong tài liệu.
        if predicted_label in (2, 3):
            if max_prob >= CONFIDENCE_THRESHOLD:
                return predicted_label
            logger.info(
                "Confidence for Class %d is %.2f (Low) -> Fallback to RAG (1)",
                predicted_label,
                max_prob,
            )
            return 1

        # Nếu model dự đoán là 1, thì trả về 1 luôn
        return 1


class IntentClassifierSingleton:
    _instance: IntentClassifier | None = None

    @staticmethod
    def get() -> IntentClassifier:
        if IntentClassifierSingleton._instance is None:
            logger.info("Initializing IntentClassifier for the first time...")
            IntentClassifierSingleton._instance = IntentClassifier()
        return IntentClassifierSingleton._instance