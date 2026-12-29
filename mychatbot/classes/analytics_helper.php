<?php
namespace local_mychatbot;

defined('MOODLE_INTERNAL') || die();

/**
 * Tiện ích phân tích học tập nhận thức thời gian (Time-Aware / As-Of-Now Analytics)
 * dùng chung cho analyze_course_progress và analyze_student_progress nhằm đảm bảo
 * hai API luôn đồng nhất về phạm vi đánh giá, điểm hiệu dụng, tỷ lệ hoàn thành và thời gian ân hạn.
 */
class analytics_helper {
    /** @var int Cửa sổ "sắp hết hạn" (72 giờ = 3 ngày) — chỉ mang tính thông tin, không phạt. */
    public const DUE_SOON_SECONDS = 259200;

    /** @var int Thời gian ân hạn (ngày) kể từ ngày bắt đầu khóa học / ngày ghi danh. */
    public const GRACE_PERIOD_DAYS = 7;

    /**
     * Lấy danh sách học viên active trong khóa học (loại trừ giảng viên / quản lý).
     *
     * @param \context_course $context
     * @return array<int, \stdClass> Map userid => (object)[id, fullname]
     */
    public static function get_active_students(\context_course $context): array {
        $enrolled_users = get_enrolled_users(
            $context,
            '',
            0,
            'u.id, u.firstname, u.lastname',
            'u.lastname ASC, u.firstname ASC',
            0,
            0,
            true
        );

        $students_map = [];
        foreach ($enrolled_users as $u) {
            if (
                has_capability('moodle/grade:viewall', $context, $u->id) ||
                has_capability('moodle/course:update', $context, $u->id)
            ) {
                continue;
            }
            $students_map[(int)$u->id] = (object)[
                'id' => (int)$u->id,
                'fullname' => trim($u->firstname . ' ' . $u->lastname),
            ];
        }

        return $students_map;
    }

    /**
     * Lấy mốc thời gian bắt đầu ghi danh hiệu lực sớm nhất của từng học viên trong khóa học.
     *
     * @param int $courseid
     * @param int[] $userids
     * @return array<int, int> Map userid => Unix timestamp
     */
    public static function get_student_enrol_times(int $courseid, array $userids): array {
        global $DB;

        if (empty($userids)) {
            return [];
        }

        list($insql, $params) = $DB->get_in_or_equal($userids, SQL_PARAMS_NAMED, 'euid');
        $params['courseid'] = $courseid;

        $sql = "SELECT ue.id, ue.userid, ue.timestart, ue.timecreated
                  FROM {user_enrolments} ue
                  JOIN {enrol} e ON e.id = ue.enrolid
                 WHERE e.courseid = :courseid
                   AND e.status = 0
                   AND ue.status = 0
                   AND ue.userid {$insql}";
        $records = $DB->get_records_sql($sql, $params);

        $result = [];
        foreach ($records as $rec) {
            $uid = (int)$rec->userid;
            $ts = ((int)$rec->timestart > 0) ? (int)$rec->timestart : (int)$rec->timecreated;
            if ($ts <= 0) {
                continue;
            }
            if (!isset($result[$uid]) || $ts < $result[$uid]) {
                $result[$uid] = $ts;
            }
        }

        return $result;
    }

    /**
     * Lấy các mốc thời gian override cá nhân cho danh sách Quiz ({quiz_overrides}).
     *
     * @param int[] $quizids
     * @return array<int, array<int, \stdClass>> Map quizid => [userid => override]
     */
    public static function get_user_quiz_overrides(array $quizids): array {
        global $DB;

        if (empty($quizids)) {
            return [];
        }

        list($insql, $params) = $DB->get_in_or_equal($quizids, SQL_PARAMS_NAMED, 'qov');
        $sql = "SELECT id, quiz, userid, timeopen, timeclose
                  FROM {quiz_overrides}
                 WHERE quiz {$insql}
                   AND userid IS NOT NULL";
        $records = $DB->get_records_sql($sql, $params);

        $map = [];
        foreach ($records as $rec) {
            $map[(int)$rec->quiz][(int)$rec->userid] = $rec;
        }
        return $map;
    }

    /**
     * Lấy các mốc thời gian override cá nhân cho danh sách Assignment ({assign_overrides}).
     *
     * @param int[] $assignids
     * @return array<int, array<int, \stdClass>> Map assignid => [userid => override]
     */
    public static function get_user_assign_overrides(array $assignids): array {
        global $DB;

        if (empty($assignids)) {
            return [];
        }

        list($insql, $params) = $DB->get_in_or_equal($assignids, SQL_PARAMS_NAMED, 'aov');
        $sql = "SELECT id, assignid, userid, allowsubmissionsfromdate, duedate, cutoffdate
                  FROM {assign_overrides}
                 WHERE assignid {$insql}
                   AND userid IS NOT NULL";
        $records = $DB->get_records_sql($sql, $params);

        $map = [];
        foreach ($records as $rec) {
            $map[(int)$rec->assignid][(int)$rec->userid] = $rec;
        }
        return $map;
    }

