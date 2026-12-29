"""
Mô tả lược đồ CSDL Moodle 4.5 rút gọn, chuẩn xác và an toàn cho QueryBot (Text-to-SQL).
- CHỈ bao gồm 18 bảng phục vụ tra cứu khóa học, lịch/hạn nộp, trạng thái, điểm số và giảng viên.
- TUYỆT ĐỐI KHÔNG chứa bảng ngân hàng câu hỏi/đáp án Quiz (question, question_answers, quiz_slots, ...)
  và KHÔNG chứa cột nhạy cảm (quiz.password, user.password, user.secret, user.lastip, ...).
"""

ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "user",
        "course",
        "enrol",
        "user_enrolments",
        "context",
        "role_assignments",
        "role",
        "modules",
        "course_modules",
        "course_modules_completion",
        "quiz",
        "quiz_grades",
        "quiz_attempts",
        "assign",
        "assign_submission",
        "assign_grades",
        "grade_items",
        "grade_grades",
    }
)

table_info = """
=== USERS, COURSES & ENROLMENTS ===
{user}: thông tin tài khoản người dùng (luôn lọc deleted = 0). KHÔNG bao giờ chọn cột nhạy cảm.
- id: PK mã người dùng.
- username: tên đăng nhập.
- idnumber: mã số sinh viên / giảng viên.
- firstname, lastname: họ và tên (tên đầy đủ = CONCAT(firstname, ' ', lastname)).
- email, phone1, department, city, country: thông tin liên hệ.
- firstaccess, lastaccess, lastlogin, timecreated: Unix timestamp (giây).
- deleted, suspended: 0 = đang hoạt động, 1 = đã xóa/khóa.

{course}: thông tin khóa học (id > 1 để bỏ qua trang chủ hệ thống; lọc visible = 1 cho học viên).
- id: PK mã khóa học.
- fullname, shortname, idnumber: tên đầy đủ, tên viết tắt, mã khóa học.
- summary: mô tả ngắn khóa học.
- startdate, enddate: Unix timestamp ngày bắt đầu / kết thúc (0 = không giới hạn).
- visible: 1 = đang hiển thị, 0 = đang ẩn.
- enablecompletion: 1 = bật theo dõi tiến độ hoàn thành.

{enrol}: phương thức ghi danh của khóa học.
- id: PK.
- courseid: FK -> {course}.id.
- status: 0 = đang bật.
- enrol: loại ghi danh (manual, self, ...).
- roleid: vai trò mặc định.

{user_enrolments}: ánh xạ người dùng đã ghi danh khóa học nào (JOIN {enrol} ON ue.enrolid = e.id).
- id: PK.
- status: 0 = ghi danh đang hiệu lực.
- enrolid: FK -> {enrol}.id.
- userid: FK -> {user}.id.
- timestart, timeend, timecreated: Unix timestamp.

{context}: ngữ cảnh phân quyền của Moodle.
- id: PK.
- contextlevel: 50 = ngữ cảnh cấp khóa học (COURSE).
- instanceid: FK -> {course}.id khi contextlevel = 50.

{role_assignments}: gán vai trò cho người dùng trong một ngữ cảnh (dùng để tìm giảng viên / sinh viên trong khóa học).
- id: PK.
- roleid: FK -> {role}.id.
- contextid: FK -> {context}.id.
- userid: FK -> {user}.id.

{role}: định nghĩa các vai trò trên Moodle.
- id: PK.
- name: tên hiển thị vai trò.
- shortname: mã vai trò chuẩn ('student', 'editingteacher', 'teacher', 'manager').

=== COURSE MODULES & COMPLETION ===
{modules}: danh mục loại hoạt động Moodle (LUÔN JOIN bảng này thay vì hardcode ID số).
- id: PK.
- name: tên loại hoạt động ('quiz', 'assign', 'resource', 'forum', ...).

{course_modules}: ánh xạ từng hoạt động (quiz, assign, tài liệu...) vào khóa học (luôn lọc visible = 1 AND deletioninprogress = 0).
- id: PK (course_module_id).
- course: FK -> {course}.id.
- module: FK -> {modules}.id.
- instance: FK -> {quiz}.id (khi modules.name = 'quiz') hoặc {assign}.id (khi modules.name = 'assign').
- visible: 1 = hiển thị, 0 = ẩn.
- deletioninprogress: 0 = đang hoạt động, 1 = đang xóa.
- completion: > 0 nếu hoạt động có bật theo dõi hoàn thành.

{course_modules_completion}: trạng thái hoàn thành hoạt động của học viên.
- id: PK.
- coursemoduleid: FK -> {course_modules}.id.
- userid: FK -> {user}.id.
- completionstate: 0 = chưa hoàn thành, 1 = hoàn thành, 2 = hoàn thành đạt, 3 = hoàn thành chưa đạt.
- timemodified: Unix timestamp cập nhật.

=== QUIZZES (CHỈ METADATA, ĐIỂM & LƯỢT LÀM — KHÔNG CÓ NỘI DUNG CÂU HỎI/ĐÁP ÁN) ===
{quiz}: metadata của bài trắc nghiệm ("quiz", "bài kiểm tra trắc nghiệm").
- id: PK mã quiz.
- course: FK -> {course}.id.
- name: tên bài quiz.
- intro: mô tả ngắn.
- timeopen: Unix timestamp mở bài (0 = mở ngay).
- timeclose: Unix timestamp đóng bài / hạn chót (0 = không giới hạn).
- timelimit: thời lượng làm bài tính bằng giây (0 = không giới hạn).
- attempts: số lần làm tối đa (0 = không giới hạn).
- grademethod: cách tính điểm (1=cao nhất, 2=trung bình, 3=lần đầu, 4=lần cuối).
- sumgrades: tổng điểm thô các câu hỏi trong quiz.
- grade: THANG ĐIỂM TỐI ĐA hiển thị của quiz (VD: 10.0) — KHÔNG phải điểm học viên đạt được!

{quiz_grades}: ĐIỂM CHÍNH THỨC học viên đạt được cho từng bài quiz (đã quy đổi theo {quiz}.grade và grademethod).
- id: PK.
- quiz: FK -> {quiz}.id.
- userid: FK -> {user}.id.
- grade: điểm chính thức của học viên (so với {quiz}.grade).
- timemodified: Unix timestamp chấm điểm.

{quiz_attempts}: chi tiết từng lượt làm quiz (LUÔN lọc preview = 0 để loại bỏ lượt làm thử của giảng viên).
- id: PK.
- quiz: FK -> {quiz}.id.
- userid: FK -> {user}.id.
- attempt: số thứ tự lượt làm (1, 2, ...).
- preview: 0 = bài làm thật của học viên, 1 = xem thử.
- state: trạng thái chuỗi ('finished' = đã nộp, 'inprogress' = đang làm, 'overdue' = quá hạn, 'abandoned' = bỏ dở).
- timestart, timefinish: Unix timestamp bắt đầu / kết thúc lượt làm.
- sumgrades: điểm thô của riêng lượt làm đó (trên thang {quiz}.sumgrades).

=== ASSIGNMENTS ===
{assign}: thông tin bài tập lớn ("assignment", "bài tập").
- id: PK mã bài tập.
- course: FK -> {course}.id.
- name: tên bài tập.
- intro: mô tả bài tập.
- allowsubmissionsfromdate: Unix timestamp bắt đầu cho nộp (0 = mở ngay).
- duedate: Unix timestamp hạn nộp (0 = không có hạn).
- cutoffdate: Unix timestamp khóa nộp muộn (0 = không khóa).
- grade: thang điểm tối đa của bài tập.
- maxattempts: số lần nộp tối đa (-1 = không giới hạn).

{assign_submission}: trạng thái nộp bài tập (LUÔN lọc latest = 1 để lấy lần nộp mới nhất).
- id: PK.
- assignment: FK -> {assign}.id.
- userid: FK -> {user}.id.
- attemptnumber: số lần nộp (bắt đầu từ 0).
- latest: 1 = bản nộp mới nhất.
- status: trạng thái chuỗi ('submitted' = đã nộp, 'draft' = nháp, 'new' = chưa nộp).
- timecreated, timemodified: Unix timestamp.

{assign_grades}: điểm chấm bài tập lớn (LUÔN lọc grade >= 0 vì Moodle lưu -1 khi chưa chấm).
- id: PK.
- assignment: FK -> {assign}.id.
- userid: FK -> {user}.id.
- attemptnumber: lần nộp tương ứng.
- grade: điểm học viên đạt được (so với {assign}.grade; < 0 là chưa chấm).
- timemodified: Unix timestamp chấm điểm.

=== COURSE GRADEBOOK ===
{grade_items}: các hạng mục điểm trong sổ điểm khóa học.
- id: PK.
- courseid: FK -> {course}.id.
- itemtype: 'course' = điểm tổng kết khóa học, 'mod' = điểm hoạt động.
- itemmodule: 'quiz', 'assign' (khi itemtype = 'mod').
- iteminstance: FK -> {quiz}.id hoặc {assign}.id.
- itemname: tên hạng mục điểm.
- grademax, gradepass: điểm tối đa, điểm đạt.

{grade_grades}: điểm tổng hợp của học viên ứng với từng {grade_items}.
- id: PK.
- itemid: FK -> {grade_items}.id.
- userid: FK -> {user}.id.
- finalgrade: điểm cuối cùng (NULL nếu chưa có điểm).
- rawgrademax: điểm tối đa.
- timemodified: Unix timestamp.
"""
