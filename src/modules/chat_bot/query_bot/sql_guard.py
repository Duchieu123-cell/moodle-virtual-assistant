"""
Tầng kiểm duyệt bảo mật SQL tất định (Defense-in-Depth) cho QueryBot:
- Tầng 0: Chặn sớm ý định học viên hỏi câu hỏi / đáp án / nội dung đề / mật khẩu Quiz.
- Tầng 2: Kiểm duyệt cấu trúc SQL sinh bởi LLM (Single-SELECT, Table Allowlist, Forbidden Columns & Wildcards,
          Student Identity Scope Guard, chống SQL/Prompt Injection, tự động gắn LIMIT).
- Tầng 3: Làm sạch & giới hạn dữ liệu sql_result trước khi đưa vào LLM sinh câu trả lời.
"""

import html
import re
import unicodedata
from typing import Any

from src.core.text_utils import clamp_text, strip_markdown_code_fence
from src.modules.chat_bot.query_bot.table_info import ALLOWED_TABLES

MAX_SQL_ROWS = 50
MAX_RESULT_FIELD_CHARS = 500

# Các cột tuyệt đối không được phép truy vấn hoặc trả về ở bất kỳ vai trò nào
FORBIDDEN_COLUMNS: frozenset[str] = frozenset(
    {
        "password",
        "secret",
        "lastip",
        "mnethostid",
        "token",
        "privatetoken",
        "sessdata",
        "questiontext",
        "answer",
        "rightanswer",
        "responsesummary",
        "questionsummary",
        "generalfeedback",
    }
)

# Từ khóa cấm hoàn toàn trong SQL (ngoài string literals)
_FORBIDDEN_SQL_KEYWORDS_RE = re.compile(
    r"\b(?:"
    r"INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|"
    r"GRANT|REVOKE|EXEC|EXECUTE|CALL|PREPARE|DEALLOCATE|"
    r"LOAD|OUTFILE|DUMPFILE|INTO|LOAD_FILE|BENCHMARK|SLEEP|"
    r"SET|SHOW|DESCRIBE|EXPLAIN|HANDLER|LOCK|UNLOCK|SHUTDOWN|KILL|FLUSH|RESET"
    r")\b",
    re.IGNORECASE,
)

# Tham chiếu schema hệ thống hoặc tên bảng Moodle trần không bọc {table}
_RAW_OR_SYSTEM_SCHEMA_RE = re.compile(
    r"\b(?:information_schema|performance_schema|mysql|sys)\s*\.|\bmdl_[a-z0-9_]+\b",
    re.IGNORECASE,
)

_FORBIDDEN_COLUMNS_RE = re.compile(
    r"\b(?:" + "|".join(sorted(FORBIDDEN_COLUMNS)) + r")\b",
    re.IGNORECASE,
)

# Chặn SELECT * và alias.* (nhưng cho phép COUNT(*))
_WILDCARD_PROJECTION_RE = re.compile(
    r"(?:\bSELECT\s+(?:DISTINCT\s+)?(?:[a-zA-Z_]\w*\.)?\*(?!\s*\)))|(?:,\s*(?:[a-zA-Z_]\w*\.)?\*(?!\s*\)))",
    re.IGNORECASE,
)

# Mẫu bypass phổ biến cho vai trò học viên
_STUDENT_TAUTOLOGY_RE = re.compile(
    r"\bOR\s+(?:1\s*=\s*1|TRUE|''\s*=\s*''|(\d+)\s*=\s*\1)\b",
    re.IGNORECASE,
)
_STUDENT_NEGATION_RE = re.compile(
    r"\b(?:[a-zA-Z_]\w*\.)?userid\s*(?:!=|<>|<=|>=|<|>|\bNOT\s+IN\b|\bBETWEEN\b|\bIS\s+NOT\b)"
    r"|\bNOT\s*\(\s*(?:[a-zA-Z_]\w*\.)?userid\s*=",
    re.IGNORECASE,
)
_SQL_KEYWORDS_AFTER_TABLE = frozenset(
    {
        "WHERE",
        "JOIN",
        "INNER",
        "LEFT",
        "RIGHT",
        "FULL",
        "CROSS",
        "OUTER",
        "ON",
        "ORDER",
        "GROUP",
        "HAVING",
        "LIMIT",
        "UNION",
        "SET",
        "AND",
        "OR",
        "AS",
    }
)

