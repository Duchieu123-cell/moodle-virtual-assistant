from fastapi import APIRouter

from src.modules.reminder_bot.schemas import (
    AssignReminderRequestItem,
    AssignReminderResponse,
    QuizReminderRequestItem,
    QuizReminderResponse,
)
from src.modules.reminder_bot.service import (
    AssignReminderService,
    QuizReminderService,
)

router = APIRouter(
    prefix="/reminder",
    tags=["Reminder Bot"]
)


@router.post("/assignment", response_model=AssignReminderResponse)
async def get_assignment_reminder(request: AssignReminderRequestItem) -> AssignReminderResponse:
    return await AssignReminderService.check_assignment(request)


@router.post("/quiz", response_model=QuizReminderResponse)
async def get_quiz_reminder(request: QuizReminderRequestItem) -> QuizReminderResponse:
    return await QuizReminderService.check_quiz(request)
