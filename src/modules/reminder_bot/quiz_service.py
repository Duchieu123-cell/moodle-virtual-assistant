import logging
from datetime import datetime
from typing import Any

from langchain_core.output_parsers import StrOutputParser

from src.core.config import settings
from src.core.llm import get_groq_llm
from src.modules.reminder_bot import quiz_format
from src.modules.reminder_bot.prompt import PROMPT_REMINDER_QUIZ
from src.modules.reminder_bot.scheduler import (
    BREAK_TIME_SEC,
    DEFAULT_QUIZ_DURATION_SEC,
    MIN_SAFETY_BUFFER_SEC,
    ORANGE_URGENT_THRESHOLD_HOURS,
    RED_URGENT_THRESHOLD_HOURS,
    SLEEP_HOUR,
    SMOOTH,
    STRATEGIES,
    WAKE_HOUR,
    choose_best_arm,
    compute_quiz_priority,
    find_next_slot,
    suggest_schedule_for_white_quizzes,
)
from src.modules.reminder_bot.schemas import (
    ArmState,
    FormattedReminderItem,
    QuizReminderRequestItem,
    QuizReminderResponse,
    QuizTimeSuggestionItem,
    RemindedQuizLogItem,
)
from src.modules.reminder_bot.utils import clean_plain_reminder, format_time_vn

logger = logging.getLogger(__name__)