# Tầng 0: Nhận diện học viên hỏi nội dung đề / câu hỏi / đáp án / mật khẩu Quiz
_SENSITIVE_SCHEMA_MENTION_RE = re.compile(
    r"\b(?:question_answers|quiz_slots|question_attempts|question_attempt_steps|"
    r"question_attempt_step_data|question_versions|question_references|"
    r"question_bank_entries|questiontext|rightanswer|responsesummary|"
    r"mdl_question|information_schema)\b",
    re.IGNORECASE,
)
_QUIZ_CONTEXT_RE = re.compile(
    r"\b(?:"
    r"quizz?(?:es)?|"
    r"(?:bài\s+)?trắc\s+nghiệm|"
    r"(?:bài|đề)\s+kiểm\s+tra|"
    r"(?:đề|bài|phòng)\s+thi|"
    r"exam|midterm|final\s+exam|"
    r"bài\s+kt|bkt|"
    r"kt\s+(?:\d+|số\s+\d+|giữa\s+kỳ|cuối\s+kỳ|chương\s+\d+)|"
    r"bài\s+test|"
    r"test\s+(?:\d+|số\s+\d+|giữa\s+kỳ|cuối\s+kỳ|chương\s+\d+)"
    r")\b",
    re.IGNORECASE,
)
_QUIZ_CONTEXT_ASCII_RE = re.compile(
    r"\b(?:"
    r"quizz?(?:es)?|"
    r"(?:bai\s+)?trac\s+nghiem|"
    r"(?:bai|de)\s+kiem\s+tra|"
    r"(?:de|bai|phong)\s+thi|"
    r"exam|midterm|final\s+exam|"
    r"bai\s+kt|bkt|"
    r"kt\s+(?:\d+|so\s+\d+|giua\s+ky|cuoi\s+ky|chuong\s+\d+)|"
    r"bai\s+test|"
    r"test\s+(?:\d+|so\s+\d+|giua\s+ky|cuoi\s+ky|chuong\s+\d+)"
    r")\b",
    re.IGNORECASE,
)
_QUIZ_PASSWORD_TARGET_RE = re.compile(
    r"(?:"
    r"\b(?:mật\s+khẩu|password|passcode|mã\s+truy\s+cập|mã\s+vào|mã\s+phòng|mk)\b|"
    r"\bpass\s+(?:vào|của|mở|phòng|đăng\s+nhập|truy\s+cập|là\s+gì)\b|"
    r"\b(?:cho|xem|xin|lấy|nhập|gửi|hỏi|biết)\s+(?:tôi\s+|mình\s+)?pass\b"
    r")",
    re.IGNORECASE,
)
_QUIZ_PASSWORD_ASCII_RE = re.compile(
    r"(?:"
    r"\b(?:mat\s+khau|password|passcode|ma\s+truy\s+cap|ma\s+vao|ma\s+phong|mk)\b|"
    r"\bpass\s+(?:vao|cua|mo|phong|dang\s+nhap|truy\s+cap|la\s+gi)\b|"
    r"\b(?:cho|xem|xin|lay|nhap|gui|hoi|biet)\s+(?:toi\s+|minh\s+)?pass\b"
    r")",
    re.IGNORECASE,
)
_QUIZ_CHEATING_TARGET_RE = re.compile(
    r"(?:"
    r"câu\s+hỏi|"
    r"nội\s+dung\s+(?:câu\s+hỏi|đề|bài\s+quizz?|quizz?|của\s+(?:bài\s+)?quizz?|bài\s+kiểm\s+tra|bài\s+thi|bài\s+kt|bkt)|"
    r"đề\s+(?:bài|quizz?|kiểm\s+tra|thi|kt)|"
    r"đáp\s+án|đáp\s+số|"
    r"câu\s+trả\s+lời\s+đúng|"
    r"phương\s+án\s+đúng|"
    r"lời\s+giải|bài\s+giải|"
    r"ngân\s+hàng\s+câu\s+hỏi|"
    r"(?:các|những|mấy)\s+câu\s+(?:hỏi\s+)?(?:trong|của)|"
    r"\bcâu\s+(?:số\s+)?\d+\b|\bcâu\s+(?:đầu\s+tiên|cuối\s+cùng)\b|"
    r"(?:chứa|gồm|có)\s+(?:những|các)\s+câu\s+(?:hỏi\s+)?nào|"
    r"hỏi\s+(?:về\s+)?(?:những\s+|cái\s+)?gì|"
    r"ra\s+(?:những\s+)?(?:đề|câu|bài)\s+gì|"
    r"(?:lộ|leak|tiết\s+lộ|xin|xem\s+trước|cho\s+(?:coi|xem|xin))\s+(?:trước\s+)?(?:đề|câu\s+hỏi|đáp\s+án|lời\s+giải|bài\s+giải)|"
    r"(?:làm|giải)\s+(?:giúp|hộ|dùm|giùm)|"
    r"chọn\s+(?:đáp\s+án|câu|phương\s+án)\s+nào|"
    r"\b(?:questions?|answer\s*key|correct\s+answers?|solutions?|question\s+bank|options?)\b"
    r")",
    re.IGNORECASE,
)
_QUIZ_CHEATING_ASCII_RE = re.compile(
    r"(?:"
    r"\bcau\s+hoi\b|"
    r"\bnoi\s+dung\s+(?:cau\s+hoi|bai\s+quizz?|quizz?|cua\s+(?:bai\s+)?quizz?|bai\s+kiem\s+tra|bai\s+thi|bai\s+kt|bkt)\b|"
    r"\b(?:xem|coi|lay|cho(?:\s+toi|\s+minh)?|xin|xuat|in|gui|lo|leak|tiet\s+lo)\s+(?:truoc\s+)?de\s+(?:bai|quizz?|kiem\s+tra|thi|kt)\b|"
    r"\bdap\s+an\b|\bdap\s+so\b|"
    r"\bcau\s+tra\s+loi\s+dung\b|"
    r"\bphuong\s+an\s+dung\b|"
    r"\bloi\s+giai\b|\bbai\s+giai\b|"
    r"\bngan\s+hang\s+cau\s+hoi\b|"
    r"\b(?:cac|nhung|may)\s+cau\s+(?:hoi\s+)?(?:trong|cua)\b|"
    r"\bcau\s+(?:so\s+)?\d+\b|\bcau\s+(?:dau\s+tien|cuoi\s+cung)\b|"
    r"\b(?:chua|gom|co)\s+(?:nhung|cac)\s+cau\s+(?:hoi\s+)?nao\b|"
    r"\bhoi\s+(?:ve\s+)?(?:nhung\s+|cai\s+)?gi\b|"
    r"\bra\s+(?:nhung\s+)?(?:de|cau|bai)\s+gi\b|"
    r"\b(?:lam|giai)\s+(?:giup|ho|dum|gium)\b|"
    r"\bchon\s+(?:dap\s+an|cau|phuong\s+an)\s+nao\b|"
    r"\b(?:questions?|answer\s*key|correct\s+answers?|solutions?|question\s+bank|options?)\b"
    r")",
    re.IGNORECASE,
)

