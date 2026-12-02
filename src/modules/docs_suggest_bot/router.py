from fastapi import APIRouter

from src.modules.docs_suggest_bot.schemas import DocsSuggestResponse, Quizzes
from src.modules.docs_suggest_bot.service import DocsSuggestService

router = APIRouter(
    tags=["Docs Suggest Bot"]
)


@router.post("/docs_suggest", response_model=DocsSuggestResponse)
async def get_docs_suggest(request: Quizzes) -> DocsSuggestResponse:
    return await DocsSuggestService.check_docs(request)
