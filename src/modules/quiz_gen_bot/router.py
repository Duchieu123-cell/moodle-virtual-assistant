import logging

from fastapi import APIRouter, File, Form, UploadFile

from src.modules.quiz_gen_bot.schemas import GeneratedQuiz
from src.modules.quiz_gen_bot.service import QuizGenService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Quiz Generation Bot"])


@router.post("/generate_quiz", response_model=GeneratedQuiz)
async def generate_quiz(
    prompt: str = Form(""),
    num_easy: int = Form(5),
    num_medium: int = Form(5),
    num_hard: int = Form(5),
    file: UploadFile | None = File(None),  # File đính kèm (nếu có) để tạo câu hỏi từ nội dung file
):
    # Một số client/form gửi UploadFile rỗng (filename="") khi không chọn file
    normalized_file = file if (file is not None and (file.filename or "").strip()) else None
    logger.info(
        "POST /generate_quiz: prompt_len=%d, counts=(%d,%d,%d), has_file=%s, filename=%r, content_type=%r",
        len(prompt or ""),
        num_easy,
        num_medium,
        num_hard,
        normalized_file is not None,
        normalized_file.filename if normalized_file else None,
        normalized_file.content_type if normalized_file else None,
    )
    return await QuizGenService.quiz_generate_process(
        prompt, num_easy, num_medium, num_hard, normalized_file
    )