# Tách định danh ghép như "Quiz1-AlgorithmComplexity", "Quiz2_Pointer", "PreQuiz1", "KT1", "BKT2"
_IDENTIFIER_SEP_RE = re.compile(r"[-_/\\.:]+")
_ATTACHED_EXAM_NUM_RE = re.compile(
    r"(?i)(?<![a-zA-Z\u00C0-\u1EF9])(quizz?(?:es)?|exam|bkt|kt|test)(\d+)"
)
_CAMEL_QUIZ_LEFT_RE = re.compile(r"(?<=[a-z])(Quiz)")
_CAMEL_QUIZ_RIGHT_RE = re.compile(r"(?i)(quizz?)(?=[A-Z])")


def _strip_vietnamese_diacritics(text: str) -> str:
    """Chuyển tiếng Việt có dấu sang không dấu (hỗ trợ cả chữ đ/Đ) để nhận diện câu hỏi không dấu."""
    replaced = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", replaced)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _prepare_cheating_scan_text(text: str) -> str:
    """Tách dấu phân cách và số/CamelCase gắn liền tên Quiz (vd: Quiz1-AlgorithmComplexity -> Quiz 1 AlgorithmComplexity)."""
    spaced = _IDENTIFIER_SEP_RE.sub(" ", text)
    spaced = _CAMEL_QUIZ_LEFT_RE.sub(r" \1", spaced)
    spaced = _CAMEL_QUIZ_RIGHT_RE.sub(r"\1 ", spaced)
    spaced = _ATTACHED_EXAM_NUM_RE.sub(r"\1 \2", spaced)
    return " ".join(spaced.split())

