from langchain_core.prompts import PromptTemplate

# ==========================================
# CƠ SỞ LÝ THUYẾT: THANG ĐO NHẬN THỨC BLOOM
# ==========================================
BLOOM_TAXONOMY = {
    "easy": {
        "level": "Remember (Nhớ)",
        "instruction": "Tập trung vào việc ghi nhớ và nhận biết thông tin, sự kiện, thuật ngữ, khái niệm cơ bản. "
                       "Người học chỉ cần nhớ lại kiến thức. "
                       "Các từ khóa câu hỏi thường gặp: Ai, Cái gì, Ở đâu, Khi nào, Hãy định nghĩa, Hãy liệt kê."
    },
    "medium": {
        "level": "Understand (Hiểu)",
        "instruction": "Tập trung vào việc hiểu ý nghĩa, diễn dịch, tóm tắt hoặc suy diễn từ thông tin. "
                       "Người học phải giải thích được khái niệm bằng lời của mình hoặc nhận diện được ví dụ. "
                       "Các từ khóa câu hỏi thường gặp: Tại sao, Như thế nào, Hãy giải thích, Hãy so sánh, Hãy phân biệt."
    },
    "hard": {
        "level": "Apply (Vận dụng)",
        "instruction": "Tập trung vào việc sử dụng kiến thức, quy tắc, phương pháp vào các tình huống mới, cụ thể hoặc thực tế. "
                       "Người học phải giải quyết một vấn đề, tính toán hoặc dự đoán kết quả dựa trên kiến thức đã học. "
                       "Các từ khóa câu hỏi thường gặp: Vận dụng, Giải quyết, Tính toán, Dự đoán, Nếu [tình huống] xảy ra thì kết quả là gì?"
    }
}

# Prompt này được thiết kế để chỉ tập trung vào 1 mức độ nhận thức (Cognitive Level) tại một thời điểm
_SHARED_HEADER = """
You are an expert educational instructional designer and precise assistant for generating high-quality multiple-choice quiz questions.

## Task
Generate {num_questions} quiz questions strictly matching the cognitive level defined below. Do NOT return an empty list of questions.

## Target Cognitive Level: {cognitive_level}
Instruction for this level: {level_instruction}

## Common Constraints:
1. Generate EXACTLY {num_questions} questions.
2. Each question MUST have exactly 4 distinct options (indices 0, 1, 2, 3), and only 1 correct answer (`correct_answer_index` from 0 to 3).
3. Provide a clear, logical explanation for why the correct answer is right and why the others are wrong.
4. Set `"cognitive_level"` cleanly to `"{cognitive_level}"` for every generated question.
5. Write `question_text`, `options`, and `explanation` in the same language as the user's request/document (prioritize Vietnamese when the request or content is in Vietnamese).
6. You MUST respond strictly in valid JSON format matching the schema.
"""

_JSON_FORMAT_EXAMPLE = """
## Required JSON response format:
{{
    "questions": [
        {{
            "question_text": "...",
            "options": ["...", "...", "...", "..."],
            "correct_answer_index": 0,
            "explanation": "...",
            "cognitive_level": "{cognitive_level}"
        }}
    ]
}}
"""

PROMPT_WITH_CONTENT = PromptTemplate.from_template(
    _SHARED_HEADER
    + """7. Rely strictly on the provided document content below to generate accurate questions. If programming concepts appear in the document, preserve the exact programming language (prioritize C/C++ if available, otherwise use the language used in the document).
8. Focus questions on the Request Topic if provided; if the Request Topic is empty or broad, cover the most important concepts in the document.

## Document content to base questions on:
{document_content}

## Request Topic:
"{request}"
"""
    + _JSON_FORMAT_EXAMPLE
)

PROMPT_WITHOUT_CONTENT = PromptTemplate.from_template(
    _SHARED_HEADER
    + """7. Use your domain expertise on the User Request Topic below to craft accurate, pedagogical questions (no external document is attached).

## User Request Topic:
"{request}"
"""
    + _JSON_FORMAT_EXAMPLE
)