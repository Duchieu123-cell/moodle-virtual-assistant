"""Phân loại loại hình môn học (thuần, không phụ thuộc schemas để tránh vòng import)."""

_PRACTICE_KEYWORDS = {
    "lab",
    "thực hành",
    "thí nghiệm",
    "lập trình",
    "programming",
    "python",
    "c++",
    "java",
    "sql",
    "code",
    "coding",
    "oop",
    "cấu trúc dữ liệu",
    "giải thuật",
    "web",
    "android",
    "docker",
    "linux",
    "mạng máy tính",
}

_THEORY_KEYWORDS = {
    "lý thuyết",
    "triết học",
    "nhập môn",
    "tư tưởng",
    "lịch sử",
    "nguyên lý",
    "pháp luật",
    "kinh tế",
    "quản trị",
}


def infer_course_type(course_name: str, activity_names: list[str] | None = None) -> str:
    """
    Suy luận loại hình môn học dựa trên cả tên môn học lẫn danh sách tên quiz/assignment.
    """
    combined = " ".join([course_name] + (activity_names or [])).lower()
    has_practice = any(kw in combined for kw in _PRACTICE_KEYWORDS)
    has_theory = any(kw in combined for kw in _THEORY_KEYWORDS)

    if has_practice and has_theory:
        return "Kết hợp Lý thuyết & Thực hành (Cân bằng khái niệm nền tảng và kỹ năng lập trình/thực hành)"
    if has_practice:
        return "Thực hành / Thí nghiệm / Lập trình (Thiên về kỹ năng thao tác, công cụ, code, thực tế)"
    return "Lý thuyết (Thiên về khái niệm, tư duy, phương pháp luận)"