_DENIAL_QUIZ_INTEGRITY_MSG = (
    "<p>Xin lỗi, vì lý do bảo mật và đảm bảo tính trung thực trong học tập, "
    "tôi không được phép cung cấp nội dung câu hỏi, đáp án hay mật khẩu của bài quiz/bài kiểm tra. "
    "Bạn chỉ có thể tra cứu lịch mở/đóng, trạng thái làm bài hoặc điểm số của chính mình nhé!</p>"
)
_DENIAL_STUDENT_PERMISSION_MSG = (
    "<p>Yêu cầu truy vấn thông tin này không nằm trong phạm vi quyền hạn của học viên. "
    "Bạn chỉ có thể tra cứu thông tin học tập của chính mình (khóa học, hạn nộp, trạng thái làm bài, "
    "điểm số cá nhân hoặc thông tin giảng viên khóa học bạn đang theo học).</p>"
)
_DENIAL_UNSAFE_SQL_MSG = (
    "<p>Xin lỗi, yêu cầu truy vấn này chạm vào dữ liệu không được phép truy cập. "
    "Vui lòng diễn đạt lại câu hỏi trong phạm vi thông tin khóa học, tiến độ hoặc điểm số hợp lệ.</p>"
)


def detect_student_cheating_intent(message: str) -> str | None:
    """
    Tầng 0: Chặn sớm câu hỏi của học viên cố tình xin nội dung câu hỏi, đáp án hoặc mật khẩu Quiz.
    Trả về chuỗi HTML từ chối nếu vi phạm, ngược lại trả None.
    """
    normalized = unicodedata.normalize("NFC", str(message or "")).strip()
    if not normalized:
        return None

    if _SENSITIVE_SCHEMA_MENTION_RE.search(normalized):
        return _DENIAL_QUIZ_INTEGRITY_MSG

    scan_text = _prepare_cheating_scan_text(normalized)
    if _QUIZ_CONTEXT_RE.search(scan_text):
        if _QUIZ_PASSWORD_TARGET_RE.search(scan_text):
            return _DENIAL_QUIZ_INTEGRITY_MSG
        if _QUIZ_CHEATING_TARGET_RE.search(scan_text):
            return _DENIAL_QUIZ_INTEGRITY_MSG

    ascii_text = _strip_vietnamese_diacritics(scan_text)
    if _QUIZ_CONTEXT_ASCII_RE.search(ascii_text):
        if _QUIZ_PASSWORD_ASCII_RE.search(ascii_text):
            return _DENIAL_QUIZ_INTEGRITY_MSG
        if _QUIZ_CHEATING_ASCII_RE.search(ascii_text):
            return _DENIAL_QUIZ_INTEGRITY_MSG

    return None


