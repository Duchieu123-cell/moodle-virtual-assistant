<?php
namespace local_mychatbot;

defined('MOODLE_INTERNAL') || die();

/**
 * Quản lý cài đặt cho phép gợi ý tài liệu ôn tập loại "new" (trước khi học viên làm bài) cho từng Quiz.
 * Mặc định TẮT (DEFAULT_ALLOW_NEW = 0) để tránh lộ kiến thức đề kiểm tra; loại "lowscore" luôn được giữ nguyên.
 */
class quiz_doc_settings {
    /** @var int Mặc định TẮT cho quiz mới tạo hoặc chưa được giảng viên cấu hình. */
    public const DEFAULT_ALLOW_NEW = 0;

    /** @var string Tên bảng lưu cấu hình theo từng Quiz. */
    public const TABLE = 'local_mychatbot_quiz_doc_settings';

    /** @var bool|null Cache kiểm tra bảng tồn tại trong vòng đời 1 request. */
    private static $tableexists = null;

    /**
     * Kiểm tra bảng cài đặt đã tồn tại trong CSDL chưa (tránh lỗi trước khi admin chạy Notifications upgrade).
     *
     * @return bool
     */
    public static function table_ready(): bool {
        global $DB;

        if (self::$tableexists === null) {
            $dbman = $DB->get_manager();
            self::$tableexists = $dbman->table_exists(new \xmldb_table(self::TABLE));
        }
        return (bool)self::$tableexists;
    }

    /**
     * Kiểm tra 1 quiz cụ thể có được giảng viên bật gợi ý tài liệu loại "new" hay không.
     *
     * @param int $quizid
     * @return bool
     */
    public static function is_new_suggestion_allowed(int $quizid): bool {
        global $DB;

        if ($quizid <= 0) {
            return false;
        }
        if (!self::table_ready()) {
            return self::DEFAULT_ALLOW_NEW === 1;
        }

        $record = $DB->get_record(self::TABLE, ['quizid' => $quizid], 'allow_new_doc_suggest', IGNORE_MISSING);
        if (!$record) {
            return self::DEFAULT_ALLOW_NEW === 1;
        }
        return (int)$record->allow_new_doc_suggest === 1;
    }

    /**
     * Lấy bản đồ [quizid => bool] cho danh sách quizid bằng 1 câu truy vấn duy nhất (tránh N+1).
     *
     * @param array $quizids
     * @return array<int, bool>
     */
    public static function get_allowed_map_for_quizzes(array $quizids): array {
        global $DB;

        $cleanids = [];
        foreach ($quizids as $id) {
            $intid = (int)$id;
            if ($intid > 0) {
                $cleanids[$intid] = $intid;
            }
        }
        $cleanids = array_values($cleanids);
        if (empty($cleanids)) {
            return [];
        }

        $default = (self::DEFAULT_ALLOW_NEW === 1);
        $result = [];
        foreach ($cleanids as $qid) {
            $result[$qid] = $default;
        }

        if (!self::table_ready()) {
            return $result;
        }

        list($insql, $params) = $DB->get_in_or_equal($cleanids, SQL_PARAMS_NAMED, 'qid');
        $rows = $DB->get_records_select(
            self::TABLE,
            "quizid {$insql}",
            $params,
            '',
            'quizid, allow_new_doc_suggest'
        );
        foreach ($rows as $row) {
            $result[(int)$row->quizid] = ((int)$row->allow_new_doc_suggest === 1);
        }

        return $result;
    }

    /**
     * Xóa ngay toàn bộ gợi ý tài liệu loại "new" (cả placeholder lẫn nội dung & file reference con)
     * của một quiz khi giảng viên tắt cài đặt. Tuyệt đối KHÔNG đụng tới bản ghi loại "lowscore".
     *
     * @param int $quizid
     * @return void
     */
    public static function cleanup_new_suggestions_for_quiz(int $quizid): void {
        global $DB;

        if ($quizid <= 0) {
            return;
        }

        $contentids = $DB->get_fieldset_select(
            'local_mychatbot_quiz_doc_suggestion_content',
            'id',
            'quizid = :quizid AND type = :type',
            ['quizid' => $quizid, 'type' => 'new']
        );

        if (!empty($contentids)) {
            list($insql, $params) = $DB->get_in_or_equal($contentids, SQL_PARAMS_NAMED, 'cid');
            $DB->delete_records_select('local_mychatbot_quiz_doc_suggestion_references', "contentid {$insql}", $params);
            $DB->delete_records_select('local_mychatbot_quiz_doc_suggestion_content', "id {$insql}", $params);
        }
    }

    /**
     * Lưu (upsert) cấu hình bật/tắt gợi ý tài liệu loại "new" cho 1 quiz.
     *
     * @param int $quizid
     * @param int $courseid
     * @param bool $allowed
     * @param int $userid
     * @return void
     */
    public static function set_quiz_setting(int $quizid, int $courseid, bool $allowed, int $userid): void {
        global $DB;

        $now = time();
        $value = $allowed ? 1 : 0;

        $existing = $DB->get_record(self::TABLE, ['quizid' => $quizid], 'id', IGNORE_MISSING);
        if ($existing) {
            $update = new \stdClass();
            $update->id = (int)$existing->id;
            $update->courseid = $courseid;
            $update->allow_new_doc_suggest = $value;
            $update->usermodified = $userid;
            $update->timemodified = $now;
            $DB->update_record(self::TABLE, $update);
        } else {
            $record = new \stdClass();
            $record->quizid = $quizid;
            $record->courseid = $courseid;
            $record->allow_new_doc_suggest = $value;
            $record->usermodified = $userid;
            $record->timemodified = $now;
            $DB->insert_record(self::TABLE, $record);
        }

        if (!$allowed) {
            self::cleanup_new_suggestions_for_quiz($quizid);
        }
    }

    /**
     * Bật hoặc tắt gợi ý tài liệu loại "new" cho toàn bộ quiz đang hoạt động trong 1 khóa học.
     *
     * @param int $courseid
     * @param bool $allowed
     * @param int $userid
     * @return int Số quiz đã được cập nhật
     */
    public static function set_course_settings(int $courseid, bool $allowed, int $userid): int {
        global $DB;

        $sql = "SELECT q.id AS quizid
                FROM {quiz} AS q
                JOIN {course_modules} AS cm ON q.id = cm.instance AND cm.course = q.course
                JOIN {modules} AS m ON cm.module = m.id
                WHERE q.course = :courseid
                AND m.name = 'quiz'
                AND cm.deletioninprogress = 0";

        $quizzes = $DB->get_records_sql($sql, ['courseid' => $courseid]);
        $count = 0;
        foreach ($quizzes as $q) {
            self::set_quiz_setting((int)$q->quizid, $courseid, $allowed, $userid);
            $count++;
        }

        return $count;
    }
}