    /**
     * Trích xuất mốc thời gian mở sớm nhất (d >= t) từ JSON Restrict Access của Moodle
     * (chỉ áp dụng cho điều kiện hội '&' ở cấp cao nhất để tránh phân tích sai điều kiện phủ định/OR).
     *
     * @param string|null $availabilityjson
     * @return int Unix timestamp hoặc 0 nếu không bị khóa theo ngày mở
     */
    public static function extract_availability_from_date(?string $availabilityjson): int {
        if ($availabilityjson === null || trim($availabilityjson) === '') {
            return 0;
        }

        $decoded = json_decode($availabilityjson, true);
        if (!is_array($decoded)) {
            return 0;
        }

        $op = $decoded['op'] ?? '&';
        if ($op !== '&' || empty($decoded['c']) || !is_array($decoded['c'])) {
            return 0;
        }

        $max_from = 0;
        foreach ($decoded['c'] as $cond) {
            if (!is_array($cond)) {
                continue;
            }
            if (($cond['type'] ?? '') === 'date' && ($cond['d'] ?? '') === '>=') {
                $t = (int)($cond['t'] ?? 0);
                if ($t > $max_from) {
                    $max_from = $t;
                }
            }
        }

        return $max_from;
    }

    /**
     * Phân loại vòng đời thời gian của một Quiz/Assignment tại thời điểm $now.
     *
     * @param int $now
     * @param int $open_time
     * @param int $due_time
     * @param int $completion_expected
     * @param int $avail_from
     * @return array{time_status: string, effective_open: int, effective_due: int}
     */
    public static function classify_activity_time_status(
        int $now,
        int $open_time,
        int $due_time,
        int $completion_expected = 0,
        int $avail_from = 0
    ): array {
        $effective_open = max($open_time, $avail_from);
        $effective_due = ($due_time > 0) ? $due_time : $completion_expected;

        if ($effective_open > 0 && $now < $effective_open) {
            $status = 'upcoming';
        } elseif ($effective_due <= 0) {
            $status = 'no_deadline';
        } elseif ($now >= $effective_due) {
            $status = 'closed';
        } elseif (($effective_due - $now) <= self::DUE_SOON_SECONDS) {
            $status = 'due_soon';
        } else {
            $status = 'open';
        }

        return [
            'time_status' => $status,
            'effective_open' => $effective_open,
            'effective_due' => $effective_due,
        ];
    }

    /**
     * Tính số ngày không truy cập và cờ ân hạn đầu khóa/mới ghi danh cho 1 học viên.
     *
     * @param int $now
     * @param int|null $lastaccess
     * @param int $course_startdate
     * @param int $enrol_time
     * @return array{never_accessed: bool, days_inactive: int, in_grace_period: bool}
     */
    public static function compute_inactivity(
        int $now,
        ?int $lastaccess,
        int $course_startdate,
        int $enrol_time
    ): array {
        $eligible_start = max($course_startdate, $enrol_time);
        $never_accessed = ($lastaccess === null || $lastaccess <= 0);

        if ($eligible_start > 0 && $now < $eligible_start) {
            return [
                'never_accessed' => $never_accessed,
                'days_inactive' => 0,
                'in_grace_period' => true,
            ];
        }

        if ($never_accessed) {
            if ($eligible_start > 0) {
                $days_since = max(0, (int)floor(($now - $eligible_start) / 86400));
                return [
                    'never_accessed' => true,
                    'days_inactive' => min(30, $days_since),
                    'in_grace_period' => ($days_since < self::GRACE_PERIOD_DAYS),
                ];
            }
            return [
                'never_accessed' => true,
                'days_inactive' => 30,
                'in_grace_period' => false,
            ];
        }

        $days_inactive = max(0, (int)floor(($now - $lastaccess) / 86400));
        return [
            'never_accessed' => false,
            'days_inactive' => $days_inactive,
            'in_grace_period' => false,
        ];
    }

