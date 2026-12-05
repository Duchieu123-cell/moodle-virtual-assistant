<?php
namespace local_mychatbot;

defined('MOODLE_INTERNAL') || die();

/**
 * Helper tính điểm chính thức của học viên cho một Quiz theo đúng phương thức tính điểm (grademethod) của Moodle 4.5
 * và quản lý dọn dẹp an toàn các bản ghi gợi ý tài liệu loại "lowscore".
 */
class quiz_grade_helper {
    /** @var int Khớp hằng số Moodle QUIZ_GRADEHIGHEST (điểm cao nhất). */
    public const GRADE_HIGHEST = 1;

    /** @var int Khớp hằng số Moodle QUIZ_GRADEAVERAGE (điểm trung bình cộng). */
    public const GRADE_AVERAGE = 2;

    /** @var int Khớp hằng số Moodle QUIZ_ATTEMPTFIRST (lần nộp đầu tiên). */
    public const ATTEMPT_FIRST = 3;

    /** @var int Khớp hằng số Moodle QUIZ_ATTEMPTLAST (lần nộp cuối cùng). */
    public const ATTEMPT_LAST = 4;

    /** @var float Ngưỡng phần trăm điểm thấp mặc định (<= 65.0%) kích hoạt gợi ý tài liệu ôn tập. */
    public const LOW_SCORE_THRESHOLD = 65.0;

    /**
     * Tính điểm thô (trên thang quiz.sumgrades) từ danh sách attempts đã sắp xếp theo attempt ASC, id ASC.
     * Bám sát logic của \mod_quiz\grade_calculator::compute_grade_for_user() trong Moodle 4.5.
     *
     * @param int $grademethod Giá trị cột {quiz}.grademethod (1..4)
     * @param array $attempts Danh sách object attempt đã hoàn thành (preview = 0, state = 'finished')
     * @return float|null Null nếu chưa có điểm hợp lệ (ví dụ câu tự luận chưa chấm tay)
     */
    public static function compute_raw_grade_from_attempts(int $grademethod, array $attempts): ?float {
        if (empty($attempts)) {
            return null;
        }

        $ordered = array_values($attempts);

        switch ($grademethod) {
            case self::ATTEMPT_FIRST:
                $first = $ordered[0];
                return ($first->sumgrades === null) ? null : (float)$first->sumgrades;

            case self::ATTEMPT_LAST:
                $last = $ordered[count($ordered) - 1];
                return ($last->sumgrades === null) ? null : (float)$last->sumgrades;

            case self::GRADE_AVERAGE:
                $sum = 0.0;
                $count = 0;
                foreach ($ordered as $attempt) {
                    if ($attempt->sumgrades !== null) {
                        $sum += (float)$attempt->sumgrades;
                        $count++;
                    }
                }
                return ($count > 0) ? ($sum / $count) : null;

            case self::GRADE_HIGHEST:
            default:
                $max = null;
                foreach ($ordered as $attempt) {
                    if ($attempt->sumgrades !== null) {
                        $val = (float)$attempt->sumgrades;
                        if ($max === null || $val > $max) {
                            $max = $val;
                        }
                    }
                }
                return $max;
        }
    }

