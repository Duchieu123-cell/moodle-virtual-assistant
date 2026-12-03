<?php
namespace local_mychatbot\external;

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;

class analyze_course_progress extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'ID của khóa học được chọn')
        ]);
    }

    /**
     * Truy vấn đa tín hiệu học tập trong khóa học, đọc/ghi snapshot lịch sử và gọi FastAPI phân tích.
     */
    public static function execute($courseid) {
        global $DB;

        $params = self::validate_parameters(self::execute_parameters(), ['courseid' => $courseid]);
        $courseid = $params['courseid'];

        $base_url = get_config('local_mychatbot', 'fastapi_url');
        if (empty($base_url)) {
            throw new \moodle_exception('FastAPI URL is not configured.');
        }
        if ($courseid <= 1) {
            throw new \moodle_exception('invalidcourseid', 'error');
        }

        $context = \context_course::instance($courseid);
        self::validate_context($context);

        if (!has_capability('moodle/grade:viewall', $context) && !has_capability('moodle/course:update', $context)) {
            throw new \moodle_exception('nopermissions', 'error', '', 'Bạn không có quyền giảng dạy trong khóa học này');
        }

        $now = time();

        // 1. Lấy danh sách học viên active (loại trừ giảng viên/quản lý).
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
            if (has_capability('moodle/grade:viewall', $context, $u->id) ||
                has_capability('moodle/course:update', $context, $u->id)) {
                continue;
            }
            $students_map[(int)$u->id] = (object)[
                'id' => (int)$u->id,
                'fullname' => trim($u->firstname . ' ' . $u->lastname),
            ];
        }

        // 2. Lấy điểm tổng kết khóa học (LEFT-MAP để không bỏ sót học viên chưa có điểm).
        $grade_sql = "SELECT gg.userid, gg.finalgrade, gi.grademax
                        FROM {grade_grades} gg
                        JOIN {grade_items} gi ON gi.id = gg.itemid
                       WHERE gi.courseid = :courseid
                         AND gi.itemtype = 'course'";
        $grade_records = $DB->get_records_sql($grade_sql, ['courseid' => $courseid]);
        $grades_by_user = [];
        foreach ($grade_records as $rec) {
            if (!is_null($rec->finalgrade) && (float)$rec->grademax > 0) {
                $grades_by_user[(int)$rec->userid] = round(((float)$rec->finalgrade / (float)$rec->grademax) * 100.0, 2);
            }
        }

        // 3. Lấy lần truy cập khóa học gần nhất ({user_lastaccess}).
        $lastaccess_records = $DB->get_records('user_lastaccess', ['courseid' => $courseid], '', 'userid, timeaccess');
        $lastaccess_by_user = [];
        foreach ($lastaccess_records as $rec) {
            $lastaccess_by_user[(int)$rec->userid] = (int)$rec->timeaccess;
        }

        // 4. Lấy tỷ lệ hoàn thành học liệu ({course_modules_completion}).
        $total_completion_mods = $DB->count_records_select(
            'course_modules',
            'course = ? AND visible = 1 AND deletioninprogress = 0 AND completion > 0',
            [$courseid]
        );
        $completion_tracking_enabled = ($total_completion_mods > 0);
        $completion_by_user = [];
        if ($completion_tracking_enabled) {
            $comp_sql = "SELECT cmc.userid, COUNT(cmc.id) AS completed_count
                           FROM {course_modules_completion} cmc
                           JOIN {course_modules} cm ON cm.id = cmc.coursemoduleid
                          WHERE cm.course = :courseid
                            AND cm.visible = 1
                            AND cm.deletioninprogress = 0
                            AND cm.completion > 0
                            AND cmc.completionstate IN (1, 2)
                       GROUP BY cmc.userid";
            $comp_records = $DB->get_records_sql($comp_sql, ['courseid' => $courseid]);
            foreach ($comp_records as $rec) {
                $completion_by_user[(int)$rec->userid] = min(
                    100.0,
                    round(((int)$rec->completed_count / $total_completion_mods) * 100.0, 1)
                );
            }
        }

        // 5. Thu thập thống kê từng Quiz & Assignment (Bottleneck & Missed/Late).
        $student_count = count($students_map);
        $activities_payload = [];
        $student_missed = array_fill_keys(array_keys($students_map), 0);
        $student_late = array_fill_keys(array_keys($students_map), 0);
        $student_participated = array_fill_keys(array_keys($students_map), 0);
        $student_chronological_scores = array_fill_keys(array_keys($students_map), []);
        $total_activities = 0;

        // 5a. Quizzes
        $quiz_sql = "SELECT q.id, q.name, q.timeclose, q.sumgrades, q.grade, cm.id AS cmid
                       FROM {quiz} q
                       JOIN {course_modules} cm ON cm.instance = q.id AND cm.course = q.course
                       JOIN {modules} m ON m.id = cm.module
                      WHERE q.course = :courseid
                        AND m.name = 'quiz'
                        AND cm.visible = 1
                        AND cm.deletioninprogress = 0
                   ORDER BY cm.id ASC";
        $quizzes = $DB->get_records_sql($quiz_sql, ['courseid' => $courseid]);
        foreach ($quizzes as $q) {
            $total_activities++;
            $max_grade = ((float)$q->grade > 0) ? (float)$q->grade : (float)$q->sumgrades;
            $q_grades = $DB->get_records('quiz_grades', ['quiz' => $q->id], '', 'userid, grade');

            $att_sql = "SELECT userid,
                               MAX(CASE WHEN state = 'finished' THEN 1 ELSE 0 END) AS has_finished,
                               MAX(CASE WHEN state = 'finished' THEN timefinish ELSE 0 END) AS last_finish
                          FROM {quiz_attempts}
                         WHERE quiz = :quizid
                      GROUP BY userid";
            $q_attempts = $DB->get_records_sql($att_sql, ['quizid' => $q->id]);

            $q_percents = [];
            $submitted_or_attempted = 0;
            $missed = 0;
            $late = 0;
            $passed = 0;
            $timeclose = (int)$q->timeclose;

            foreach ($students_map as $uid => $unused) {
                $att = $q_attempts[$uid] ?? null;
                $has_finished = $att && ((int)$att->has_finished === 1);
                $g_rec = $q_grades[$uid] ?? null;

                if ($has_finished || $g_rec) {
                    $submitted_or_attempted++;
                    $student_participated[$uid]++;
                } elseif ($timeclose > 0 && $timeclose < $now) {
                    $missed++;
                    $student_missed[$uid]++;
                }

                if ($has_finished && $timeclose > 0 && (int)$att->last_finish > $timeclose) {
                    $late++;
                    $student_late[$uid]++;
                }

                if ($g_rec && !is_null($g_rec->grade) && $max_grade > 0) {
                    $pct = round(((float)$g_rec->grade / $max_grade) * 100.0, 2);
                    $q_percents[] = $pct;
                    if ($pct >= 50.0) {
                        $passed++;
                    }
                    $student_chronological_scores[$uid][] = [
                        'ts' => ($att && (int)$att->last_finish > 0) ? (int)$att->last_finish : $timeclose,
                        'pct' => $pct,
                    ];
                }
            }

            $activities_payload[] = [
                'name' => $q->name,
                'activity_type' => 'quiz',
                'course_module_id' => (int)$q->cmid,
                'avg_percent' => !empty($q_percents) ? round(array_sum($q_percents) / count($q_percents), 1) : null,
                'submission_rate' => ($student_count > 0) ? round(($submitted_or_attempted / $student_count) * 100.0, 1) : 0.0,
                'pass_rate' => !empty($q_percents) ? round(($passed / count($q_percents)) * 100.0, 1) : null,
                'missed_count' => $missed,
                'late_count' => $late,
            ];
        }

        // 5b. Assignments
        $assign_sql = "SELECT a.id, a.name, a.duedate, a.grade, cm.id AS cmid
                         FROM {assign} a
                         JOIN {course_modules} cm ON cm.instance = a.id AND cm.course = a.course
                         JOIN {modules} m ON m.id = cm.module
                        WHERE a.course = :courseid
                          AND m.name = 'assign'
                          AND cm.visible = 1
                          AND cm.deletioninprogress = 0
                     ORDER BY cm.id ASC";
        $assignments = $DB->get_records_sql($assign_sql, ['courseid' => $courseid]);
        foreach ($assignments as $a) {
            $total_activities++;
            $max_grade = (float)$a->grade;
            $a_grades = $DB->get_records('assign_grades', ['assignment' => $a->id], '', 'userid, grade');
            $a_subs = $DB->get_records('assign_submission', ['assignment' => $a->id, 'latest' => 1], '', 'userid, status, timemodified');

            $a_percents = [];
            $submitted = 0;
            $missed = 0;
            $late = 0;
            $passed = 0;
            $duedate = (int)$a->duedate;

            foreach ($students_map as $uid => $unused) {
                $sub = $a_subs[$uid] ?? null;
                $is_submitted = $sub && ($sub->status === 'submitted');
                $g_rec = $a_grades[$uid] ?? null;

                if ($is_submitted || ($g_rec && (float)$g_rec->grade >= 0)) {
                    $submitted++;
                    $student_participated[$uid]++;
                } elseif ($duedate > 0 && $duedate < $now) {
                    $missed++;
                    $student_missed[$uid]++;
                }

                if ($is_submitted && $duedate > 0 && (int)$sub->timemodified > $duedate) {
                    $late++;
                    $student_late[$uid]++;
                }

                if ($g_rec && !is_null($g_rec->grade) && (float)$g_rec->grade >= 0 && $max_grade > 0) {
                    $pct = round(((float)$g_rec->grade / $max_grade) * 100.0, 2);
                    $a_percents[] = $pct;
                    if ($pct >= 50.0) {
                        $passed++;
                    }
                    $student_chronological_scores[$uid][] = [
                        'ts' => ($sub && (int)$sub->timemodified > 0) ? (int)$sub->timemodified : $duedate,
                        'pct' => $pct,
                    ];
                }
            }

            $activities_payload[] = [
                'name' => $a->name,
                'activity_type' => 'assign',
                'course_module_id' => (int)$a->cmid,
                'avg_percent' => !empty($a_percents) ? round(array_sum($a_percents) / count($a_percents), 1) : null,
                'submission_rate' => ($student_count > 0) ? round(($submitted / $student_count) * 100.0, 1) : 0.0,
                'pass_rate' => !empty($a_percents) ? round(($passed / count($q_percents = $a_percents)) * 100.0, 1) : null,
                'missed_count' => $missed,
                'late_count' => $late,
            ];
        }

        // 6. Đọc snapshot khóa học & học viên trước đó để tính delta/trend.
        $recent_course_snaps = array_reverse(
            array_values($DB->get_records('local_mychatbot_course_snapshots', ['courseid' => $courseid], 'timecreated DESC', '*', 0, 6))
        );
        $snapshot_history = [];
        $previous_snapshot = null;
        $latest_snap_time = 0;
        foreach ($recent_course_snaps as $snap) {
            $point = [
                'mean_grade' => (float)$snap->mean_grade,
                'median_grade' => (float)$snap->median_grade,
                'avg_completion' => (float)$snap->avg_completion,
                'high_risk_count' => (int)$snap->high_risk_count,
                'total_students' => (int)$snap->total_students,
                'timecreated' => (int)$snap->timecreated,
            ];
            $snapshot_history[] = $point;
            $latest_snap_time = max($latest_snap_time, (int)$snap->timecreated);
            if ((int)$snap->timecreated < ($now - 43200)) {
                $previous_snapshot = $point;
            }
        }
        if ($previous_snapshot === null && count($snapshot_history) >= 2) {
            $previous_snapshot = $snapshot_history[count($snapshot_history) - 2];
        }

        // Snapshot gần nhất (cũ hơn 12h nếu có) của từng học viên.
        $prev_student_risk = [];
        $stu_snaps = $DB->get_records('local_mychatbot_student_snapshots', ['courseid' => $courseid], 'timecreated DESC');
        foreach ($stu_snaps as $ss) {
            $uid = (int)$ss->userid;
            if (!isset($prev_student_risk[$uid]) && (int)$ss->timecreated < ($now - 43200)) {
                $prev_student_risk[$uid] = (int)$ss->risk_score;
            }
        }

        // 7. Tính phân bố điểm & dựng payload chi tiết từng học viên.
        $stats = [
            'total_students' => $student_count,
            'good' => 0,
            'average' => 0,
            'poor' => 0,
            'no_grade' => 0,
            'good_percent' => 0.0,
            'average_percent' => 0.0,
            'poor_percent' => 0.0,
        ];
        $graded_students = [];
        $students_payload = [];

        foreach ($students_map as $uid => $stu) {
            $grade_pct = $grades_by_user[$uid] ?? null;

            if ($grade_pct === null) {
                $stats['poor']++;
                $stats['no_grade']++;
            } elseif ($grade_pct >= 80.0) {
                $stats['good']++;
            } elseif ($grade_pct >= 40.0) {
                $stats['average']++;
            } else {
                $stats['poor']++;
            }

            if ($grade_pct !== null) {
                $graded_students[] = [
                    'id' => $uid,
                    'fullname' => $stu->fullname,
                    'course_completion_percentage' => $grade_pct,
                ];
            }

            if ($completion_tracking_enabled) {
                $comp_pct = $completion_by_user[$uid] ?? 0.0;
            } else {
                $comp_pct = ($total_activities > 0)
                    ? round(($student_participated[$uid] / $total_activities) * 100.0, 1)
                    : 0.0;
            }

            $never_accessed = !isset($lastaccess_by_user[$uid]);
            $days_inactive = $never_accessed
                ? 30
                : max(0, (int)floor(($now - $lastaccess_by_user[$uid]) / 86400));

            $chrono = $student_chronological_scores[$uid];
            usort($chrono, function($a, $b) {
                return $a['ts'] <=> $b['ts'];
            });
            $recent_points = array_map(function($item) {
                return $item['pct'];
            }, $chrono);

            $students_payload[] = [
                'user_id' => $uid,
                'fullname' => $stu->fullname,
                'grade_percent' => $grade_pct,
                'completion_percent' => $comp_pct,
                'days_inactive' => $days_inactive,
                'never_accessed' => $never_accessed,
                'missed_count' => $student_missed[$uid],
                'late_count' => $student_late[$uid],
                'total_activities' => $total_activities,
                'recent_grade_points' => $recent_points,
                'previous_risk_score' => $prev_student_risk[$uid] ?? null,
            ];
        }

        if ($stats['total_students'] > 0) {
            $stats['good_percent'] = round(($stats['good'] / $stats['total_students']) * 100, 1);
            $stats['average_percent'] = round(($stats['average'] / $stats['total_students']) * 100, 1);
            $stats['poor_percent'] = round(($stats['poor'] / $stats['total_students']) * 100, 1);
        }

        usort($graded_students, function($a, $b) {
            return $b['course_completion_percentage'] <=> $a['course_completion_percentage'];
        });
        $top_students = array_slice(array_filter($graded_students, function($s) {
            return $s['course_completion_percentage'] >= 80;
        }), 0, 5);
        $bottom_students = array_reverse(array_slice(array_filter($graded_students, function($s) {
            return $s['course_completion_percentage'] < 40;
        }), -5, 5));

        $course_record = $DB->get_record('course', ['id' => $courseid], 'fullname', MUST_EXIST);
        $payload = [
            'course_name' => $course_record->fullname,
            'statistics' => $stats,
            'top_performing' => array_map(function($s) {
                return ['fullname' => $s['fullname'], 'course_completion_percentage' => $s['course_completion_percentage']];
            }, $top_students),
            'at_risk' => array_map(function($s) {
                return ['fullname' => $s['fullname'], 'course_completion_percentage' => $s['course_completion_percentage']];
            }, $bottom_students),
            'students' => $students_payload,
            'activities' => $activities_payload,
            'completion_tracking_enabled' => $completion_tracking_enabled,
            'previous_snapshot' => $previous_snapshot,
            'snapshot_history' => $snapshot_history,
        ];

        // 8. Gọi FastAPI /analyze/course.
        $json_payload = json_encode($payload, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
        if ($json_payload === false || $json_payload === '') {
            throw new \moodle_exception('JSON Encode Error: ' . json_last_error_msg());
        }

        $fastapi_url = rtrim($base_url, '/') . '/analyze/course';
        $ch = \curl_init();
        \curl_setopt($ch, CURLOPT_URL, $fastapi_url);
        \curl_setopt($ch, CURLOPT_RETURNTRANSFER, 1);
        \curl_setopt($ch, CURLOPT_POST, 1);
        \curl_setopt($ch, CURLOPT_POSTFIELDS, $json_payload);
        \curl_setopt($ch, CURLOPT_HTTPHEADER, [
            'Content-Type: application/json; charset=utf-8',
            'Content-Length: ' . strlen($json_payload),
            'Expect:',
        ]);
        \curl_setopt($ch, CURLOPT_TIMEOUT, 45);

        $raw_response = \curl_exec($ch);
        $httpcode = \curl_getinfo($ch, CURLINFO_HTTP_CODE);
        $curl_error = \curl_error($ch);
        \curl_close($ch);

        if ($curl_error) {
            throw new \moodle_exception('cURL Error: ' . $curl_error);
        }
        if ($httpcode >= 400) {
            throw new \moodle_exception('API Error: ' . $httpcode . ' - ' . $raw_response);
        }

        $res_obj = json_decode($raw_response);
        $bot_response = $res_obj->response ?? 'Phân tích hoàn tất, nhưng không có nội dung phản hồi từ AI.';
        $kpis = isset($res_obj->kpis) ? (array)$res_obj->kpis : [
            'total_students' => $stats['total_students'],
            'mean_grade' => 0.0,
            'median_grade' => 0.0,
            'std_dev' => 0.0,
            'pass_rate' => 0.0,
            'avg_completion' => 0.0,
            'inactive_7d_count' => 0,
            'no_grade_count' => $stats['no_grade'],
            'high_risk_count' => 0,
            'mean_grade_delta' => null,
            'avg_completion_delta' => null,
            'high_risk_delta' => null,
        ];
        $bottlenecks = isset($res_obj->bottlenecks) ? array_map(function($b) {
            return (array)$b;
        }, $res_obj->bottlenecks) : [];
        $risk_students = isset($res_obj->risk_students) ? array_map(function($r) {
            $arr = (array)$r;
            $arr['risk_reasons'] = isset($arr['risk_reasons']) ? array_values((array)$arr['risk_reasons']) : [];
            return $arr;
        }, $res_obj->risk_students) : [];
        $recommended_docs = isset($res_obj->recommended_docs) ? array_map(function($d) {
            return (array)$d;
        }, $res_obj->recommended_docs) : [];

        // 9. Lưu snapshot định kỳ (tối đa 1 lần / 12 giờ) để tránh spam DB khi bấm refresh liên tục.
        if (!empty($students_payload) && ($latest_snap_time === 0 || ($now - $latest_snap_time) >= 43200)) {
            $csnap = new \stdClass();
            $csnap->courseid = $courseid;
            $csnap->mean_grade = (float)($kpis['mean_grade'] ?? 0.0);
            $csnap->median_grade = (float)($kpis['median_grade'] ?? 0.0);
            $csnap->avg_completion = (float)($kpis['avg_completion'] ?? 0.0);
            $csnap->high_risk_count = (int)($kpis['high_risk_count'] ?? 0);
            $csnap->total_students = (int)($kpis['total_students'] ?? $student_count);
            $csnap->timecreated = $now;
            $DB->insert_record('local_mychatbot_course_snapshots', $csnap);

            foreach ($risk_students as $rs) {
                $ssnap = new \stdClass();
                $ssnap->courseid = $courseid;
                $ssnap->userid = (int)$rs['user_id'];
                $ssnap->grade_percent = isset($rs['grade_percent']) ? $rs['grade_percent'] : null;
                $ssnap->completion_percent = (float)($rs['completion_percent'] ?? 0.0);
                $ssnap->risk_score = (int)($rs['risk_score'] ?? 0);
                $ssnap->risk_tier = (string)($rs['risk_tier'] ?? 'low');
                $ssnap->timecreated = $now;
                $DB->insert_record('local_mychatbot_student_snapshots', $ssnap);
            }

            $snapshot_history[] = [
                'mean_grade' => (float)$csnap->mean_grade,
                'median_grade' => (float)$csnap->median_grade,
                'avg_completion' => (float)$csnap->avg_completion,
                'high_risk_count' => (int)$csnap->high_risk_count,
                'total_students' => (int)$csnap->total_students,
                'timecreated' => $now,
            ];
            if (count($snapshot_history) > 6) {
                $snapshot_history = array_slice($snapshot_history, -6);
            }
        }

        $top_names_str = empty($top_students) ? "Không có học viên nào" : implode("", array_map(function($s) use ($courseid) {
            return "<div class='student-detail-link' data-userid='{$s['id']}' data-courseid='{$courseid}' title='Click để xem chi tiết'>• " .
                s($s['fullname']) . " ({$s['course_completion_percentage']}%)</div>";
        }, $top_students));

        $bottom_names_str = empty($bottom_students) ? "Không có học viên nào" : implode("", array_map(function($s) use ($courseid) {
            return "<div class='student-detail-link' data-userid='{$s['id']}' data-courseid='{$courseid}' title='Click để xem chi tiết'>• " .
                s($s['fullname']) . " ({$s['course_completion_percentage']}%)</div>";
        }, $bottom_students));

        return [
            'response' => $bot_response,
            'courseid' => $courseid,
            'coursename' => $course_record->fullname,
            'chartdata' => [
                'good_percent' => $stats['good_percent'] ?? 0,
                'average_percent' => $stats['average_percent'] ?? 0,
                'poor_percent' => $stats['poor_percent'] ?? 0,
                'top_names' => $top_names_str,
                'bottom_names' => $bottom_names_str,
            ],
            'kpis' => $kpis,
            'bottlenecks' => $bottlenecks,
            'risk_students' => $risk_students,
            'recommended_docs' => $recommended_docs,
            'trend_history' => $snapshot_history,
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'response' => new external_value(PARAM_RAW, 'Nhận xét HTML từ FastAPI'),
            'courseid' => new external_value(PARAM_INT, 'ID khóa học'),
            'coursename' => new external_value(PARAM_RAW, 'Tên khóa học'),
            'chartdata' => new external_single_structure([
                'good_percent' => new external_value(PARAM_FLOAT, 'Tỷ lệ % giỏi (>= 80%)'),
                'average_percent' => new external_value(PARAM_FLOAT, 'Tỷ lệ % trung bình (40% - 79%)'),
                'poor_percent' => new external_value(PARAM_FLOAT, 'Tỷ lệ % yếu (< 40% hoặc chưa có điểm)'),
                'top_names' => new external_value(PARAM_RAW, 'HTML danh sách học viên giỏi'),
                'bottom_names' => new external_value(PARAM_RAW, 'HTML danh sách học viên yếu'),
            ]),
            'kpis' => new external_single_structure([
                'total_students' => new external_value(PARAM_INT, 'Tổng số học viên'),
                'mean_grade' => new external_value(PARAM_FLOAT, 'Điểm trung bình lớp'),
                'median_grade' => new external_value(PARAM_FLOAT, 'Trung vị điểm'),
                'std_dev' => new external_value(PARAM_FLOAT, 'Độ lệch chuẩn điểm'),
                'pass_rate' => new external_value(PARAM_FLOAT, 'Tỷ lệ đạt >= 50%'),
                'avg_completion' => new external_value(PARAM_FLOAT, 'Tỷ lệ hoàn thành TB'),
                'inactive_7d_count' => new external_value(PARAM_INT, 'Số HV không truy cập >= 7 ngày'),
                'no_grade_count' => new external_value(PARAM_INT, 'Số HV chưa có điểm'),
                'high_risk_count' => new external_value(PARAM_INT, 'Số HV nguy cơ cao'),
                'mean_grade_delta' => new external_value(PARAM_FLOAT, 'Chênh lệch điểm TB', VALUE_REQUIRED, null, NULL_ALLOWED),
                'avg_completion_delta' => new external_value(PARAM_FLOAT, 'Chênh lệch hoàn thành', VALUE_REQUIRED, null, NULL_ALLOWED),
                'high_risk_delta' => new external_value(PARAM_INT, 'Chênh lệch số HV nguy cơ cao', VALUE_REQUIRED, null, NULL_ALLOWED),
            ]),
            'bottlenecks' => new external_multiple_structure(
                new external_single_structure([
                    'name' => new external_value(PARAM_RAW, 'Tên hoạt động'),
                    'activity_type' => new external_value(PARAM_RAW, 'quiz hoặc assign'),
                    'course_module_id' => new external_value(PARAM_INT, 'CMID'),
                    'avg_percent' => new external_value(PARAM_FLOAT, 'Điểm TB (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                    'submission_rate' => new external_value(PARAM_FLOAT, 'Tỷ lệ tham gia/nộp (%)'),
                    'pass_rate' => new external_value(PARAM_FLOAT, 'Tỷ lệ đạt (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                    'missed_count' => new external_value(PARAM_INT, 'Số HV bỏ lỡ'),
                    'late_count' => new external_value(PARAM_INT, 'Số HV nộp trễ'),
                    'reason' => new external_value(PARAM_RAW, 'Lý do gây nghẽn'),
                ])
            ),
            'risk_students' => new external_multiple_structure(
                new external_single_structure([
                    'user_id' => new external_value(PARAM_INT, 'User ID'),
                    'fullname' => new external_value(PARAM_RAW, 'Họ tên học viên'),
                    'grade_percent' => new external_value(PARAM_FLOAT, 'Điểm (%)', VALUE_REQUIRED, null, NULL_ALLOWED),
                    'completion_percent' => new external_value(PARAM_FLOAT, 'Hoàn thành (%)'),
                    'days_inactive' => new external_value(PARAM_INT, 'Số ngày không truy cập'),
                    'never_accessed' => new external_value(PARAM_BOOL, 'Chưa từng truy cập'),
                    'risk_score' => new external_value(PARAM_INT, 'Điểm rủi ro 0-100'),
                    'risk_tier' => new external_value(PARAM_RAW, 'high | medium | low'),
                    'ml_probability' => new external_value(PARAM_FLOAT, 'Xác suất ML'),
                    'risk_reasons' => new external_multiple_structure(new external_value(PARAM_RAW, 'Lý do rủi ro')),
                    'risk_delta' => new external_value(PARAM_INT, 'Thay đổi rủi ro', VALUE_REQUIRED, null, NULL_ALLOWED),
                ])
            ),
            'recommended_docs' => new external_multiple_structure(
                new external_single_structure([
                    'filename' => new external_value(PARAM_RAW, 'Tên file'),
                    'fileurl' => new external_value(PARAM_RAW, 'URL tải file'),
                    'pagenumber' => new external_value(PARAM_INT, 'Số trang'),
                    'topic' => new external_value(PARAM_RAW, 'Chủ đề khớp'),
                ])
            ),
            'trend_history' => new external_multiple_structure(
                new external_single_structure([
                    'mean_grade' => new external_value(PARAM_FLOAT, 'Điểm TB'),
                    'median_grade' => new external_value(PARAM_FLOAT, 'Trung vị'),
                    'avg_completion' => new external_value(PARAM_FLOAT, 'Hoàn thành TB'),
                    'high_risk_count' => new external_value(PARAM_INT, 'Số HV nguy cơ cao'),
                    'total_students' => new external_value(PARAM_INT, 'Tổng học viên'),
                    'timecreated' => new external_value(PARAM_INT, 'Unix timestamp'),
                ])
            ),
        ]);
    }
}