    /**
     * Tính tỷ lệ hoàn thành học liệu có nhận thức thời gian (chỉ xét các module đã đến hạn
     * hoặc module học liệu không đặt hạn nhưng >= 50% lớp đã hoàn thành).
     *
     * @param int $courseid
     * @param array<int, \stdClass> $students_map
     * @param int $now
     * @param array<int, array{time_status: string, effective_due: int}> $activity_time_by_cmid
     * @param array<int, int> $enrol_times
     * @return array{
     *   enabled: bool,
     *   total_mods: int,
     *   expected_mods: int,
     *   has_baseline: bool,
     *   completion_by_user: array<int, float>,
     *   overall_completion_by_user: array<int, float>,
     *   has_baseline_by_user: array<int, bool>
     * }
     */
    public static function compute_time_aware_completion(
        int $courseid,
        array $students_map,
        int $now,
        array $activity_time_by_cmid,
        array $enrol_times
    ): array {
        global $DB;

        $mod_sql = "SELECT cm.id AS cmid,
                           m.name AS modname,
                           cm.completionexpected,
                           cm.availability AS cm_availability,
                           cs.availability AS section_availability
                      FROM {course_modules} cm
                      JOIN {modules} m ON m.id = cm.module
                 LEFT JOIN {course_sections} cs ON cs.id = cm.section
                     WHERE cm.course = :courseid
                       AND cm.visible = 1
                       AND cm.deletioninprogress = 0
                       AND cm.completion > 0
                       AND (cs.visible IS NULL OR cs.visible = 1)";
        $mods = $DB->get_records_sql($mod_sql, ['courseid' => $courseid]);
        $total_mods = count($mods);

        if ($total_mods === 0) {
            return [
                'enabled' => false,
                'total_mods' => 0,
                'expected_mods' => 0,
                'has_baseline' => false,
                'completion_by_user' => [],
                'overall_completion_by_user' => [],
                'has_baseline_by_user' => [],
            ];
        }

        $due_cmids = [];
        $due_time_by_cmid = [];
        $undated_cmids = [];

        foreach ($mods as $mod) {
            $cmid = (int)$mod->cmid;
            $avail_from = max(
                self::extract_availability_from_date($mod->cm_availability ?? null),
                self::extract_availability_from_date($mod->section_availability ?? null)
            );

            if (isset($activity_time_by_cmid[$cmid])) {
                $status = $activity_time_by_cmid[$cmid]['time_status'];
                $eff_due = (int)$activity_time_by_cmid[$cmid]['effective_due'];
                if ($status === 'closed') {
                    $due_cmids[$cmid] = true;
                    $due_time_by_cmid[$cmid] = $eff_due;
                }
                // upcoming / open / due_soon / no_deadline quiz/assign không ép vào mẫu số completion bắt buộc
                continue;
            }

            if ($avail_from > 0 && $now < $avail_from) {
                continue;
            }

            $expected = (int)$mod->completionexpected;
            if ($expected > 0) {
                if ($now >= $expected) {
                    $due_cmids[$cmid] = true;
                    $due_time_by_cmid[$cmid] = $expected;
                }
                // expected > now -> tương lai, loại khỏi mẫu số
                continue;
            }

            $undated_cmids[$cmid] = true;
        }

        $comp_sql = "SELECT cmc.id, cmc.userid, cmc.coursemoduleid
                       FROM {course_modules_completion} cmc
                       JOIN {course_modules} cm ON cm.id = cmc.coursemoduleid
                      WHERE cm.course = :courseid
                        AND cm.visible = 1
                        AND cm.deletioninprogress = 0
                        AND cm.completion > 0
                        AND cmc.completionstate IN (1, 2)";
        $comp_records = $DB->get_records_sql($comp_sql, ['courseid' => $courseid]);

        $completed_by_user = [];
        $undated_completers = [];
        foreach ($comp_records as $rec) {
            $uid = (int)$rec->userid;
            $cmid = (int)$rec->coursemoduleid;
            if (!isset($students_map[$uid]) || !isset($mods[$cmid])) {
                continue;
            }
            $completed_by_user[$uid][$cmid] = true;
            if (isset($undated_cmids[$cmid])) {
                $undated_completers[$cmid][$uid] = true;
            }
        }

        // Chỉ đưa học liệu không đặt hạn (PDF/Page/URL) vào mốc kỳ vọng nếu >= 50% lớp đã hoàn thành
        $expected_cmids = $due_cmids;
        $student_count = count($students_map);
        if ($student_count >= 2) {
            foreach ($undated_cmids as $cmid => $unused) {
                $done_users = isset($undated_completers[$cmid]) ? count($undated_completers[$cmid]) : 0;
                if (($done_users / $student_count) >= 0.50) {
                    $expected_cmids[$cmid] = true;
                }
            }
        }

        $completion_by_user = [];
        $overall_completion_by_user = [];
        $has_baseline_by_user = [];

        foreach ($students_map as $uid => $unused) {
            $user_done = $completed_by_user[$uid] ?? [];
            $overall_completion_by_user[$uid] = min(
                100.0,
                round((count($user_done) / $total_mods) * 100.0, 1)
            );

            $enrol_ts = $enrol_times[$uid] ?? 0;
            $user_expected_total = 0;
            $user_expected_done = 0;

            foreach ($expected_cmids as $cmid => $unused_flag) {
                $cm_due = $due_time_by_cmid[$cmid] ?? 0;
                $did_it = isset($user_done[$cmid]);
                // Học viên ghi danh sau hạn đóng của module và không làm -> không tính phạt vào mẫu số của riêng HV đó
                if (!$did_it && $cm_due > 0 && $enrol_ts > $cm_due) {
                    continue;
                }
                $user_expected_total++;
                if ($did_it) {
                    $user_expected_done++;
                }
            }

            if ($user_expected_total > 0) {
                $has_baseline_by_user[$uid] = true;
                $completion_by_user[$uid] = min(
                    100.0,
                    round(($user_expected_done / $user_expected_total) * 100.0, 1)
                );
            } else {
                $has_baseline_by_user[$uid] = false;
                $completion_by_user[$uid] = 0.0;
            }
        }

        return [
            'enabled' => true,
            'total_mods' => $total_mods,
            'expected_mods' => count($expected_cmids),
            'has_baseline' => (count($expected_cmids) > 0),
            'completion_by_user' => $completion_by_user,
            'overall_completion_by_user' => $overall_completion_by_user,
            'has_baseline_by_user' => $has_baseline_by_user,
        ];
    }

