import logging
from pathlib import Path

import joblib
import numpy as np
from sentence_transformers import SentenceTransformer

from src.modules.chat_bot.intent_classifier.train_intent_model import (
    DEFAULT_DATASET_PATH,
    DEFAULT_MODEL_PATH,
    EMBEDDING_MODEL_NAME,
    normalize_intent_text,
    train_and_save,
)

logger = logging.getLogger(__name__)

CONFIDENCE_THRESHOLD = 0.75


class IntentClassifier:
    """Bộ phân loại ý định tin nhắn `/chat` (1=RAG, 2=Query/SQL, 3=Talk) với fallback an toàn về RAG."""

    def __init__(
        self,
        model_path: Path = DEFAULT_MODEL_PATH,
        dataset_path: Path = DEFAULT_DATASET_PATH,
    ) -> None:
        self.model_path = Path(model_path)
        self.dataset_path = Path(dataset_path)

        logger.info("Loading Embedding Model for Intent Classification...")
        # Model nhỏ gọn, chạy cực nhanh trên CPU
        self.embedder = SentenceTransformer(EMBEDDING_MODEL_NAME)
        self.clf = None

        # Load model đã train nếu có, nếu không thì train mới
        if self.model_path.exists():
            logger.info("Loading existing intent model from %s", self.model_path)
            self.clf = joblib.load(self.model_path)
        else:
            logger.warning(
                "No existing intent model found at %s. Training a new model...",
                self.model_path,
            )
            self.train()

    def train(self) -> None:
        """Huấn luyện lại mô hình SVM dựa trên dataset cấu hình và lưu ra đĩa."""
        self.clf = train_and_save(
            model_path=self.model_path,
            dataset_path=self.dataset_path,
            embedder=self.embedder,
        )

    def predict(self, text: str) -> int:
        """Dự đoán Intent của câu hỏi (1=RAG, 2=Query/SQL, 3=Talk)."""
        if self.clf is None:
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

        return 1


class IntentClassifierSingleton:
    _instance: IntentClassifier | None = None

    @staticmethod
    def get() -> IntentClassifier:
        if IntentClassifierSingleton._instance is None:
            logger.info("Initializing IntentClassifier for the first time...")
            IntentClassifierSingleton._instance = IntentClassifier()
        return IntentClassifierSingleton._instance
