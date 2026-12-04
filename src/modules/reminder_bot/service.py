from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.output_parsers import StrOutputParser
from langchain_groq import ChatGroq
import numpy as np

from src.core.config import settings
from src.modules.reminder_bot import assign_format, quiz_format
from src.modules.reminder_bot.prompt import (
    PROMPT_REMINDER_ASSIGNMENT,
    PROMPT_REMINDER_QUIZ,
)
from src.modules.reminder_bot.schemas import (
    ArmState,
    AssignReminderRequestItem,
    AssignReminderResponse,
    FormattedReminderItem,
    QuizReminderRequestItem,
    QuizReminderResponse,
    QuizTimeSuggestionItem,
    RemindedQuizLogItem,
)

logger = logging.getLogger(__name__)

try:
    VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    VN_TZ = timezone(timedelta(hours=7))

_CODE_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?([\s\S]*?)\n?```\s*$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def format_time_vn(timestamp: int) -> str:
    """Định dạng Unix timestamp sang giờ Việt Nam (UTC+7), an toàn khi chạy trong Docker UTC."""
    dt = datetime.fromtimestamp(int(timestamp), tz=VN_TZ)
    return dt.strftime("%H:%M %d/%m/%Y")


def convert_time_vn(time_str: str) -> str:
    """Helper tương thích ngược chuyển 'YYYY-MM-DD HH:MM:SS' sang 'HH:MM DD/MM/YYYY'."""
    dt = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
    return dt.strftime("%H:%M %d/%m/%Y")


def _clean_plain_reminder(raw_text: str | None) -> str:
    """Làm sạch kết quả LLM thành văn bản thuần từng dòng tương thích với chatbot.js."""
    text = (raw_text or "").strip()
    if not text:
        return ""
    fence_match = _CODE_FENCE_RE.match(text)
    if fence_match:
        text = fence_match.group(1).strip()
    text = _HTML_TAG_RE.sub("", text)
    text = text.replace("**", "").replace("__", "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


class AssignReminderService:
    MODEL_NAME = "openai/gpt-oss-20b"
    limit = 4
    _llm: Any = None

    @classmethod
    def _get_llm(cls) -> ChatGroq:
        """Tái sử dụng instance ChatGroq thay vì khởi tạo mới trên mỗi request."""
        if cls._llm is None:
            cls._llm = ChatGroq(
                model_name=cls.MODEL_NAME,
                temperature=0,
                groq_api_key=settings.GROQ_API_KEY,
                max_retries=1,
            )
        return cls._llm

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

        prompt_blocks: list[str] = []
        total_focus = len(focus_assignments)
        for idx, a in enumerate(focus_assignments):
            priority = total_focus - idx
            duedate = format_time_vn(a["assignment_duedate"])
            prompt_blocks.append(
                f"assignment_name: {a['assignment_name']}\n"
                f"assignment_priority: {priority}\n"
                f"assignment_deadline_at: {duedate}\n"
            )

        prompt_input = "\n".join(prompt_blocks)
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
            cleaned = _clean_plain_reminder(raw_reminder)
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
        for a in assignments[: cls.limit]:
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


class QuizReminderService:
    MODEL_NAME = "openai/gpt-oss-20b"
    limit = 4
    SMOOTH = 1.0
    red_urgent_threshold = 8     # 8 giờ
    orange_urgent_threshold = 16  # 16 giờ

    MIN_SAFETY_BUFFER_SEC = 3600      # Đệm an toàn ít nhất 1 giờ trước hạn đóng
    DEFAULT_QUIZ_DURATION_SEC = 1800  # Ước lượng 30 phút khi Moodle quiz_timelimit == 0
    BREAK_TIME_SEC = 900              # Nghỉ giải lao 15 phút giữa các quiz
    WAKE_HOUR = 8                     # 08:00 giờ Việt Nam
    SLEEP_HOUR = 22                   # 22:00 giờ Việt Nam

    # Định nghĩa 5 "Arms" (chiến lược Multi-Armed Bandit)
    STRATEGIES = {
        1: {"w_time": 0.8, "w_missed": 0.2},  # Ưu tiên Thời gian
        2: {"w_time": 0.7, "w_missed": 0.3},  # Hơi ưu tiên Thời gian
        3: {"w_time": 0.5, "w_missed": 0.5},  # Cân bằng
        4: {"w_time": 0.3, "w_missed": 0.7},  # Hơi ưu tiên Thói quen (bỏ lỡ quiz)
        5: {"w_time": 0.2, "w_missed": 0.8},  # Ưu tiên Thói quen
    }

    _llm: Any = None

    @classmethod
    def _get_llm(cls) -> ChatGroq:
        """Tái sử dụng instance ChatGroq nhẹ (gpt-oss-20b) an toàn dưới timeout 25s của Moodle."""
        if cls._llm is None:
            cls._llm = ChatGroq(
                model_name=cls.MODEL_NAME,
                temperature=0,
                groq_api_key=settings.GROQ_API_KEY,
                max_retries=1,
            )
        return cls._llm

    @classmethod
    def find_next_slot(
        cls,
        start_search_ts: int,
        time_close_ts: int,
        time_limit_sec: int,
    ) -> datetime | None:
        """
        Tìm khung giờ làm bài thân thiện (08:00–22:00 giờ Việt Nam, bao gồm cả thời điểm kết thúc)
        đầu tiên sau `start_search_ts` và đảm bảo hoàn thành trước hạn đóng ít nhất 1 giờ đệm.
        """
        effective_duration = (
            int(time_limit_sec) if (time_limit_sec and time_limit_sec > 0) else cls.DEFAULT_QUIZ_DURATION_SEC
        )
        lsst_ts = time_close_ts - effective_duration - cls.MIN_SAFETY_BUFFER_SEC

        current_dt = datetime.fromtimestamp(int(start_search_ts), tz=VN_TZ)
        current_hour = current_dt.hour

        if current_hour < cls.WAKE_HOUR:
            suggested_dt = current_dt.replace(hour=cls.WAKE_HOUR, minute=0, second=0, microsecond=0)
        elif current_hour >= cls.SLEEP_HOUR:
            suggested_dt = (current_dt + timedelta(days=1)).replace(
                hour=cls.WAKE_HOUR, minute=0, second=0, microsecond=0
            )
        else:
            if current_dt.minute == 0 and current_dt.second == 0:
                suggested_dt = current_dt.replace(microsecond=0)
            else:
                suggested_dt = (current_dt + timedelta(hours=1)).replace(
                    minute=0, second=0, microsecond=0
                )

        # Kiểm tra cả giờ bắt đầu và giờ kết thúc bài làm không vượt quá SLEEP_HOUR (22:00 giờ VN)
        sleep_boundary_dt = suggested_dt.replace(
            hour=cls.SLEEP_HOUR, minute=0, second=0, microsecond=0
        )
        if (
            suggested_dt.hour >= cls.SLEEP_HOUR
            or suggested_dt + timedelta(seconds=effective_duration) > sleep_boundary_dt
        ):
            suggested_dt = (suggested_dt + timedelta(days=1)).replace(
                hour=cls.WAKE_HOUR, minute=0, second=0, microsecond=0
            )

        if suggested_dt.timestamp() > lsst_ts:
            return None

        return suggested_dt

    @classmethod
    def suggest_schedule_for_white_quizzes(
        cls,
        white_quizzes_sorted: list[dict[str, Any]],
        time_now: int,
        has_urgent_quizzes: bool = False,
    ) -> dict[int, int | None]:
        """
        Xếp lịch tuần tự không trùng lặp cho các quiz mức bình thường (white alert).
        Khi không có quiz khẩn cấp (red/orange), bắt đầu tìm khe sau 1 giờ;
        khi có quiz khẩn cấp, dời mốc bắt đầu sang sau 6 giờ để ưu tiên hoàn thành bài gấp trước.
        """
        suggestions_map: dict[int, int | None] = {}
        start_offset_sec = 6 * 3600 if has_urgent_quizzes else 3600
        next_available_slot_ts = int(time_now) + start_offset_sec

        for quiz in white_quizzes_sorted:
            time_limit_sec = int(quiz.get("quiz_time_limit") or 0)
            effective_duration = (
                time_limit_sec if time_limit_sec > 0 else cls.DEFAULT_QUIZ_DURATION_SEC
            )
            suggested_dt = cls.find_next_slot(
                next_available_slot_ts,
                int(quiz["quiz_time_close"]),
                time_limit_sec,
            )

            if suggested_dt is not None:
                suggested_ts = int(suggested_dt.timestamp())
                suggestions_map[quiz["quiz_id"]] = suggested_ts
                next_available_slot_ts = suggested_ts + effective_duration + cls.BREAK_TIME_SEC
            else:
                suggestions_map[quiz["quiz_id"]] = None

        return suggestions_map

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

        has_red = len(red_quizzes) > 0
        has_orange = len(orange_quizzes) > 0
        has_white = len(white_quizzes) > 0

        # Xếp lịch đề xuất cho các quiz bình thường (white)
        suggestion_title = ""
        suggestion_list: list[QuizTimeSuggestionItem] = []
        if has_white:
            suggestions_map = cls.suggest_schedule_for_white_quizzes(
                white_quizzes,
                time_now,
                has_urgent_quizzes=(has_red or has_orange),
            )
            for q in white_quizzes:
                suggested_ts = suggestions_map.get(q["quiz_id"])
                if suggested_ts is not None:
                    suggestion_list.append(
                        QuizTimeSuggestionItem(
                            quiz_id=q["quiz_id"],
                            quiz_name=q["quiz_name"],
                            course_name=q["course_name"],
                            course_module_id=q["course_module_id"],
                            suggested_time=int(suggested_ts),
                        )
                    )

            if len(suggestion_list) == 1:
                if has_red or has_orange:
                    suggestion_title = (
                        "Ưu tiên hoàn thành các quiz khẩn cấp. Đối với quiz chưa khẩn cấp, "
                        "bạn có thể tham khảo thời gian đề xuất:"
                    )
                else:
                    suggestion_title = "Thời gian đề xuất cho bạn thực hiện quiz:"
            elif len(suggestion_list) > 1:
                if has_red or has_orange:
                    suggestion_title = "Với các quiz chưa khẩn cấp, mình đề xuất các khung giờ:"
                else:
                    suggestion_title = "Một số thời gian đề xuất cho bạn thực hiện:"

        logger.debug("Selected quiz schedule suggestions: %s", suggestion_list)

        # Chọn nhóm ưu tiên cao nhất để đưa vào prompt LLM (không trộn lẫn mức thấp đứng trước mức cao)
        if has_red:
            severity_bucket = "red"
            focus_quizzes = red_quizzes
            if len(red_quizzes) > 1:
                reminder_format = quiz_format.reminder_format_5_1
                recommend_format = quiz_format.recommend_format_5_1
            else:
                reminder_format = quiz_format.reminder_format_5_2
                recommend_format = quiz_format.recommend_format_5_2
        elif has_orange and has_white:
            severity_bucket = "orange"
            focus_quizzes = orange_quizzes
            if len(orange_quizzes) == 1:
                reminder_format = quiz_format.reminder_format_6_1
                recommend_format = quiz_format.recommend_format_6_1
            else:
                reminder_format = quiz_format.reminder_format_6_2
                recommend_format = quiz_format.recommend_format_6_2
        elif has_orange:
            severity_bucket = "orange"
            focus_quizzes = orange_quizzes
            reminder_format = (
                quiz_format.reminder_format_7_1
                if len(orange_quizzes) > 1
                else quiz_format.reminder_format_7_2
            )
            recommend_format = quiz_format.recommend_format_7 if len(orange_quizzes) > 1 else ""
        else:
            severity_bucket = "white"
            focus_quizzes = white_quizzes
            reminder_format = (
                quiz_format.reminder_format_8_1
                if len(white_quizzes) > 1
                else quiz_format.reminder_format_8_2
            )
            recommend_format = quiz_format.recommend_format_8 if len(white_quizzes) > 1 else ""

        prompt_blocks: list[str] = []
        total_focus = len(focus_quizzes)
        for idx, q in enumerate(focus_quizzes):
            priority = total_focus - idx
            prompt_blocks.append(
                f"quiz_name: {q['quiz_name']}\n"
                f"quiz_priority: {priority}\n"
            )

        prompt_input = "\n".join(prompt_blocks)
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
            reminder_text = _clean_plain_reminder(raw_reminder)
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

    # -----------------------------------------------------------------
    # CHỌN CHIẾN LƯỢC TỐT NHẤT (THOMPSON SAMPLING)
    # -----------------------------------------------------------------
    @classmethod
    def choose_best_arm(cls, arms_state: list[ArmState] | list[dict[str, Any]]) -> tuple[int, dict[str, float]]:
        """
        Chọn Arm tốt nhất cho user dựa trên Thompson Sampling Beta(alpha, beta).
        An toàn trước dữ liệu alpha/beta <= 0, armid ngoài phạm vi 1..5 hoặc danh sách rỗng.
        """
        best_arm_id = -1
        max_sample_value = -1.0

        for arm in arms_state or []:
            if isinstance(arm, ArmState):
                arm_id = arm.armid
                alpha = arm.alpha
                beta = arm.beta
            elif isinstance(arm, dict):
                arm_id = arm.get("armid")
                alpha = arm.get("alpha")
                beta = arm.get("beta")
            else:
                continue

            if arm_id not in cls.STRATEGIES:
                logger.warning("Ignoring unknown bandit armid=%r", arm_id)
                continue

            try:
                alpha_f = float(alpha)
                beta_f = float(beta)
            except (TypeError, ValueError):
                logger.warning("Ignoring bandit armid=%r with non-numeric alpha/beta", arm_id)
                continue

            if alpha_f <= 0 or beta_f <= 0 or not np.isfinite(alpha_f) or not np.isfinite(beta_f):
                logger.warning(
                    "Ignoring bandit armid=%r with invalid alpha=%r beta=%r",
                    arm_id,
                    alpha,
                    beta,
                )
                continue

            sample = float(np.random.beta(alpha_f, beta_f))
            if sample > max_sample_value:
                max_sample_value = sample
                best_arm_id = int(arm_id)

        # Mặc định dùng Arm 3 (Cân bằng) nếu không có arm hợp lệ nào
        if best_arm_id not in cls.STRATEGIES:
            best_arm_id = 3

        return best_arm_id, cls.STRATEGIES[best_arm_id]

    @classmethod
    def compute_quiz_priority(
        cls,
        time_close: int,
        missed_count: int,
        total_quizzes: int,
        time_now: int,
        w_time: float,
        w_missed: float,
    ) -> tuple[float, int]:
        time_left_sec = max(time_close - time_now, 0)
        time_left_hours = time_left_sec / 3600.0
        max_time_window_hours = 72.0

        t = min(time_left_hours, max_time_window_hours)
        time_urgency = 1.0 - (t / max_time_window_hours)

        safe_total = max(0, int(total_quizzes))
        safe_missed = max(0, int(missed_count))
        if safe_total > 0:
            safe_missed = min(safe_missed, safe_total)

        s = cls.SMOOTH
        missed_score = (safe_missed + s) / (safe_total + 2 * s)
        missed_score = max(0.0, min(1.0, missed_score))

        bonus = 0.0
        severity_level = -1  # white alert (normal)
        if time_left_hours <= cls.red_urgent_threshold:
            bonus = 0.15
            severity_level = 1  # red alert (high)
        elif time_left_hours <= cls.orange_urgent_threshold:
            bonus = 0.10
            severity_level = 0  # orange alert (medium)

        score = w_time * time_urgency + w_missed * missed_score + bonus
        return score, severity_level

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
                quiz_priority, severity_level = cls.compute_quiz_priority(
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
        reminders = quizzes[: cls.limit]

        # === BƯỚC 4: TẠO LOG CHO MOODLE OBSERVER ===
        reminded_quizzes = [
            RemindedQuizLogItem(quiz_id=q["quiz_id"], arm_id=chosen_arm_id)
            for q in reminders
        ]

        # === BƯỚC 5: TẠO LỜI NHẮC & LỊCH ĐỀ XUẤT ===
        reminder_data = await cls.create_quiz_reminder(reminders, request.time_now)
        reminder_data.reminded_quizzes = reminded_quizzes
        return reminder_data