    /**
     * Tính trung vị của mảng số (dùng làm chuẩn đối chiếu tốc độ lớp cho khóa tự học không hạn).
     *
     * @param array<int|float> $values
     * @return float
     */
    public static function compute_median(array $values): float {
        $count = count($values);
        if ($count === 0) {
            return 0.0;
        }
        sort($values, SORT_NUMERIC);
        $mid = intdiv($count, 2);
        if ($count % 2 === 0) {
            return ((float)$values[$mid - 1] + (float)$values[$mid]) / 2.0;
        }
        return (float)$values[$mid];
    }

    /**
     * Xây dựng payload evaluation_scope chuẩn hóa khớp với FastAPI EvaluationScope.
     *
     * @param int $now
     * @param int $startdate
     * @param int $enddate
     * @param array<string, int> $counts Keys: closed, open, due_soon, upcoming, no_deadline
     * @param bool $has_graded_data
     * @param bool $has_completion_baseline
     * @return array<string, mixed>
     */
    public static function build_evaluation_scope(
        int $now,
        int $startdate,
        int $enddate,
        array $counts,
        bool $has_graded_data,
        bool $has_completion_baseline
    ): array {
        $closed = (int)($counts['closed'] ?? 0);
        $open = (int)($counts['open'] ?? 0);
        $due_soon = (int)($counts['due_soon'] ?? 0);
        $upcoming = (int)($counts['upcoming'] ?? 0);
        $no_deadline = (int)($counts['no_deadline'] ?? 0);
        $total = $closed + $open + $due_soon + $upcoming + $no_deadline;

        $elapsed_pct = null;
        if ($startdate > 0 && $enddate > $startdate) {
            if ($now <= $startdate) {
                $elapsed_pct = 0.0;
            } elseif ($now >= $enddate) {
                $elapsed_pct = 100.0;
            } else {
                $elapsed_pct = round((($now - $startdate) / ($enddate - $startdate)) * 100.0, 1);
            }
        }

        if ($startdate > 0 && $now < $startdate && !$has_graded_data && $closed === 0) {
            $maturity = 'pre_start';
        } elseif ($closed === 0) {
            $maturity = 'no_due_activities';
        } elseif ($total > 0 && ($closed / $total) < 0.35) {
            $maturity = 'early';
        } elseif ($total > 0 && ($closed / $total) < 0.70) {
            $maturity = 'mid';
        } else {
            $maturity = 'mature';
        }

        return [
            'evaluated_at' => $now,
            'course_startdate' => ($startdate > 0) ? $startdate : null,
            'course_enddate' => ($enddate > 0) ? $enddate : null,
            'course_elapsed_percent' => $elapsed_pct,
            'total_activities' => $total,
            'due_activities' => $closed,
            'open_activities' => $open,
            'due_soon_activities' => $due_soon,
            'upcoming_activities' => $upcoming,
            'no_deadline_activities' => $no_deadline,
            'has_graded_data' => $has_graded_data,
            'has_completion_baseline' => $has_completion_baseline,
            'assessment_maturity' => $maturity,
        ];
    }

    /**
     * Định dạng thời gian còn lại trước hạn nộp thành nhãn tiếng Việt dễ đọc.
     *
     * @param int $seconds_remaining
     * @return string
     */
    public static function format_time_remaining(int $seconds_remaining): string {
        if ($seconds_remaining <= 0) {
            return 'đã đóng';
        }
        $days = (int)floor($seconds_remaining / 86400);
        if ($days >= 1) {
            return "còn {$days} ngày";
        }
        $hours = max(1, (int)ceil($seconds_remaining / 3600));
        return "còn {$hours} giờ";
    }
}