class QuizReminderService:
    LIMIT = 4
    limit = LIMIT
    SMOOTH = SMOOTH
    RED_URGENT_THRESHOLD = RED_URGENT_THRESHOLD_HOURS
    ORANGE_URGENT_THRESHOLD = ORANGE_URGENT_THRESHOLD_HOURS
    MIN_SAFETY_BUFFER_SEC = MIN_SAFETY_BUFFER_SEC
    DEFAULT_QUIZ_DURATION_SEC = DEFAULT_QUIZ_DURATION_SEC
    BREAK_TIME_SEC = BREAK_TIME_SEC
    WAKE_HOUR = WAKE_HOUR
    SLEEP_HOUR = SLEEP_HOUR
    STRATEGIES = STRATEGIES

    _llm: Any = None

    @classmethod
    def _get_llm(cls):
        """Tái sử dụng instance ChatGroq nhẹ (vẫn hỗ trợ inject `_llm` trong unit test)."""
        if cls._llm is not None:
            return cls._llm
        return get_groq_llm(settings.LLM_FAST_MODEL, temperature=0, max_retries=1)

    @staticmethod
    def find_next_slot(
        start_search_ts: int,
        time_close_ts: int,
        time_limit_sec: int,
    ) -> datetime | None:
        return find_next_slot(start_search_ts, time_close_ts, time_limit_sec)

    @staticmethod
    def suggest_schedule_for_white_quizzes(
        white_quizzes_sorted: list[dict[str, Any]],
        time_now: int,
        has_urgent_quizzes: bool = False,
    ) -> dict[int, int | None]:
        return suggest_schedule_for_white_quizzes(
            white_quizzes_sorted,
            time_now,
            has_urgent_quizzes=has_urgent_quizzes,
        )

    @staticmethod
    def choose_best_arm(
        arms_state: list[ArmState] | list[dict[str, Any]],
    ) -> tuple[int, dict[str, float]]:
        return choose_best_arm(arms_state)

    @staticmethod
    def _compute_quiz_priority(
        time_close: int,
        missed_count: int,
        total_quizzes: int,
        time_now: int,
        w_time: float,
        w_missed: float,
    ) -> tuple[float, int]:
        return compute_quiz_priority(
            time_close=time_close,
            missed_count=missed_count,
            total_quizzes=total_quizzes,
            time_now=time_now,
            w_time=w_time,
            w_missed=w_missed,
        )

    @staticmethod
    def _build_white_schedule_payload(
        white_quizzes: list[dict[str, Any]],
        time_now: int,
        *,
        has_urgent_quizzes: bool,
    ) -> tuple[str, list[QuizTimeSuggestionItem]]:
        if not white_quizzes:
            return "", []

        suggestions_map = suggest_schedule_for_white_quizzes(
            white_quizzes,
            time_now,
            has_urgent_quizzes=has_urgent_quizzes,
        )
        suggestion_list = [
            QuizTimeSuggestionItem(
                quiz_id=q["quiz_id"],
                quiz_name=q["quiz_name"],
                course_name=q["course_name"],
                course_module_id=q["course_module_id"],
                suggested_time=int(suggested_ts),
            )
            for q in white_quizzes
            if (suggested_ts := suggestions_map.get(q["quiz_id"])) is not None
        ]

        suggestion_title = ""
        if len(suggestion_list) == 1:
            suggestion_title = (
                "Ưu tiên hoàn thành các quiz khẩn cấp. Đối với quiz chưa khẩn cấp, "
                "bạn có thể tham khảo thời gian đề xuất:"
                if has_urgent_quizzes
                else "Thời gian đề xuất cho bạn thực hiện quiz:"
            )
        elif len(suggestion_list) > 1:
            suggestion_title = (
                "Với các quiz chưa khẩn cấp, mình đề xuất các khung giờ:"
                if has_urgent_quizzes
                else "Một số thời gian đề xuất cho bạn thực hiện:"
            )

        return suggestion_title, suggestion_list

    @staticmethod
    def _select_prompt_formats(
        red_quizzes: list[dict[str, Any]],
        orange_quizzes: list[dict[str, Any]],
        white_quizzes: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]], str, str]:
        """Chọn nhóm ưu tiên cao nhất để đưa vào prompt LLM (không trộn mức thấp đứng trước mức cao)."""
        if red_quizzes:
            if len(red_quizzes) > 1:
                return (
                    "red",
                    red_quizzes,
                    quiz_format.reminder_format_5_1,
                    quiz_format.recommend_format_5_1,
                )
            return (
                "red",
                red_quizzes,
                quiz_format.reminder_format_5_2,
                quiz_format.recommend_format_5_2,
            )

        if orange_quizzes and white_quizzes:
            if len(orange_quizzes) == 1:
                return (
                    "orange",
                    orange_quizzes,
                    quiz_format.reminder_format_6_1,
                    quiz_format.recommend_format_6_1,
                )
            return (
                "orange",
                orange_quizzes,
                quiz_format.reminder_format_6_2,
                quiz_format.recommend_format_6_2,
            )

        if orange_quizzes:
            return (
                "orange",
                orange_quizzes,
                quiz_format.reminder_format_7_1 if len(orange_quizzes) > 1 else quiz_format.reminder_format_7_2,
                quiz_format.recommend_format_7 if len(orange_quizzes) > 1 else "",
            )

        return (
            "white",
            white_quizzes,
            quiz_format.reminder_format_8_1 if len(white_quizzes) > 1 else quiz_format.reminder_format_8_2,
            quiz_format.recommend_format_8 if len(white_quizzes) > 1 else "",
        )

    @staticmethod
    def _build_fallback_text(
        focus_quizzes: list[dict[str, Any]],
        severity_bucket: str,
        has_other_quizzes: bool,
    ) -> str:
        """Tạo lời nhắc quiz tiếng Việt thân thiện khi Groq 429/timeout (dòng 1 là câu mở đầu cho chatbot.js)."""
        names = [q["quiz_name"] for q in focus_quizzes]
        lines: list[str] = []

        if severity_bucket == "red":
            if len(names) > 1:
                lines.append(f"Bạn đang có các bài quiz {', '.join(names)} sắp hết hạn, hãy ưu tiên hoàn thành sớm nhé.")
                lines.append(f"Mình đề xuất bạn thực hiện theo thứ tự: {' -> '.join(names)}.")
            else:
                lines.append(f"Bài quiz {names[0]} đang trong tình trạng khẩn cấp, bạn hãy ưu tiên hoàn thành trước tiên nhé.")
                if has_other_quizzes:
                    lines.append("Các bài quiz còn lại bạn có thể sắp xếp thực hiện sau.")
        elif severity_bucket == "orange":
            if len(names) > 1:
                lines.append(f"Bạn có một số bài quiz {', '.join(names)} khá gần hạn chót, hãy ôn tập và làm bài sớm nhé.")
                lines.append(f"Mình đề xuất thứ tự ưu tiên: {' -> '.join(names)}.")
            else:
                lines.append(f"Bài quiz {names[0]} đang khá gần hạn chót, bạn hãy ôn tập và thực hiện trước nhé.")
            if has_other_quizzes:
                lines.append("Phần còn lại bạn có thể sắp xếp linh hoạt theo thời gian của mình.")
        else:
            if len(names) > 1:
                lines.append(f"Hiện tại bạn có các bài quiz {', '.join(names)} chưa quá gấp nhưng nên bắt đầu ôn tập sớm nhé.")
                lines.append(f"Mình đề xuất thực hiện theo thứ tự: {' -> '.join(names)}.")
            else:
                lines.append(f"Hiện tại bạn có bài quiz {names[0]}; dù còn thời gian nhưng bạn nên ôn tập và sớm hoàn thành nhé.")

        lines.append("Chúc bạn làm bài thật tốt và đạt điểm cao!")
        return "\n".join(lines)

    @classmethod
    async def create_quiz_reminder(
        cls,
        list_quizzes: list[dict[str, Any]],
        time_now: int,
    ) -> QuizReminderResponse:
        formatted_quizzes: list[FormattedReminderItem] = []
        red_quizzes: list[dict[str, Any]] = []
        orange_quizzes: list[dict[str, Any]] = []
        white_quizzes: list[dict[str, Any]] = []

        for idx, q in enumerate(list_quizzes):
            close_vn = format_time_vn(q["quiz_time_close"])
            if idx % 2 == 0:
                content = f"- {q['quiz_name']} của khóa {q['course_name']} sẽ kết thúc vào {close_vn}."
            else:
                content = f"- {q['quiz_name']} thuộc khóa {q['course_name']} sẽ đóng lúc {close_vn}."

            formatted_quizzes.append(
                FormattedReminderItem(
                    content=content,
                    course_module_id=q["course_module_id"],
                    severity_level=q["severity_level"],
                )
            )

            if q["severity_level"] == 1:
                red_quizzes.append(q)
            elif q["severity_level"] == 0:
                orange_quizzes.append(q)
            else:
                white_quizzes.append(q)

        suggestion_title, suggestion_list = cls._build_white_schedule_payload(
            white_quizzes,
            time_now,
            has_urgent_quizzes=bool(red_quizzes or orange_quizzes),
        )
        logger.debug("Selected quiz schedule suggestions: %s", suggestion_list)

        severity_bucket, focus_quizzes, reminder_format, recommend_format = (
            cls._select_prompt_formats(red_quizzes, orange_quizzes, white_quizzes)
        )

        total_focus = len(focus_quizzes)
        prompt_input = "\n".join(
            f"quiz_name: {q['quiz_name']}\nquiz_priority: {total_focus - idx}\n"
            for idx, q in enumerate(focus_quizzes)
        )
        logger.debug("Quiz reminder prompt input:\n%s", prompt_input)

        reminder_text = ""
        try:
            chain = PROMPT_REMINDER_QUIZ | cls._get_llm() | StrOutputParser()
            raw_reminder = await chain.ainvoke(
                {
                    "input": prompt_input,
                    "number_of_quizzes": total_focus,
                    "reminder_format": reminder_format.strip(),
                    "recommend_format": recommend_format.strip(),
                }
            )
            reminder_text = clean_plain_reminder(raw_reminder)
        except Exception as exc:
            logger.warning("Quiz reminder LLM failed (%s); using deterministic fallback.", exc)

        if not reminder_text:
            reminder_text = cls._build_fallback_text(
                focus_quizzes=focus_quizzes,
                severity_bucket=severity_bucket,
                has_other_quizzes=(len(list_quizzes) > len(focus_quizzes)),
            )

        logger.debug("Quiz reminder:\n%s", reminder_text)

        # Chọn quiz khẩn cấp (red) ưu tiên cao nhất mà giảng viên cho phép gợi ý tài liệu loại "new"
        doc_needed_quizid = next(
            (q["quiz_id"] for q in red_quizzes if q.get("allow_new_doc_suggest", True)),
            0,
        )

        return QuizReminderResponse(
            response=reminder_text,
            formatted_quizzes=formatted_quizzes,
            suggestion_title=suggestion_title,
            suggestion_list=suggestion_list,
            doc_needed_quizid=doc_needed_quizid,
            reminded_quizzes=[],
        )

    @classmethod
    async def check_quiz(cls, request: QuizReminderRequestItem) -> QuizReminderResponse:
        # === BƯỚC 1: CHỌN CHIẾN LƯỢC (ARM) ===
        chosen_arm_id, chosen_strategy = cls.choose_best_arm(request.arms_state)
        logger.info(
            "User %d: Chosen Arm ID: %d, Strategy: %s",
            request.user_id,
            chosen_arm_id,
            chosen_strategy,
        )

        # === BƯỚC 2: TÍNH TOÁN ĐIỂM ƯU TIÊN QUIZ ===
        quizzes: list[dict[str, Any]] = []
        for course in request.reminder_data:
            logger.info(
                "Processing Course: %s (quizzes=%d, missed=%d/%d)",
                course.course_name,
                len(course.quizzes),
                course.missed_quizzes_count,
                course.total_quizzes_of_course,
            )

            for quiz in course.quizzes:
                quiz_priority, severity_level = cls._compute_quiz_priority(
                    time_close=quiz.quiz_timeclose,
                    missed_count=course.missed_quizzes_count,
                    total_quizzes=course.total_quizzes_of_course,
                    time_now=request.time_now,
                    w_time=chosen_strategy["w_time"],
                    w_missed=chosen_strategy["w_missed"],
                )
                quizzes.append(
                    {
                        "quiz_id": quiz.quiz_id,
                        "quiz_name": quiz.quiz_name,
                        "quiz_time_close": quiz.quiz_timeclose,
                        "quiz_time_limit": quiz.quiz_timelimit,
                        "quiz_priority": quiz_priority,
                        "severity_level": severity_level,
                        "course_name": course.course_name,
                        "course_module_id": quiz.course_module_id,
                        "allow_new_doc_suggest": bool(quiz.allow_new_doc_suggest),
                    }
                )

        if not quizzes:
            logger.info("User %d has no quizzes available", request.user_id)
            return QuizReminderResponse(
                response="Bạn không có bài quiz nào cần nhắc nhở.",
                formatted_quizzes=[],
                suggestion_title="",
                suggestion_list=[],
                doc_needed_quizid=0,
                reminded_quizzes=[],
            )

        # === BƯỚC 3: SẮP XẾP VÀ CHỌN TOP QUIZ ===
        quizzes.sort(key=lambda q: (-q["quiz_priority"], q["quiz_time_close"]))
        reminders = quizzes[: cls.LIMIT]

        # === BƯỚC 4: TẠO LOG CHO MOODLE OBSERVER ===
        reminded_quizzes = [
            RemindedQuizLogItem(quiz_id=q["quiz_id"], arm_id=chosen_arm_id)
            for q in reminders
        ]

        # === BƯỚC 5: TẠO LỜI NHẮC & LỊCH ĐỀ XUẤT ===
        reminder_data = await cls.create_quiz_reminder(reminders, request.time_now)
        reminder_data.reminded_quizzes = reminded_quizzes
        return reminder_data