    /**
     * Đánh giá điểm hiệu lực của 1 học viên trên 1 quiz theo đúng grademethod và ngưỡng điểm thấp cấu hình của quiz đó.
     *
     * @param int $quizid
     * @param int $userid
     * @param float|null $thresholdoverride Nếu truyền vào thì dùng thay vì truy vấn ngưỡng từ DB
     * @return array{
     *     has_grade: bool,
     *     is_lowscore: bool,
     *     courseid: int,
     *     grademethod: int,
     *     attempt_count: int,
     *     raw_grade: float|null,
     *     quiz_sumgrades: float,
     *     display_grade: float|null,
     *     display_max_grade: float,
     *     percentage: float|null,
     *     threshold: float
     * }
     */
    public static function evaluate_user_quiz_grade(int $quizid, int $userid, ?float $thresholdoverride = null): array {
        global $DB;

        $threshold = ($thresholdoverride !== null)
            ? round($thresholdoverride, 2)
            : (($quizid > 0) ? quiz_doc_settings::get_lowscore_threshold($quizid) : self::LOW_SCORE_THRESHOLD);

        $empty = [
            'has_grade'         => false,
            'is_lowscore'       => false,
            'courseid'          => 0,
            'grademethod'       => self::GRADE_HIGHEST,
            'attempt_count'     => 0,
            'raw_grade'         => null,
            'quiz_sumgrades'    => 0.0,
            'display_grade'     => null,
            'display_max_grade' => 0.0,
            'percentage'        => null,
            'threshold'         => $threshold,
        ];

        if ($quizid <= 0 || $userid <= 0) {
            return $empty;
        }

        $quiz = $DB->get_record(
            'quiz',
            ['id' => $quizid],
            'id, course, grademethod, sumgrades, grade, decimalpoints',
            IGNORE_MISSING
        );
        if (!$quiz) {
            return $empty;
        }

        $grademethod = (int)$quiz->grademethod;
        $quizsumgrades = (float)$quiz->sumgrades;
        $quizgrade = (float)$quiz->grade;
        $decimals = isset($quiz->decimalpoints) ? max(0, min(5, (int)$quiz->decimalpoints)) : 2;

        $sql = "SELECT qa.id, qa.attempt, qa.sumgrades
                FROM {quiz_attempts} AS qa
                WHERE qa.quiz = :quizid
                  AND qa.userid = :userid
                  AND qa.state = 'finished'
                  AND qa.preview = 0
                ORDER BY qa.attempt ASC, qa.id ASC";

        $attempts = $DB->get_records_sql($sql, [
            'quizid' => $quizid,
            'userid' => $userid,
        ]);

        $attemptcount = count($attempts);
        $base = array_merge($empty, [
            'courseid'       => (int)$quiz->course,
            'grademethod'    => $grademethod,
            'attempt_count'  => $attemptcount,
            'quiz_sumgrades' => $quizsumgrades,
        ]);

        if ($attemptcount === 0 || $quizsumgrades <= 0.0) {
            return $base;
        }

        $rawgrade = self::compute_raw_grade_from_attempts($grademethod, $attempts);
        if ($rawgrade === null) {
            return $base;
        }

        $percentage = round(($rawgrade / $quizsumgrades) * 100.0, 4);

        // Quy đổi sang thang điểm hiển thị của Quiz (quiz.grade nếu > 0, fallback quiz.sumgrades).
        if ($quizgrade > 0.0) {
            $displaymax = round($quizgrade, $decimals);
            $displaygrade = round(($rawgrade * $quizgrade) / $quizsumgrades, $decimals);
        } else {
            $displaymax = round($quizsumgrades, $decimals);
            $displaygrade = round($rawgrade, $decimals);
        }

        return array_merge($base, [
            'has_grade'         => true,
            'is_lowscore'       => ($percentage <= $threshold),
            'raw_grade'         => $rawgrade,
            'display_grade'     => $displaygrade,
            'display_max_grade' => $displaymax,
            'percentage'        => $percentage,
            'threshold'         => $threshold,
        ]);
    }

