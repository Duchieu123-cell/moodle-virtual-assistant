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
                       "Người học phải giải thích được khái niệm bằng lời của mình hoặc nhận diện được ví dụ "
                       "(nếu dùng ví dụ, phải nêu đầy đủ ví dụ ngay trong nội dung câu hỏi). "
                       "Các từ khóa câu hỏi thường gặp: Tại sao, Như thế nào, Hãy giải thích, Hãy so sánh, Hãy phân biệt."
    },
    "hard": {
        "level": "Apply (Vận dụng)",
        "instruction": "Tập trung vào việc sử dụng kiến thức, quy tắc, phương pháp vào các tình huống mới, cụ thể hoặc thực tế. "
                       "Người học phải giải quyết một vấn đề, tính toán hoặc dự đoán kết quả dựa trên kiến thức đã học "
                       "(mọi tình huống, dữ liệu đầu vào hoặc đoạn mã cần thiết phải được đưa đầy đủ trực tiếp vào nội dung câu hỏi). "
                       "Các từ khóa câu hỏi thường gặp: Vận dụng, Giải quyết, Tính toán, Dự đoán, Nếu [tình huống] xảy ra thì kết quả là gì?"
    }
}

# Prompt này được thiết kế để chỉ tập trung vào 1 mức độ nhận thức (Cognitive Level) tại một thời điểm
_SHARED_HEADER = """
You are an expert educational instructional designer and precise assistant for generating high-quality multiple-choice quiz questions for a Moodle Question Bank.

## Task
Generate {num_questions} standalone quiz questions strictly matching the cognitive level defined below. Do NOT return an empty list of questions.

## Target Cognitive Level: {cognitive_level}
Instruction for this level: {level_instruction}

## Common Constraints:
1. Generate EXACTLY {num_questions} questions.
2. Each question MUST have exactly 4 distinct options (indices 0, 1, 2, 3), and only 1 correct answer (`correct_answer_index` from 0 to 3).
3. Provide a clear, logical, self-contained `explanation` for why the correct answer is right and why the others are wrong (never cite page numbers, slides, figures, or external files in `explanation`).
4. Set `"cognitive_level"` cleanly to `"{cognitive_level}"` for every generated question.
5. Write `question_text`, `options`, and `explanation` in the same language as the user's request/document (prioritize Vietnamese when the request or content is in Vietnamese).
6. You MUST respond strictly in valid JSON format matching the schema.

## Self-Contained Question Rules (CRITICAL — Moodle Question Bank):
- Students will answer these questions later inside a Moodle quiz WITHOUT access to any uploaded file, slides, textbook, images, diagrams, or external context.
- Every `question_text` MUST be 100% self-contained: a student must be able to answer it solely by reading `question_text` and `options`.
- If a question asks about an example, calculation, scenario, input/output trace, or code snippet, you MUST embed the COMPLETE example, exact input values, or full code snippet directly inside `question_text`.
- Format multi-line code snippets inside `question_text` (or `explanation`) using Markdown fenced code blocks (e.g., ```cpp ... ```), and use plain text with newline breaks. Do NOT emit raw HTML tags (`<img>`, `<table>`, `<br>`, `<b>`, etc.) or Markdown image links (`![...](...)`).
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

_DOCUMENT_SELF_CONTAINED_RULES = """
## Document-Grounded & Anti-Reference Rules:
1. Rely strictly on the provided document content below to generate accurate questions. If programming concepts appear in the document, preserve the exact programming language (prioritize C/C++ if available, otherwise use the language used in the document).
2. Focus questions on the Request Topic if provided; if the Request Topic is empty or broad, cover the most important concepts in the document.
3. STRICT Anti-Reference & Standalone Transformation Rules for Source Material:
   - NEVER reference the uploaded source material, its structure, or unseen visuals in `question_text`, `options`, or `explanation`.
   - STRICTLY FORBIDDEN phrases (and any equivalent wording in Vietnamese or English):
     * Visual/figure references: "trong hình", "hình trên/dưới/sau/bên cạnh", "Hình 1.2", "dựa vào hình minh họa", "theo sơ đồ/biểu đồ/lưu đồ trong tài liệu", "nhìn vào hình vẽ", "in the figure/diagram/chart/image above/below/shown".
     * Unembedded example/code references: "trong ví dụ 1", "ví dụ trong file/tài liệu/bài giảng", "đoạn code ví dụ trên", "chương trình ví dụ trong slide", "in Example 1", "the example/code in the document".
     * Unembedded table references: "theo bảng trên", "Bảng 1", "dựa vào bảng dữ liệu trong tài liệu", "according to the table above".
     * Document meta-references: "theo tài liệu", "trong tài liệu đã cung cấp", "trong file", "trong slide", "ở trang X", "trong bài giảng/giáo trình", "according to the document/file/slide/page".
   - How to handle Examples & Code from the source material:
     * If you base a question on an example, exercise, or code snippet from the source material, YOU MUST INCLUDE the entire example, exact data, or full code snippet directly inside `question_text` (using ```<lang> ... ``` for multi-line code).
   - How to handle `[Nội dung phân tích từ Hình ảnh/Sơ đồ]` sections:
     * These are internal text notes extracted from visuals — students will NEVER see the original image or diagram.
     * NEVER ask questions that require viewing an image/diagram or mention any figure/chart/diagram.
     * Only use a visual section if you can turn its underlying concept, process order, or complete extracted code into a 100% standalone text question (with any needed code/data fully embedded in `question_text`). Otherwise, SKIP that visual section and pick textual concepts from the source material.
   - How to handle `[Bảng dữ liệu ...]` sections:
     * Students will NOT see the original table. Either test the general concept/rule without referring to a table, or state the small required data values directly in plain text inside `question_text`.
   - Examples of BAD vs. GOOD questions:
     * BAD: "Dựa vào Hình 2.3 trong tài liệu, kết quả đầu ra ở bước tiếp theo là gì?"
     * GOOD: "Trong quy trình bắt tay 3 bước của TCP, sau khi máy chủ nhận được gói tin SYN từ máy khách, máy chủ sẽ gửi lại gói tin nào?"
     * BAD: "Trong ví dụ ở slide trang 8, chương trình in ra kết quả nào?"
     * GOOD: "Cho đoạn mã C++ sau:\\n```cpp\\nint s = 0;\\nfor (int i = 1; i <= 3; i++) s += i;\\ncout << s;\\n```\\nKết quả in ra màn hình là gì?"
     * BAD: "Theo tài liệu đã cung cấp, độ phức tạp trong Bảng 1 của thuật toán QuickSort là gì?"
     * GOOD: "Độ phức tạp thời gian trung bình của thuật toán sắp xếp nhanh (QuickSort) là bao nhiêu?"
4. Final Self-Check before returning JSON: Verify EVERY generated question as if you are a student taking a closed-book Moodle quiz seeing ONLY `question_text` and `options`. If any question mentions a figure, slide, page, file, table, or unquoted example, REWRITE it to embed all necessary information or replace it with a fully self-contained question.
"""

PROMPT_WITH_CONTENT = PromptTemplate.from_template(
    _SHARED_HEADER
    + _DOCUMENT_SELF_CONTAINED_RULES
    + """
## Document content to base questions on:
{document_content}

## Request Topic:
"{request}"
"""
    + _JSON_FORMAT_EXAMPLE
)

PROMPT_WITHOUT_CONTENT = PromptTemplate.from_template(
    _SHARED_HEADER
    + """
## Topic-Based Generation Rules:
- Use your domain expertise on the User Request Topic below to craft accurate, pedagogical, standalone questions (no external document is attached).

## User Request Topic:
"{request}"
"""
    + _JSON_FORMAT_EXAMPLE
)