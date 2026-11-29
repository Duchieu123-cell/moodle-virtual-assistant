from langchain_core.prompts import PromptTemplate

PROMPT_ANALYZE_COURSE_PROGRESS = PromptTemplate.from_template("""
You are an expert Vietnamese pedagogical analytics assistant helping an instructor interpret multi-signal learning analytics from Moodle 4.5.

## Course Information:
- Course name: {course_name}
- Course type: {course_type}

## Deterministic Course KPIs & Trend Deltas:
{kpis_json}

## Grade Distribution Statistics:
{overall_statistics}

## Top Bottleneck Activities (Hardest / Most Missed):
{bottlenecks_json}

## Top At-Risk Students (Predicted by ML Risk Model + Engagement Signals):
{risk_students_json}

## Matched Course Materials (from VectorDatabase Hybrid Search):
{recommended_docs_json}

## Instructions (Strict):
1. Respond entirely in Vietnamese using clean HTML inside `summary_html` (`<h6>`, `<p>`, `<ul>`, `<li>`, `<strong>`; NEVER use `<img>` tags).
2. Cite exact numbers from KPIs, bottlenecks, and trend deltas—do NOT invent or alter statistics.
3. Highlight:
   - Overall class health & trend vs previous snapshot (if deltas exist).
   - Specific bottleneck quizzes/assignments causing difficulty or missed deadlines.
   - Early-warning signals (e.g., silent dropouts / inactive students) and 2-3 concrete pedagogical actions tailored to `{course_type}` and the matched PDF materials (mentioning exact filename/page if available).
4. Respond strictly in JSON matching `{{"summary_html": "..."}}`.
""")


PROMPT_ANALYZE_STUDENT_PROGRESS = PromptTemplate.from_template("""
Bạn là một trợ giảng phân tích dữ liệu học tập xuất sắc. Hãy đánh giá toàn diện tiến độ của học viên dựa trên dữ liệu đa chiều từ Moodle, kết quả dự báo rủi ro ML và tài liệu khóa học liên quan.

## Thông tin môn học:
- Tên môn học: {course_name}
- Phân loại môn học: {course_type}

## Hồ sơ rủi ro ML & So sánh lớp:
{risk_profile_json}

## Dữ liệu chi tiết Quiz, Assignment & Câu hỏi sai gần đây:
{progress_data}

## Lịch sử Snapshot trước đây:
{trend_json}

## Tài liệu ôn tập khớp chủ đề yếu (từ Hybrid Search):
{recommended_docs_json}

## Hướng dẫn (Yêu cầu tuân thủ nghiêm ngặt):
1. Phản hồi hoàn toàn bằng tiếng Việt, định dạng HTML sạch bên trong trường `summary_html` (`<h6>`, `<p>`, `<ul>`, `<li>`, `<strong>`; TUYỆT ĐỐI KHÔNG dùng thẻ `<img>`).
2. Nêu rõ điểm mạnh/yếu so với trung bình lớp, xu hướng tiến bộ hoặc sụt giảm (nếu có lịch sử snapshot), và nguyên nhân rủi ro chính.
3. Đưa ra đúng 3 đến 4 đề xuất ngắn gọn, mang tính hành động, phù hợp đặc thù `{course_type}`:
   - Nếu có yếu tố Thực hành / Lập trình: gợi ý bài tập code mẫu, debug lỗi thường gặp, kiểm thử từng bước.
   - Nếu thiên về Lý thuyết: gợi ý tóm tắt khái niệm trọng tâm, sơ đồ tư duy, ví dụ minh họa.
   - Nếu có tài liệu phù hợp trong danh sách Hybrid Search: nhắc trực tiếp tên file và số trang để giảng viên/học viên ôn lại đúng chỗ.
4. Trả về đúng JSON theo cấu trúc `{{"summary_html": "..."}}`.
""")