    /**
     * Đồng bộ hàng loạt bản ghi gợi ý loại "lowscore" của học viên khi giảng viên thay đổi ngưỡng điểm thấp của 1 quiz:
     * - Nếu ngưỡng TĂNG (new > old): kiểm tra các học viên chưa có bản ghi lowscore và thêm bản ghi nếu điểm hiệu lực <= newthreshold.
     * - Nếu ngưỡng GIẢM (new < old): kiểm tra các học viên đang có bản ghi lowscore và xóa (kèm references con) nếu điểm hiệu lực > newthreshold.
     * Tuyệt đối KHÔNG đụng tới bản ghi loại "new".
     *
     * @param int $quizid
     * @param float $oldthreshold
     * @param float $newthreshold
     * @return array{added_count: int, removed_count: int}
     */
    public static function sync_lowscore_for_quiz_threshold_change(
        int $quizid,
        float $oldthreshold,
        float $newthreshold
    ): array {
        global $DB;

        $summary = [
            'added_count'   => 0,
            'removed_count' => 0,
        ];

        if ($quizid <= 0 || abs($newthreshold - $oldthreshold) < 0.0001) {
            return $summary;
        }

        $quiz = $DB->get_record(
            'quiz',
            ['id' => $quizid],
            'id, course, grademethod, sumgrades',
            IGNORE_MISSING
        );
        if (!$quiz) {
            return $summary;
        }

        $courseid = (int)$quiz->course;
        $grademethod = (int)$quiz->grademethod;
        $quizsumgrades = (float)$quiz->sumgrades;

        if ($newthreshold > $oldthreshold) {
            // NGƯỠNG TĂNG: kiểm tra các học viên active đã hoàn thành bài nhưng chưa có bản ghi lowscore.
            if ($quizsumgrades <= 0.0 || $courseid <= 0) {
                return $summary;
            }

            $sql = "SELECT qa.id, qa.userid, qa.attempt, qa.sumgrades
                    FROM {quiz_attempts} AS qa
                    JOIN {user} AS u ON u.id = qa.userid AND u.deleted = 0
                    WHERE qa.quiz = :quizid
                      AND qa.state = 'finished'
                      AND qa.preview = 0
                    ORDER BY qa.userid ASC, qa.attempt ASC, qa.id ASC";
            $attempts = $DB->get_records_sql($sql, ['quizid' => $quizid]);
            if (empty($attempts)) {
                return $summary;
            }

            $attemptsbyuser = [];
            foreach ($attempts as $att) {
                $attemptsbyuser[(int)$att->userid][] = $att;
            }

            $existinguids = $DB->get_fieldset_select(
                'local_mychatbot_quiz_doc_suggestion_content',
                'userid',
                'quizid = :quizid AND type = :type',
                ['quizid' => $quizid, 'type' => 'lowscore']
            );
            $existingmap = array_flip(array_map('intval', $existinguids));
            $coursecontext = \context_course::instance($courseid);
            $now = time();

            foreach ($attemptsbyuser as $uid => $userattempts) {
                if (isset($existingmap[$uid])) {
                    continue;
                }
                if (
                    !is_enrolled($coursecontext, $uid, '', true) ||
                    has_capability('moodle/course:update', $coursecontext, $uid) ||
                    has_capability('moodle/grade:viewall', $coursecontext, $uid)
                ) {
                    continue;
                }

                $rawgrade = self::compute_raw_grade_from_attempts($grademethod, $userattempts);
                if ($rawgrade === null) {
                    continue;
                }

                $percentage = round(($rawgrade / $quizsumgrades) * 100.0, 4);
                if ($percentage <= $newthreshold) {
                    $record = new \stdClass();
                    $record->userid = $uid;
                    $record->quizid = $quizid;
                    $record->courseid = $courseid;
                    $record->content = '...';
                    $record->timecreated = $now;
                    $record->latest = 1;
                    $record->type = 'lowscore';
                    $DB->insert_record('local_mychatbot_quiz_doc_suggestion_content', $record);
                    $summary['added_count']++;
                }
            }

            return $summary;
        }

        // NGƯỠNG GIẢM: kiểm tra các học viên đang có bản ghi lowscore và xóa nếu điểm hiện đã > newthreshold.
        $existingrows = $DB->get_records(
            'local_mychatbot_quiz_doc_suggestion_content',
            ['quizid' => $quizid, 'type' => 'lowscore'],
            '',
            'id, userid'
        );
        if (empty($existingrows)) {
            return $summary;
        }

        $contentidsbyuser = [];
        foreach ($existingrows as $row) {
            $contentidsbyuser[(int)$row->userid][] = (int)$row->id;
        }

        $targetuids = array_keys($contentidsbyuser);
        list($insql, $inparams) = $DB->get_in_or_equal($targetuids, SQL_PARAMS_NAMED, 'uid');
        $inparams['quizid'] = $quizid;

        $sql = "SELECT qa.id, qa.userid, qa.attempt, qa.sumgrades
                FROM {quiz_attempts} AS qa
                WHERE qa.quiz = :quizid
                  AND qa.userid {$insql}
                  AND qa.state = 'finished'
                  AND qa.preview = 0
                ORDER BY qa.userid ASC, qa.attempt ASC, qa.id ASC";
        $attempts = $DB->get_records_sql($sql, $inparams);

        $attemptsbyuser = [];
        foreach ($attempts as $att) {
            $attemptsbyuser[(int)$att->userid][] = $att;
        }

        $contentidstodelete = [];
        foreach ($contentidsbyuser as $uid => $cids) {
            $userattempts = $attemptsbyuser[$uid] ?? [];
            if (empty($userattempts) || $quizsumgrades <= 0.0) {
                $contentidstodelete = array_merge($contentidstodelete, $cids);
                $summary['removed_count']++;
                continue;
            }

            $rawgrade = self::compute_raw_grade_from_attempts($grademethod, $userattempts);
            if ($rawgrade === null) {
                // Bài tự luận chưa chấm điểm -> giữ nguyên để tránh xóa nhầm.
                continue;
            }

            $percentage = round(($rawgrade / $quizsumgrades) * 100.0, 4);
            if ($percentage > $newthreshold) {
                $contentidstodelete = array_merge($contentidstodelete, $cids);
                $summary['removed_count']++;
            }
        }

        if (!empty($contentidstodelete)) {
            list($delinsql, $delparams) = $DB->get_in_or_equal($contentidstodelete, SQL_PARAMS_NAMED, 'cid');
            $DB->delete_records_select('local_mychatbot_quiz_doc_suggestion_references', "contentid {$delinsql}", $delparams);
            $DB->delete_records_select('local_mychatbot_quiz_doc_suggestion_content', "id {$delinsql}", $delparams);
        }

        return $summary;
    }

    /**
     * Xóa an toàn toàn bộ gợi ý tài liệu loại "lowscore" (gồm cả bảng con references) của 1 học viên cho 1 quiz.
     * Tuyệt đối KHÔNG đụng tới bản ghi loại "new".
     *
     * @param int $userid
     * @param int $quizid
     * @return void
     */
    public static function cleanup_lowscore_suggestions(int $userid, int $quizid): void {
        global $DB;

        if ($userid <= 0 || $quizid <= 0) {
            return;
        }

        $contentids = $DB->get_fieldset_select(
            'local_mychatbot_quiz_doc_suggestion_content',
            'id',
            'userid = :userid AND quizid = :quizid AND type = :type',
            ['userid' => $userid, 'quizid' => $quizid, 'type' => 'lowscore']
        );

        if (!empty($contentids)) {
            list($insql, $params) = $DB->get_in_or_equal($contentids, SQL_PARAMS_NAMED, 'cid');
            $DB->delete_records_select('local_mychatbot_quiz_doc_suggestion_references', "contentid {$insql}", $params);
            $DB->delete_records_select('local_mychatbot_quiz_doc_suggestion_content', "id {$insql}", $params);
        }
    }
}
