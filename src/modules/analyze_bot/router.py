from fastapi import APIRouter

from src.modules.analyze_bot.schemas import (
    AnalyzeCourseRequest,
    AnalyzeCourseResponse,
    AnalyzeStudentRequest,
    AnalyzeStudentResponse,
)
from src.modules.analyze_bot.service import AnalyzeService

router = APIRouter(
    prefix="/analyze",
    tags=["Analyze Bot"],
)


@router.post("/course", response_model=AnalyzeCourseResponse)
async def analyze_course(request: AnalyzeCourseRequest):
    return await AnalyzeService.analyze_course(request)


@router.post("/student", response_model=AnalyzeStudentResponse)
async def analyze_student(request: AnalyzeStudentRequest):
    return await AnalyzeService.analyze_student(request)