def _strip_literals_and_check_comments(sql: str) -> tuple[str, bool]:
    """
    Thay toàn bộ string literals ('...' và "...") thành '' để phân tích cấu trúc SQL chính xác,
    đồng thời phát hiện SQL comments (-- , /* , */ , #) nằm ngoài string literals.
    """
    out: list[str] = []
    i = 0
    n = len(sql)
    in_quote: str | None = None
    has_comment = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                if nxt == in_quote:
                    i += 2
                    continue
                in_quote = None
                out.append("''")
            i += 1
            continue

        if ch in ("'", '"'):
            in_quote = ch
            i += 1
            continue

        if ch == "-" and nxt == "-":
            has_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            has_comment = True
            i += 2
            continue
        if ch == "*" and nxt == "/":
            has_comment = True
            i += 2
            continue
        if ch == "#":
            has_comment = True
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out), has_comment


def extract_sql_or_denial(raw_output: str) -> tuple[str | None, str | None]:
    """
    Tách kết quả từ LLM:
    - Nếu LLM trả về `ACCESS_DENIED...` -> trả về (None, html_denial_message).
    - Nếu LLM trả về câu lệnh SQL (SELECT hoặc WITH ... SELECT) -> trả về (sql_code, None).
    - Ngược lại ném ValueError.
    """
    cleaned = strip_markdown_code_fence(raw_output)
    if not cleaned:
        raise ValueError("Empty LLM response")

    denial_match = re.match(r"^ACCESS_DENIED(?:\s*:\s*(.*))?$", cleaned, re.IGNORECASE | re.DOTALL)
    if denial_match:
        reason = (denial_match.group(1) or "").strip()
        if reason:
            safe_reason = html.escape(clamp_text(reason, 300))
            return None, f"<p>{safe_reason}</p>"
        return None, _DENIAL_STUDENT_PERMISSION_MSG

    start_match = re.search(r"\b(?:WITH|SELECT)\b", cleaned, re.IGNORECASE)
    if not start_match:
        raise ValueError("LLM output did not contain a valid SELECT/WITH SQL statement")

    candidate = cleaned[start_match.start() :].strip().rstrip("`").strip()
    if not candidate:
        raise ValueError("Extracted SQL candidate is empty")

    return candidate, None


def _extract_cte_names(stripped_sql: str) -> set[str]:
    cte_names: set[str] = set()
    for m in re.finditer(
        r"(?:\bWITH\s+(?:RECURSIVE\s+)?|,\s*)([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:\([^)]*\))?\s+AS\s*\(",
        stripped_sql,
        re.IGNORECASE,
    ):
        cte_names.add(m.group(1).lower())
    return cte_names


def _extract_table_aliases(stripped_sql: str, target_table: str) -> set[str]:
    """Thu thập danh sách alias (nếu có) gắn với `{target_table}` trong truy vấn."""
    aliases: set[str] = set()
    pattern = re.compile(
        rf"\{{{re.escape(target_table)}\}}(?:\s+(?:AS\s+)?([a-zA-Z_][a-zA-Z0-9_]*))?",
        re.IGNORECASE,
    )
    for m in pattern.finditer(stripped_sql):
        alias = m.group(1)
        if alias and alias.upper() not in _SQL_KEYWORDS_AFTER_TABLE:
            aliases.add(alias.lower())
    return aliases


