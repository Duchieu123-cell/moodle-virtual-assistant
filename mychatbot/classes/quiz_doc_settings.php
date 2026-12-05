<?php
namespace local_mychatbot;

defined('MOODLE_INTERNAL') || die();

/**
 * Quản lý cài đặt gợi ý tài liệu ôn tập cho từng Quiz:
 * - Bật/tắt gợi ý loại "new" (trước khi học viên làm bài), mặc định TẮT (DEFAULT_ALLOW_NEW = 0).
 * - Ngưỡng phần trăm điểm thấp (lowscore_threshold) để kích hoạt gợi ý loại "lowscore", mặc định 65.0%.
 */
class quiz_doc_settings {
    /** @var int Mặc định TẮT cho quiz mới tạo hoặc chưa được giảng viên cấu hình. */
    public const DEFAULT_ALLOW_NEW = 0;

    /** @var float Ngưỡng phần trăm điểm thấp mặc định (<= 65.0%) kích hoạt gợi ý loại "lowscore". */
    public const DEFAULT_LOWSCORE_THRESHOLD = 65.0;

    /** @var float Giá trị ngưỡng điểm thấp tối thiểu hợp lệ (%). */
    public const MIN_LOWSCORE_THRESHOLD = 0.0;

    /** @var float Giá trị ngưỡng điểm thấp tối đa hợp lệ (% — giới hạn 99% để học viên đạt 100% không bị gắn lowscore). */
    public const MAX_LOWSCORE_THRESHOLD = 99.0;

    /** @var string Tên bảng lưu cấu hình theo từng Quiz. */
    public const TABLE = 'local_mychatbot_quiz_doc_settings';

    /** @var bool|null Cache kiểm tra bảng tồn tại trong vòng đời 1 request. */
    private static $tableexists = null;

    /** @var bool|null Cache kiểm tra cột lowscore_threshold đã tồn tại trong vòng đời 1 request. */
    private static $thresholdcolready = null;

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
     * Kiểm tra cột lowscore_threshold đã tồn tại trên bảng cài đặt chưa (tránh lỗi SQL trước khi chạy upgrade 2026120501).
     *
     * @return bool
     */
    public static function threshold_column_ready(): bool {
        global $DB;

        if (!self::table_ready()) {
            return false;
        }
        if (self::$thresholdcolready === null) {
            $dbman = $DB->get_manager();
            $table = new \xmldb_table(self::TABLE);
            $field = new \xmldb_field('lowscore_threshold');
            self::$thresholdcolready = $dbman->field_exists($table, $field);
        }
        return (bool)self::$thresholdcolready;
    }

    /**
     * Chuẩn hóa và kiểm tra tính hợp lệ của ngưỡng điểm thấp (%).
     *
     * @param float $threshold
     * @return float
     * @throws \moodle_exception
     */
    public static function normalize_threshold(float $threshold): float {
        if (!is_finite($threshold) || $threshold < self::MIN_LOWSCORE_THRESHOLD || $threshold > self::MAX_LOWSCORE_THRESHOLD) {
            throw new \moodle_exception(
                'Ngưỡng phần trăm điểm thấp phải nằm trong khoảng ' .
                self::format_threshold(self::MIN_LOWSCORE_THRESHOLD) . '% đến ' .
                self::format_threshold(self::MAX_LOWSCORE_THRESHOLD) . '%.'
            );
        }
        return round($threshold, 2);
    }

    /**
     * Định dạng số ngưỡng gọn gàng cho thông báo (ví dụ 65.00 -> "65", 65.50 -> "65.5").
     *
     * @param float $threshold
     * @return string
     */
    public static function format_threshold(float $threshold): string {
        $formatted = rtrim(rtrim(number_format(round($threshold, 2), 2, '.', ''), '0'), '.');
        return ($formatted === '' || $formatted === '-0') ? '0' : $formatted;
    }

