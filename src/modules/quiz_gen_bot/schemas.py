from pydantic import BaseModel, Field, field_validator


class Question(BaseModel):
    """A single quiz question with options and the correct answer."""

    question_text: str = Field(..., description="Nội dung câu hỏi trắc nghiệm")
    options: list[str] = Field(..., description="Danh sách 4 đáp án (A, B, C, D)")
    correct_answer_index: int = Field(
        ..., description="Vị trí index (0-3) của đáp án đúng trong list options"
    )
    explanation: str = Field(
        ..., description="Giải thích chi tiết tại sao đáp án này đúng theo logic"
    )
    cognitive_level: str = Field(
        ..., description="Mức độ nhận thức (Remember, Understand, hoặc Apply)"
    )

    @field_validator("question_text", "explanation")
    @classmethod
    def validate_non_empty_text(cls, value: str) -> str:
        cleaned = str(value).strip()
        if not cleaned:
            raise ValueError("Field must not be empty")
        return cleaned

    @field_validator("options")
    @classmethod
    def validate_four_options(cls, value: list[str]) -> list[str]:
        cleaned = [str(opt).strip() for opt in value if str(opt).strip()]
        if len(cleaned) != 4:
            raise ValueError(f"Expected 4 non-empty options, got {len(cleaned)}")
        return cleaned

    @field_validator("correct_answer_index")
    @classmethod
    def validate_index_range(cls, value: int) -> int:
        if not 0 <= value <= 3:
            raise ValueError(f"correct_answer_index must be between 0 and 3, got {value}")
        return value


class GeneratedQuiz(BaseModel):
    """A generated quiz with a list of questions."""

    questions: list[Question] = Field(..., description="List of quiz questions")