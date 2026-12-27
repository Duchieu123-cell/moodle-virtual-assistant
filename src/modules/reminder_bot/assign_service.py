import logging
from typing import Any

from langchain_core.output_parsers import StrOutputParser

from src.core.config import settings
from src.core.llm import get_groq_llm
from src.modules.reminder_bot import assign_format
from src.modules.reminder_bot.prompt import PROMPT_REMINDER_ASSIGNMENT
from src.modules.reminder_bot.schemas import (
    AssignReminderRequestItem,
    AssignReminderResponse,
    FormattedReminderItem,
)
from src.modules.reminder_bot.utils import clean_plain_reminder, format_time_vn

logger = logging.getLogger(__name__)


class AssignReminderService:
    LIMIT = 4
    limit = LIMIT  # Alias giữ tương thích ngược
    _llm: Any = None

    @classmethod
    def _get_llm(cls):
        """Tái sử dụng instance ChatGroq tập trung (vẫn hỗ trợ inject `_llm` trong unit test)."""
        if cls._llm is not None:
            return cls._llm
        return get_groq_llm(settings.LLM_FAST_MODEL, temperature=0, max_retries=1)

    @staticmethod
    def _select_prompt_formats(
        *,
        submission_open: bool,
        submission_not_open: bool,
        red_list: list[dict[str, Any]],
        orange_list: list[dict[str, Any]],
        white_list: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]], str, str]:
        if submission_open and submission_not_open:
            reminder_format = assign_format.reminder_format_1
        elif submission_open:
            reminder_format = assign_format.reminder_format_2
        else:
            reminder_format = assign_format.reminder_format_3

        if red_list:
            severity_bucket = "red"
            focus_assignments = red_list
            recommend_format = (
                assign_format.recommend_format_1_1
                if len(red_list) > 1
                else assign_format.recommend_format_1_2
            )
        elif orange_list and white_list:
            severity_bucket = "orange"
            focus_assignments = orange_list
            recommend_format = assign_format.recommend_format_2
        elif orange_list:
            severity_bucket = "orange"
            focus_assignments = orange_list
            recommend_format = assign_format.recommend_format_3
        else:
            severity_bucket = "white"
            focus_assignments = white_list
            recommend_format = assign_format.recommend_format_4

        return severity_bucket, focus_assignments, reminder_format, recommend_format

    @staticmethod
    def _build_fallback_text(
        submission_open: bool,
        submission_not_open: bool,
        focus_assignments: list[dict[str, Any]],
        severity_bucket: str,
    ) -> str:
        """Tạo lời nhắc tiếng Việt chuẩn cấu trúc dòng cho chatbot.js khi LLM lỗi/timeout."""
        lines: list[str] = []
        if submission_open and submission_not_open:
            lines.append("Bạn có một số bài tập đã mở nộp, hãy sắp xếp hoàn thành trước hạn chót nhé.")
            lines.append("Ngoài ra có một số bài tập sắp mở nộp, bạn cũng nên lưu ý mốc thời gian để chuẩn bị trước.")
        elif submission_open:
            lines.append("Bạn có một số bài tập đã mở nộp, hãy sắp xếp hoàn thành trước khi hết hạn nhé.")
        else:
            lines.append("Bạn có một vài bài tập sắp mở nộp, hãy lưu ý deadline để chủ động chuẩn bị trước nhé.")

        names = [a["assignment_name"] for a in focus_assignments]
        if severity_bucket == "red":
            if len(names) > 1:
                lines.append(f"Các bài tập đang khẩn cấp cần ưu tiên theo thứ tự: {' -> '.join(names)}.")
            elif len(names) == 1:
                deadline = format_time_vn(focus_assignments[0]["assignment_duedate"])
                lines.append(f"Bài tập {names[0]} đang rất sát hạn ({deadline}), bạn hãy ưu tiên hoàn thành trước nhé.")
        elif severity_bucket == "orange":
            lines.append(f"Bạn nên bắt đầu thực hiện sớm: {', '.join(names)}.")
        elif names:
            lines.append(f"Dù chưa sát hạn, bạn nên ưu tiên xem trước {names[0]} và sắp xếp thời gian hợp lý.")

        lines.append("Chúc bạn hoàn thành tốt các bài tập đúng hạn!")
        return "\n".join(lines)

    @classmethod
    async def create_assignment_reminder(
        cls,
        list_assignments: list[dict[str, Any]],
        time_now: int,
    ) -> AssignReminderResponse:
        allowed_submission_assignments: list[FormattedReminderItem] = []
        not_allowed_submission_assignments: list[FormattedReminderItem] = []
        red_list: list[dict[str, Any]] = []
        orange_list: list[dict[str, Any]] = []
        white_list: list[dict[str, Any]] = []

        for a in list_assignments:
            duedate = format_time_vn(a["assignment_duedate"])
            if a["assignment_allowsubmissionsfromdate"] <= time_now:
                allowed_submission_assignments.append(
                    FormattedReminderItem(
                        content=f"- {a['assignment_name']} của khóa {a['course_name']} sẽ kết thúc vào {duedate}.",
                        course_module_id=a["course_module_id"],
                        severity_level=a["severity_level"],
                    )
                )
            else:
                open_date = format_time_vn(a["assignment_allowsubmissionsfromdate"])
                not_allowed_submission_assignments.append(
                    FormattedReminderItem(
                        content=(
                            f"- {a['assignment_name']} của khóa {a['course_name']} "
                            f"sẽ mở nộp vào {open_date} và kết thúc vào {duedate}."
                        ),
                        course_module_id=a["course_module_id"],
                        severity_level=a["severity_level"],
                    )
                )

            if a["severity_level"] == 1:
                red_list.append(a)
            elif a["severity_level"] == 0:
                orange_list.append(a)
            else:
                white_list.append(a)

        submission_open = len(allowed_submission_assignments) > 0
        submission_not_open = len(not_allowed_submission_assignments) > 0
        severity_bucket, focus_assignments, reminder_format, recommend_format = (
            cls._select_prompt_formats(
                submission_open=submission_open,
                submission_not_open=submission_not_open,
                red_list=red_list,
                orange_list=orange_list,
                white_list=white_list,
            )
        )

        total_focus = len(focus_assignments)
        prompt_input = "\n".join(
            f"assignment_name: {a['assignment_name']}\n"
            f"assignment_priority: {total_focus - idx}\n"
            f"assignment_deadline_at: {format_time_vn(a['assignment_duedate'])}\n"
            for idx, a in enumerate(focus_assignments)
        )
        logger.debug("Assignment reminder input:\n%s", prompt_input)

        min_required_lines = 2 if (submission_open and submission_not_open) else 1
        reminder_text = ""

        try:
            chain = PROMPT_REMINDER_ASSIGNMENT | cls._get_llm() | StrOutputParser()
            raw_reminder = await chain.ainvoke(
                {
                    "input": prompt_input,
                    "number_of_assignments": total_focus,
                    "reminder_format": reminder_format.strip(),
                    "recommend_format": recommend_format.strip(),
                }
            )
            cleaned = clean_plain_reminder(raw_reminder)
            non_empty_lines = [ln for ln in cleaned.splitlines() if ln.strip()]
            if len(non_empty_lines) >= min_required_lines:
                reminder_text = cleaned
            else:
                logger.warning(
                    "Assignment reminder LLM output had %d lines (< %d required); using fallback.",
                    len(non_empty_lines),
                    min_required_lines,
                )
        except Exception as exc:
            logger.warning("Assignment reminder LLM failed (%s); using deterministic fallback.", exc)

        if not reminder_text:
            reminder_text = cls._build_fallback_text(
                submission_open=submission_open,
                submission_not_open=submission_not_open,
                focus_assignments=focus_assignments,
                severity_bucket=severity_bucket,
            )

        logger.debug("Assignment reminder:\n%s", reminder_text)
        return AssignReminderResponse(
            response=reminder_text,
            allowed_submission_assignments=allowed_submission_assignments,
            not_allowed_submission_assignments=not_allowed_submission_assignments,
        )

    @classmethod
    async def check_assignment(cls, request: AssignReminderRequestItem) -> AssignReminderResponse:
        assignments: list[dict[str, Any]] = []
        for course in request.reminder_data:
            logger.info(
                "Processing Course: %s (assignments=%d)",
                course.course_name,
                len(course.assignments_pending),
            )
            for assignment in course.assignments_pending:
                assignments.append(
                    {
                        "assignment_name": assignment.assignment_name,
                        "assignment_duedate": assignment.assignment_duedate,
                        "assignment_allowsubmissionsfromdate": assignment.assignment_allowsubmissionsfromdate,
                        "course_name": course.course_name,
                        "course_module_id": assignment.course_module_id,
                    }
                )

        if not assignments:
            logger.info("User %d has no assignments available", request.user_id)
            return AssignReminderResponse(
                response="Bạn không có bài tập nào cần nhắc nhở.",
                allowed_submission_assignments=[],
                not_allowed_submission_assignments=[],
            )

        assignments.sort(
            key=lambda a: (a["assignment_duedate"], a["assignment_allowsubmissionsfromdate"])
        )
        reminders: list[dict[str, Any]] = []
        for a in assignments[: cls.LIMIT]:
            time_left_sec = max(a["assignment_duedate"] - request.time_now, 0)
            time_left_hours = time_left_sec / 3600.0
            if time_left_hours <= 7 * 24:
                a["severity_level"] = 1
            elif time_left_hours <= 14 * 24:
                a["severity_level"] = 0
            else:
                a["severity_level"] = -1
            reminders.append(a)

        return await cls.create_assignment_reminder(reminders, request.time_now)