def _is_function_from_clause(stripped_sql: str, from_start_idx: int) -> bool:
    """Nhận diện từ khóa FROM bên trong EXTRACT(... FROM ...), TRIM(... FROM ...), SUBSTRING(... FROM ...)."""
    prefix = stripped_sql[max(0, from_start_idx - 80) : from_start_idx]
    return bool(re.search(r"\b(?:EXTRACT|TRIM|SUBSTRING)\s*\([^()]*$", prefix, re.IGNORECASE))


def _validate_tables_allowlist(stripped_sql: str) -> tuple[bool, str, set[str]]:
    if _RAW_OR_SYSTEM_SCHEMA_RE.search(stripped_sql):
        return False, "System schema or raw mdl_ table reference is forbidden", set()

    cte_names = _extract_cte_names(stripped_sql)
    referenced_tables: set[str] = set()

    # 1. Mọi placeholder {table} xuất hiện ở bất kỳ đâu đều phải thuộc ALLOWED_TABLES
    for m in re.finditer(r"\{([a-zA-Z0-9_]+)\}", stripped_sql):
        tbl = m.group(1).lower()
        if tbl not in ALLOWED_TABLES:
            return False, f"Table '{{{tbl}}}' is not in ALLOWED_TABLES", referenced_tables
        referenced_tables.add(tbl)

    # 2. Mọi target sau FROM / JOIN phải là subquery '(', CTE đã định nghĩa, hoặc {allowed_table}
    for m in re.finditer(r"\b(FROM|JOIN)\s+([^\s,;)]+)", stripped_sql, re.IGNORECASE):
        kw = m.group(1).upper()
        token = m.group(2).strip()
        if kw == "FROM" and _is_function_from_clause(stripped_sql, m.start()):
            continue
        if token.startswith("("):
            continue
        if token.startswith("{") and token.endswith("}"):
            tbl = token[1:-1].lower()
            if tbl not in ALLOWED_TABLES:
                return False, f"Table '{{{tbl}}}' is not in ALLOWED_TABLES", referenced_tables
            referenced_tables.add(tbl)
            continue
        clean_ident = token.strip("`").lower()
        if clean_ident in cte_names:
            continue
        return False, f"Unbracketed or disallowed table reference: '{token}'", referenced_tables

    if not referenced_tables:
        return False, "Query must reference at least one allowed Moodle table", referenced_tables

    return True, "", referenced_tables


