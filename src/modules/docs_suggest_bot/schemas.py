import logging
from typing import Literal

from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)


class Question(BaseModel):
    question_content: str
    answers: list[str] = Field(default_factory=list)


class Quiz(BaseModel):
    quiz_id: int
    quiz_name: str
    course_name: str
    questions: list[Question] = Field(default_factory=list)
    type: Literal["new", "lowscore"] = "new"
    grade: float | None = None
    sumgrade: float | None = None

    @field_validator("type", mode="before")
    @classmethod
    def normalize_quiz_type(cls, value: object) -> str:
        normalized = str(value).strip().lower() if value is not None else "new"
        if normalized in ("new", "lowscore"):
            return normalized
        logger.warning(
            "Unexpected quiz type '%s' in docs_suggest payload; falling back to 'new'.",
            value,
        )
        return "new"


class Quizzes(BaseModel):
    quizzes_data: list[Quiz] = Field(default_factory=list)


class FileInfoItem(BaseModel):
    filename: str
    fileurl: str
    pagenumber: int


class QuizDocSuggestion(BaseModel):
    quiz_id: int
    content: str
    fileinfos: list[FileInfoItem] = Field(default_factory=list)


class DocsSuggestResponse(BaseModel):
    docs_data: list[QuizDocSuggestion] = Field(default_factory=list)


class TranslatedQueryItem(BaseModel):
    id: int
    translated_query: str


class BatchQueryTranslations(BaseModel):
    items: list[TranslatedQueryItem] = Field(default_factory=list)