    /**
     * Lấy ngưỡng phần trăm điểm thấp đã cấu hình cho 1 quiz (mặc định 65.0%).
     *
     * @param int $quizid
     * @return float
     */
    public static function get_lowscore_threshold(int $quizid): float {
        global $DB;

        if ($quizid <= 0 || !self::threshold_column_ready()) {
            return self::DEFAULT_LOWSCORE_THRESHOLD;
        }

        $record = $DB->get_record(self::TABLE, ['quizid' => $quizid], 'lowscore_threshold', IGNORE_MISSING);
        if (!$record || $record->lowscore_threshold === null) {
            return self::DEFAULT_LOWSCORE_THRESHOLD;
        }
        return round((float)$record->lowscore_threshold, 2);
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
            if (self::threshold_column_ready()) {
                $record->lowscore_threshold = self::DEFAULT_LOWSCORE_THRESHOLD;
            }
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

    /**
     * Lưu (upsert) ngưỡng phần trăm điểm thấp cho 1 quiz và đồng bộ ngay các bản ghi "lowscore" của học viên.
     *
     * @param int $quizid
     * @param int $courseid
     * @param float $threshold
     * @param int $userid
     * @return array{old_threshold: float, new_threshold: float, added_count: int, removed_count: int}
     */
    public static function set_quiz_threshold(int $quizid, int $courseid, float $threshold, int $userid): array {
        global $DB;

        $newthreshold = self::normalize_threshold($threshold);
        $oldthreshold = self::get_lowscore_threshold($quizid);
        $now = time();

        $existing = $DB->get_record(self::TABLE, ['quizid' => $quizid], 'id', IGNORE_MISSING);
        if ($existing) {
            $update = new \stdClass();
            $update->id = (int)$existing->id;
            $update->courseid = $courseid;
            $update->lowscore_threshold = $newthreshold;
            $update->usermodified = $userid;
            $update->timemodified = $now;
            $DB->update_record(self::TABLE, $update);
        } else {
            $record = new \stdClass();
            $record->quizid = $quizid;
            $record->courseid = $courseid;
            $record->allow_new_doc_suggest = self::DEFAULT_ALLOW_NEW;
            $record->lowscore_threshold = $newthreshold;
            $record->usermodified = $userid;
            $record->timemodified = $now;
            $DB->insert_record(self::TABLE, $record);
        }

        $sync = quiz_grade_helper::sync_lowscore_for_quiz_threshold_change($quizid, $oldthreshold, $newthreshold);

        return [
            'old_threshold' => $oldthreshold,
            'new_threshold' => $newthreshold,
            'added_count'   => (int)$sync['added_count'],
            'removed_count' => (int)$sync['removed_count'],
        ];
    }

    /**
     * Áp dụng đồng loạt một ngưỡng phần trăm điểm thấp cho toàn bộ quiz đang hoạt động trong 1 khóa học,
     * đồng thời đối chiếu lại bản ghi "lowscore" cho từng quiz theo đúng ngưỡng cũ/mới của từng quiz.
     *
     * @param int $courseid
     * @param float $threshold
     * @param int $userid
     * @return array{updated_count: int, new_threshold: float, added_count: int, removed_count: int}
     */
    public static function set_course_thresholds(int $courseid, float $threshold, int $userid): array {
        global $DB;

        $newthreshold = self::normalize_threshold($threshold);

        $sql = "SELECT q.id AS quizid
                FROM {quiz} AS q
                JOIN {course_modules} AS cm ON q.id = cm.instance AND cm.course = q.course
                JOIN {modules} AS m ON cm.module = m.id
                WHERE q.course = :courseid
                AND m.name = 'quiz'
                AND cm.deletioninprogress = 0";

        $quizzes = $DB->get_records_sql($sql, ['courseid' => $courseid]);
        $updatedcount = 0;
        $totaladded = 0;
        $totalremoved = 0;

        foreach ($quizzes as $q) {
            $res = self::set_quiz_threshold((int)$q->quizid, $courseid, $newthreshold, $userid);
            $updatedcount++;
            $totaladded += (int)$res['added_count'];
            $totalremoved += (int)$res['removed_count'];
        }

        return [
            'updated_count' => $updatedcount,
            'new_threshold' => $newthreshold,
            'added_count'   => $totaladded,
            'removed_count' => $totalremoved,
        ];
    }
}
