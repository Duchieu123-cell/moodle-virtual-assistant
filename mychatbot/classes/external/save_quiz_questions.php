<?php
namespace local_mychatbot\external;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;

class save_quiz_questions extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([
            'courseid'      => new external_value(PARAM_INT, 'ID khóa học'),
            'request_id'    => new external_value(PARAM_INT, 'ID của yêu cầu tạo quiz nhằm mục đích tracking để cập nhật cột saved của yêu cầu đó trong database'),
            'questionsjson' => new external_value(PARAM_RAW, 'Chuỗi JSON chứa danh sách câu hỏi')
        ]);
    }
    /**
     * Hàm xử lý chính: Parse JSON và Insert vào Database Moodle
     */
    public static function execute($courseid, $request_id, $questionsjson) {
        global $DB, $CFG;
        // Bắt buộc require thư viện question của Moodle
        require_once($CFG->libdir . '/questionlib.php');

        // 1. Xác thực tham số và quyền hạn
        $params = self::validate_parameters(self::execute_parameters(), [
            'courseid'      => $courseid,
            'request_id'    => $request_id,
            'questionsjson' => $questionsjson,
        ]);
        $courseid = $params['courseid'];
        $request_id = $params['request_id'];
        $questionsjson = $params['questionsjson'];

        if ($courseid <= 1) {
            return [
                'status'  => 'error',
                'message' => 'ID khóa học không hợp lệ. Vui lòng thực hiện lưu câu hỏi trong một khóa học cụ thể.'
            ];
        }

        $context = \context_course::instance($courseid);
        self::validate_context($context);

        if (!has_capability('moodle/question:add', $context)) {
            throw new \moodle_exception('nopermissions', 'error', '', 'Bạn không có quyền thêm câu hỏi vào khóa học này.');
        }

        // 2. Giải mã JSON
        $questions = json_decode($questionsjson, true);
        if (!$questions || !is_array($questions)) {
            return array('status' => 'error', 'message' => 'Dữ liệu câu hỏi từ AI không hợp lệ.');
        }

        // 3. Lấy hoặc tự động khởi tạo danh mục câu hỏi (Category) mặc định của khóa học
        $category = self::get_or_create_default_category($context, $courseid);
        if (!$category) {
            debugging(
                "local_mychatbot: Failed to get or create default question category (courseid={$courseid}, contextid={$context->id})",
                DEBUG_DEVELOPER
            );
            return [
                'status'  => 'error',
                'message' => "Không tìm thấy danh mục câu hỏi mặc định của khóa học (courseid={$courseid}, contextid={$context->id})."
            ];
        }

        // 4. Lặp qua từng câu hỏi và tạo object theo chuẩn Moodle
        $qtype = \question_bank::get_qtype('multichoice');
        $saved_count = 0;

        foreach ($questions as $qdata) {
            $question = new \stdClass();
            $question->category = $category->id;
            $question->qtype = 'multichoice';
            $question->contextid = $category->contextid;

            // Tên câu hỏi (Moodle giới hạn 255 ký tự, chuẩn hóa khoảng trắng/xuống dòng rồi cắt 50 ký tự đầu)
            $raw_qtext = isset($qdata['question_text']) ? (string)$qdata['question_text'] : '';
            $clean_title = preg_replace('/\s+/u', ' ', trim(strip_tags($raw_qtext)));
            if ($clean_title === null || $clean_title === '') {
                $question->name = 'Câu hỏi được tạo: ' . time();
            } else {
                $question->name = 'Câu hỏi được tạo: ' . \core_text::substr($clean_title, 0, 50) . '...';
            }

            // Nội dung chính và giải thích (escape HTML và giữ định dạng code/xuống dòng cho FORMAT_HTML)
            $question->questiontext = array('text' => self::format_html_for_question_bank($raw_qtext), 'format' => FORMAT_HTML);
            $question->generalfeedback = array('text' => self::format_html_for_question_bank($qdata['explanation'] ?? ''), 'format' => FORMAT_HTML);

            // Các cài đặt mặc định cho câu hỏi trắc nghiệm
            $question->defaultmark = 1;
            $question->penalty = 0.3333333;
            $question->length = 1;
            $question->hidden = 0;
            $question->single = 1; // 1 = Chỉ chọn 1 đáp án đúng
            $question->shuffleanswers = 1; // Đảo đáp án
            $question->answernumbering = 'abc'; // Đánh số a, b, c

            // Các chuỗi phản hồi mặc định
            $question->correctfeedback = array('text' => 'Câu trả lời chính xác.', 'format' => FORMAT_HTML);
            $question->partiallycorrectfeedback = array('text' => 'Câu trả lời đúng một phần.', 'format' => FORMAT_HTML);
            $question->incorrectfeedback = array('text' => 'Câu trả lời sai.', 'format' => FORMAT_HTML);

            // Gắn các đáp án (options)
            $question->answer = array();
            $question->fraction = array(); // Tỷ lệ điểm (1.0 = 100%, 0.0 = 0%)
            $question->feedback = array();

            if (!empty($qdata['options']) && is_array($qdata['options'])) {
                foreach ($qdata['options'] as $idx => $optText) {
                    $question->answer[] = array('text' => self::format_html_for_question_bank($optText), 'format' => FORMAT_HTML);
                    // Nếu index hiện tại khớp với correct_answer_index do AI sinh ra thì cho 1.0 điểm
                    $question->fraction[] = ($idx == ($qdata['correct_answer_index'] ?? -1)) ? 1.0 : 0.0;
                    $question->feedback[] = array('text' => '', 'format' => FORMAT_HTML);
                }
            }

            // Gọi hàm save_question lõi của Moodle để insert vào DB
            $saved_question = $qtype->save_question($question, $question);
            if (!empty($saved_question->id)) {
                $saved_count++;

                // Đánh dấu câu hỏi đã được lưu nếu tồn tại bản ghi tracking
                if (!empty($qdata['question_id'])) {
                    $question_record = $DB->get_record(
                        'local_mychatbot_quiz_gen_questions',
                        ['id' => (int)$qdata['question_id']]
                    );
                    if ($question_record) {
                        $question_record->saved = 1;
                        $DB->update_record('local_mychatbot_quiz_gen_questions', $question_record);
                    }
                }
            }
        }

        // Cập nhật trạng thái của yêu cầu tạo quiz trong database
        if ($saved_count > 0 && !empty($request_id)) {
            $quiz_gen_req = $DB->get_record(
                'local_mychatbot_quiz_gen_request',
                ['id' => $request_id]
            );
            if ($quiz_gen_req) {
                $course_name = $DB->get_field('course', 'fullname', ['id' => $courseid]);
                $quiz_gen_req->saved = 1; // Đánh dấu đã lưu xong
                $quiz_gen_req->timesaved = time(); // Ghi lại thời gian lưu
                $quiz_gen_req->saved_in_course = ($course_name !== false) ? $course_name : ''; // Ghi lại tên của khóa học đã lưu

                $DB->update_record('local_mychatbot_quiz_gen_request', $quiz_gen_req);
            }
        }

        return [
            'status'  => 'success',
            'message' => "Tuyệt vời! Đã lưu thành công {$saved_count} câu hỏi vào ngân hàng câu hỏi."
        ];
    }

    /**
     * Lấy danh mục câu hỏi mặc định của khóa học, tự động khởi tạo nếu khóa học chưa từng mở Ngân hàng câu hỏi.
     * Hỗ trợ tương thích nhiều phiên bản Moodle (4.5.x và 5.0+ / MDL-71378).
     *
     * @param \context_course $context Context của khóa học
     * @param int $courseid ID của khóa học
     * @return \stdClass|false Bản ghi danh mục câu hỏi mặc định hoặc false nếu không thể tạo
     */
    private static function get_or_create_default_category(\context_course $context, int $courseid) {
        global $DB;

        // Tầng 1: Đọc danh mục mặc định hiện có của course context.
        $category = question_get_default_category($context->id);
        if ($category) {
            return $category;
        }

        // Kiểm tra xem bản Moodle hiện tại có hỗ trợ tham số thứ 2 ($create) trên question_get_default_category không.
        $supports_create_param = false;
        try {
            $rf = new \ReflectionFunction('question_get_default_category');
            $supports_create_param = ($rf->getNumberOfParameters() >= 2);
        } catch (\Throwable $e) {
            $supports_create_param = false;
        }

        // Tầng 2: Gọi question_get_default_category($context->id, true) nếu được hỗ trợ.
        if ($supports_create_param) {
            $category = question_get_default_category($context->id, true);
            if ($category) {
                return $category;
            }
        }

        // Tầng 3: Helper chuẩn của Moodle 4.x (tạo cặp 'top' và 'Default for <course>').
        if (function_exists('question_make_default_categories')) {
            $created = question_make_default_categories([$context]);
            if ($created && !empty($created->id) && (int)$created->parent !== 0) {
                return $created;
            }
            $category = question_get_default_category($context->id);
            if ($category) {
                return $category;
            }
        }

        // Tầng 4: Fallback cho Moodle 5.0+ (MDL-71378) nơi câu hỏi thuộc mod_qbank thay vì course context.
        if (
            class_exists('\core_question\local\bank\question_bank_helper') &&
            method_exists('\core_question\local\bank\question_bank_helper', 'get_default_open_instance_system_type')
        ) {
            try {
                $course = get_course($courseid);
                $qbank = \core_question\local\bank\question_bank_helper::get_default_open_instance_system_type($course, true);
                if ($qbank) {
                    $qbankcontext = null;
                    if (!empty($qbank->context)) {
                        $qbankcontext = $qbank->context;
                    } else if (!empty($qbank->id)) {
                        $qbankcontext = \context_module::instance($qbank->id);
                    }
                    if ($qbankcontext) {
                        $category = $supports_create_param
                            ? question_get_default_category($qbankcontext->id, true)
                            : question_get_default_category($qbankcontext->id);
                        if ($category) {
                            return $category;
                        }
                    }
                }
            } catch (\Throwable $e) {
                debugging('local_mychatbot: mod_qbank default category fallback failed: ' . $e->getMessage(), DEBUG_DEVELOPER);
            }
        }

        // Tầng 5: Edge case trên Moodle 4.x khi khóa học chỉ còn dòng 'top' (parent = 0) mà không có danh mục con.
        if (!class_exists('\core_question\local\bank\question_bank_helper') && function_exists('question_get_top_category')) {
            $top = question_get_top_category($context->id, true);
            if ($top && !empty($top->id)) {
                $cat = new \stdClass();
                $cat->parent = $top->id;
                $cat->contextid = $context->id;
                $cat->name = \core_text::substr(
                    get_string('defaultfor', 'question', $context->get_context_name(false)),
                    0,
                    255
                );
                $cat->info = get_string('defaultinfofor', 'question', $context->get_context_name(false));
                $cat->infoformat = FORMAT_HTML;
                $cat->stamp = make_unique_id_code();
                $cat->sortorder = 999;
                $cat->idnumber = null;
                $cat->id = $DB->insert_record('question_categories', $cat);
                return $cat;
            }
        }

        return false;
    }

    /**
     * Escape HTML an toàn và giữ nguyên xuống dòng / block code khi lưu vào Moodle Question Bank (FORMAT_HTML).
     */
    private static function format_html_for_question_bank($text) {
        if ($text === null || $text === '') {
            return '';
        }
        $normalized = str_replace(["\r\n", "\r"], "\n", (string)$text);
        $parts = [];
        $offset = 0;
        if (preg_match_all('/```[a-zA-Z0-9_+#.-]*\n?([\s\S]*?)```/', $normalized, $matches, PREG_OFFSET_CAPTURE)) {
            foreach ($matches[0] as $i => $fullmatch) {
                $pos = $fullmatch[1];
                if ($pos > $offset) {
                    $prose = htmlspecialchars(substr($normalized, $offset, $pos - $offset), ENT_QUOTES, 'UTF-8');
                    $parts[] = nl2br($prose, false);
                }
                $code = htmlspecialchars(trim($matches[1][$i][0], "\n"), ENT_QUOTES, 'UTF-8');
                $parts[] = '<pre style="background:#f8fafc;border:1px solid #e2e8f0;padding:8px 10px;border-radius:6px;overflow-x:auto;"><code>'
                    . $code . '</code></pre>';
                $offset = $pos + strlen($fullmatch[0]);
            }
        }
        if ($offset < strlen($normalized)) {
            $tail = htmlspecialchars(substr($normalized, $offset), ENT_QUOTES, 'UTF-8');
            $parts[] = nl2br($tail, false);
        }
        return implode('', $parts);
    }

    public static function execute_returns() {
        return new external_single_structure([
            'status'  => new external_value(PARAM_RAW, 'Trạng thái của yêu cầu'),
            'message' => new external_value(PARAM_RAW, 'Thông điệp phản hồi chi tiết')
        ]);
    }
}