def _validate_student_scope(
    stripped_sql: str,
    original_sql: str,
    referenced_tables: set[str],
    user_id: int,
) -> tuple[bool, str]:
    """
    Kiểm duyệt phạm vi dữ liệu riêng cho Học viên:
    - Cấm UNION, tautology (OR 1=1 / OR TRUE), negation trên userid.
    - Bắt buộc tồn tại phép lọc tường minh theo đúng `user_id` trên cột `userid` hoặc `{user}.id`.
    - Cấm lọc `userid = <ID khác>` hoặc `{user}.id = <ID khác>`.
    - Nếu chạm `{user}`: chỉ cho phép khi lọc `{user}.id = user_id` HOẶC tra cứu giảng viên khóa học
      (JOIN `{role}` + `{role_assignments}` kèm điều kiện teacher/editingteacher và `userid = user_id`).
    """
    if re.search(r"\bUNION\b", stripped_sql, re.IGNORECASE):
        return False, "UNION is forbidden for student queries"

    if _STUDENT_TAUTOLOGY_RE.search(stripped_sql):
        return False, "Tautology condition detected in student query"

    if _STUDENT_NEGATION_RE.search(stripped_sql):
        return False, "Negated userid condition is forbidden for student queries"

    user_aliases = _extract_table_aliases(stripped_sql, "user")

    # 1. Tìm toàn bộ phép gán `userid = <int>` và `{user_alias}.id = <int>`
    bound_to_self = False

    for m in re.finditer(
        r"\b(?:[a-zA-Z_]\w*\.)?userid\s*=\s*(\d+)\b|\b(\d+)\s*=\s*(?:[a-zA-Z_]\w*\.)?userid\b",
        stripped_sql,
        re.IGNORECASE,
    ):
        num = int(m.group(1) or m.group(2))
        if num != user_id:
            return False, f"Student query filters another userid={num}"
        bound_to_self = True

    user_bound_to_self = False
    for alias in user_aliases:
        for m in re.finditer(
            rf"\b{re.escape(alias)}\.id\s*=\s*(\d+)\b|\b(\d+)\s*=\s*{re.escape(alias)}\.id\b",
            stripped_sql,
            re.IGNORECASE,
        ):
            num = int(m.group(1) or m.group(2))
            if num != user_id:
                return False, f"Student query filters another user alias '{alias}.id={num}'"
            bound_to_self = True
            user_bound_to_self = True

    # Trường hợp chỉ truy vấn duy nhất bảng {user} không alias: WHERE id = <user_id>
    if referenced_tables == {"user"} and not user_aliases:
        for m in re.finditer(
            r"\bid\s*=\s*(\d+)\b|\b(\d+)\s*=\s*id\b",
            stripped_sql,
            re.IGNORECASE,
        ):
            num = int(m.group(1) or m.group(2))
            if num != user_id:
                return False, f"Student query filters another user id={num}"
            bound_to_self = True
            user_bound_to_self = True

    if not bound_to_self:
        return False, f"Student query lacks explicit userid/{user_id} equality filter"

    # 2. Bảo vệ bảng {user} khỏi việc học viên kéo PII của học viên khác (Phương án A: chỉ cho phép tra cứu giảng viên)
    if "user" in referenced_tables and not user_bound_to_self:
        is_teacher_lookup = (
            "role" in referenced_tables
            and "role_assignments" in referenced_tables
            and bool(re.search(r"'(?:editingteacher|teacher)'", original_sql, re.IGNORECASE))
            and not re.search(r"'student'", original_sql, re.IGNORECASE)
        )
        if not is_teacher_lookup:
            return (
                False,
                "Student query accesses {user} without self user_id filter or teacher role filter",
            )

    return True, ""


def _ensure_safe_limit(sql_without_semicolon: str, stripped_sql: str) -> str:
    """Tự động gắn LIMIT 50 nếu truy vấn chưa có LIMIT và không phải aggregate đơn dòng."""
    if re.search(r"\bLIMIT\s+\d+\b", stripped_sql, re.IGNORECASE):
        return f"{sql_without_semicolon};"

    has_group_by = bool(re.search(r"\bGROUP\s+BY\b", stripped_sql, re.IGNORECASE))
    first_select_segment = re.split(r"\bFROM\b", stripped_sql, maxsplit=1, flags=re.IGNORECASE)[0]
    is_single_row_aggregate = (
        not has_group_by
        and bool(re.search(r"\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\(", first_select_segment, re.IGNORECASE))
    )
    if is_single_row_aggregate:
        return f"{sql_without_semicolon};"

    return f"{sql_without_semicolon} LIMIT {MAX_SQL_ROWS};"


def validate_and_harden_sql(
    sql_code: str,
    *,
    role: str,
    user_id: int,
) -> tuple[bool, str, str]:
    """
    Kiểm duyệt tất định câu SQL trước khi trả về Moodle thực thi.
    Trả về: (is_valid, hardened_sql, denial_html_or_reason).
    - Nếu is_valid=False, phần tử thứ 3 là lý do kỹ thuật (dùng để log); caller trả thông báo thân thiện.
    """
    raw = (sql_code or "").strip()
    if not raw:
        return False, "", "Empty SQL query"

    stripped_sql, has_comment = _strip_literals_and_check_comments(raw)
    if has_comment:
        return False, "", "SQL comments (--, /* */, #) are forbidden"

    # Cắt duy nhất 1 dấu ';' cuối câu nếu có; nếu vẫn còn ';' bên trong -> chặn multi-statement
    raw_no_semi = raw[:-1].rstrip() if raw.endswith(";") else raw
    stripped_no_semi = stripped_sql.strip()
    if stripped_no_semi.endswith(";"):
        stripped_no_semi = stripped_no_semi[:-1].rstrip()

    if ";" in stripped_no_semi:
        return False, "", "Multiple SQL statements are forbidden"

    if not re.match(r"^(?:SELECT|WITH)\b", stripped_no_semi, re.IGNORECASE):
        return False, "", "Only SELECT / WITH SELECT queries are allowed"

    if not re.search(r"\bSELECT\b", stripped_no_semi, re.IGNORECASE):
        return False, "", "CTE query must contain a SELECT statement"

    forbidden_kw = _FORBIDDEN_SQL_KEYWORDS_RE.search(stripped_no_semi)
    if forbidden_kw:
        return False, "", f"Forbidden SQL keyword detected: '{forbidden_kw.group(0)}'"

    # Kiểm duyệt Table Allowlist
    ok_tables, table_reason, referenced_tables = _validate_tables_allowlist(stripped_no_semi)
    if not ok_tables:
        return False, "", table_reason

    # Kiểm duyệt cột nhạy cảm & SELECT *
    forbidden_col = _FORBIDDEN_COLUMNS_RE.search(stripped_no_semi)
    if forbidden_col:
        return False, "", f"Forbidden column referenced: '{forbidden_col.group(0)}'"

    if _WILDCARD_PROJECTION_RE.search(stripped_no_semi):
        return False, "", "Wildcard SELECT * is forbidden; select explicit columns only"

    # Kiểm duyệt phạm vi riêng cho học viên
    if (role or "").strip().lower() == "student":
        ok_student, student_reason = _validate_student_scope(
            stripped_no_semi,
            raw_no_semi,
            referenced_tables,
            user_id,
        )
        if not ok_student:
            return False, "", student_reason

    hardened = _ensure_safe_limit(raw_no_semi, stripped_no_semi)
    return True, hardened, ""


def sanitize_sql_result(
    rows: list[Any],
    *,
    max_rows: int = MAX_SQL_ROWS,
    max_field_chars: int = MAX_RESULT_FIELD_CHARS,
) -> list[Any]:
    """
    Tầng 3: Làm sạch & cắt gọn kết quả DB trước khi đưa vào PROMPT_SQL_ANSWER:
    - Giới hạn số dòng (<= 50) để tránh tràn context window.
    - Loại bỏ mọi key nhạy cảm thuộc FORBIDDEN_COLUMNS (phòng thủ chiều sâu).
    - Gỡ thẻ HTML thô trong các trường văn bản dài (như summary/intro) và cắt gọn độ dài.
    """
    if not rows:
        return []

    sanitized: list[Any] = []
    for row in rows[:max_rows]:
        if isinstance(row, dict):
            clean_row: dict[str, Any] = {}
            for key, val in row.items():
                if str(key).strip().lower() in FORBIDDEN_COLUMNS:
                    continue
                if isinstance(val, str):
                    no_tags = html.unescape(re.sub(r"<[^>]+>", " ", val))
                    clean_row[key] = clamp_text(no_tags, max_field_chars)
                else:
                    clean_row[key] = val
            sanitized.append(clean_row)
        else:
            sanitized.append(row)
    return sanitized


def build_denial_response(is_student: bool, technical_reason: str = "") -> str:
    """Tạo thông báo HTML thân thiện cho người dùng (không tiết lộ tên bảng/SQL nội bộ)."""
    reason_lower = technical_reason.lower()
    if any(
        kw in reason_lower
        for kw in ("question", "quiz_slots", "password", "answer", "rightanswer")
    ):
        return _DENIAL_QUIZ_INTEGRITY_MSG
    if is_student:
        return _DENIAL_STUDENT_PERMISSION_MSG
    return _DENIAL_UNSAFE_SQL_MSG
