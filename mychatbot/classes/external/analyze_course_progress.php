<?php
namespace local_mychatbot\external;

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;
use local_mychatbot\analytics_helper;

class analyze_course_progress extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([
            'courseid' => new external_value(PARAM_INT, 'ID của khóa học được chọn')
        ]);
    }

    /**
     * Truy vấn đa tín hiệu học tập có nhận thức thời gian (Time-Aware / As-Of-Now),
     * đọc/ghi snapshot lịch sử và gọi FastAPI phân tích.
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
        $course_record = $DB->get_record('course', ['id' => $courseid], 'id, fullname, startdate, enddate', MUST_EXIST);
        $course_startdate = (int)$course_record->startdate;
        $course_enddate = (int)$course_record->enddate;

        // 1. Lấy danh sách học viên active & mốc ghi danh (loại trừ giảng viên/quản lý).
        $students_map = analytics_helper::get_active_students($context);
        $student_ids = array_keys($students_map);
        $student_count = count($students_map);
        $enrol_times = analytics_helper::get_student_enrol_times($courseid, $student_ids);

        // 2. Lấy điểm sổ điểm tổng kết khóa học (dùng làm fallback khi khóa học không có quiz/assign có điểm).
        $grade_sql = "SELECT gg.userid, gg.finalgrade, gi.grademax
                        FROM {grade_grades} gg
                        JOIN {grade_items} gi ON gi.id = gg.itemid
                       WHERE gi.courseid = :courseid
                         AND gi.itemtype = 'course'";
        $grade_records = $DB->get_records_sql($grade_sql, ['courseid' => $courseid]);
        $course_gradebook_by_user = [];
        foreach ($grade_records as $rec) {
            if (!is_null($rec->finalgrade) && (float)$rec->grademax > 0) {
                $course_gradebook_by_user[(int)$rec->userid] = round(((float)$rec->finalgrade / (float)$rec->grademax) * 100.0, 2);
            }
        }

        // 3. Lấy lần truy cập khóa học gần nhất ({user_lastaccess}).
        $lastaccess_records = $DB->get_records('user_lastaccess', ['courseid' => $courseid], '', 'userid, timeaccess');
        $lastaccess_by_user = [];
        foreach ($lastaccess_records as $rec) {
            $lastaccess_by_user[(int)$rec->userid] = (int)$rec->timeaccess;
        }

        // 4. Thu thập thống kê từng Quiz & Assignment theo vòng đời thời gian (Time-Aware).
        $activities_payload = [];
        $activity_time_by_cmid = [];
        $scope_counts = [
            'closed' => 0,
            'open' => 0,
            'due_soon' => 0,
            'upcoming' => 0,
            'no_deadline' => 0,
        ];
        $has_any_graded_activity_def = false;
        $total_activities = 0;

        $student_missed = array_fill_keys($student_ids, 0);
        $student_late = array_fill_keys($student_ids, 0);
        $student_due_activities = array_fill_keys($student_ids, 0);
        $student_completed_due = array_fill_keys($student_ids, 0);
        $student_participated_all = array_fill_keys($student_ids, 0);
        $student_graded_count = array_fill_keys($student_ids, 0);
        $student_submitted_ungraded = array_fill_keys($student_ids, 0);
        $student_earned_points = array_fill_keys($student_ids, 0.0);
        $student_max_points = array_fill_keys($student_ids, 0.0);
        $student_chronological_scores = array_fill_keys($student_ids, []);

        // 4a. Quizzes
        $quiz_sql = "SELECT q.id, q.name, q.timeopen, q.timeclose, q.sumgrades, q.grade,
                            cm.id AS cmid, cm.completionexpected,
                            cm.availability AS cm_availability,
                            cs.availability AS section_availability
                       FROM {quiz} q
                       JOIN {course_modules} cm ON cm.instance = q.id AND cm.course = q.course
                       JOIN {modules} m ON m.id = cm.module
                  LEFT JOIN {course_sections} cs ON cs.id = cm.section
                      WHERE q.course = :courseid
                        AND m.name = 'quiz'
                        AND cm.visible = 1
                        AND cm.deletioninprogress = 0
                        AND (cs.visible IS NULL OR cs.visible = 1)
                   ORDER BY cm.id ASC";
        $quizzes = $DB->get_records_sql($quiz_sql, ['courseid' => $courseid]);
        $quiz_overrides = analytics_helper::get_user_quiz_overrides(array_keys($quizzes));

        foreach ($quizzes as $q) {
            $total_activities++;
            $max_grade = ((float)$q->grade > 0) ? (float)$q->grade : (float)$q->sumgrades;
            if ($max_grade > 0) {
                $has_any_graded_activity_def = true;
            }

            $avail_from = max(
                analytics_helper::extract_availability_from_date($q->cm_availability ?? null),
                analytics_helper::extract_availability_from_date($q->section_availability ?? null)
            );
            $base_time = analytics_helper::classify_activity_time_status(
                $now,
                (int)$q->timeopen,
                (int)$q->timeclose,
                (int)$q->completionexpected,
                $avail_from
            );
            $scope_counts[$base_time['time_status']]++;
            $activity_time_by_cmid[(int)$q->cmid] = $base_time;

            $q_grades = $DB->get_records('quiz_grades', ['quiz' => $q->id], '', 'userid, grade');
            $att_sql = "SELECT userid,
                               MAX(CASE WHEN state = 'finished' THEN 1 ELSE 0 END) AS has_finished,
                               MAX(CASE WHEN state = 'finished' THEN timefinish ELSE 0 END) AS last_finish
                          FROM {quiz_attempts}
                         WHERE quiz = :quizid
                           AND preview = 0
                      GROUP BY userid";
            $q_attempts = $DB->get_records_sql($att_sql, ['quizid' => $q->id]);

            $q_percents = [];
            $submitted_or_attempted = 0;
            $eligible_students = 0;
            $missed = 0;
            $late = 0;
            $passed = 0;

            foreach ($students_map as $uid => $unused) {
                $ov = $quiz_overrides[(int)$q->id][$uid] ?? null;
                if ($ov !== null) {
                    $u_open = !is_null($ov->timeopen) ? (int)$ov->timeopen : (int)$q->timeopen;
                    $u_close = !is_null($ov->timeclose) ? (int)$ov->timeclose : (int)$q->timeclose;
                    $u_time = analytics_helper::classify_activity_time_status(
                        $now,
                        $u_open,
                        $u_close,
                        (int)$q->completionexpected,
                        $avail_from
                    );
                } else {
                    $u_time = $base_time;
                }

                $u_status = $u_time['time_status'];
                $u_due = $u_time['effective_due'];
                $is_closed = ($u_status === 'closed');
                $enrol_ts = $enrol_times[$uid] ?? 0;
                $enrolled_after_due = ($is_closed && $u_due > 0 && $enrol_ts > $u_due);

                $att = $q_attempts[$uid] ?? null;
                $has_finished = $att && ((int)$att->has_finished === 1);
                $g_rec = $q_grades[$uid] ?? null;
                $has_grade_val = ($g_rec && !is_null($g_rec->grade));

                if ($has_finished || $has_grade_val) {
                    $eligible_students++;
                    $submitted_or_attempted++;
                    $student_participated_all[$uid]++;
                    if ($is_closed) {
                        $student_due_activities[$uid]++;
                        $student_completed_due[$uid]++;
                    }

                    if ($has_finished && $u_due > 0 && (int)$att->last_finish > $u_due) {
                        $late++;
                        $student_late[$uid]++;
                    }

                    if ($has_grade_val && $max_grade > 0) {
                        $earned = max(0.0, (float)$g_rec->grade);
                        $pct = round(($earned / $max_grade) * 100.0, 2);
                        $q_percents[] = $pct;
                        if ($pct >= 50.0) {
                            $passed++;
                        }
                        $student_graded_count[$uid]++;
                        $student_earned_points[$uid] += $earned;
                        $student_max_points[$uid] += $max_grade;
                        $student_chronological_scores[$uid][] = [
                            'ts' => ($att && (int)$att->last_finish > 0) ? (int)$att->last_finish : $u_due,
                            'pct' => $pct,
                        ];
                    } elseif ($has_finished && $max_grade > 0) {
                        // Quiz có câu tự luận đang chờ chấm điểm tay
                        $student_submitted_ungraded[$uid]++;
                    }
                } elseif ($is_closed && !$enrolled_after_due) {
                    $eligible_students++;
                    $student_due_activities[$uid]++;
                    $missed++;
                    $student_missed[$uid]++;
                    if ($max_grade > 0) {
                        $student_max_points[$uid] += $max_grade;
                    }
                } elseif (!$is_closed) {
                    $eligible_students++;
                }
            }

            $activities_payload[] = [
                'name' => $q->name,
                'activity_type' => 'quiz',
                'course_module_id' => (int)$q->cmid,
                'time_status' => $base_time['time_status'],
                'open_time' => ($base_time['effective_open'] > 0) ? $base_time['effective_open'] : null,
                'due_time' => ($base_time['effective_due'] > 0) ? $base_time['effective_due'] : null,
                'avg_percent' => !empty($q_percents) ? round(array_sum($q_percents) / count($q_percents), 1) : null,
                'submission_rate' => ($eligible_students > 0) ? round(($submitted_or_attempted / $eligible_students) * 100.0, 1) : 0.0,
                'pass_rate' => !empty($q_percents) ? round(($passed / count($q_percents)) * 100.0, 1) : null,
                'missed_count' => $missed,
                'late_count' => $late,
                'graded_count' => count($q_percents),
                'eligible_students_count' => $eligible_students,
            ];
        }

        // 4b. Assignments
        $assign_sql = "SELECT a.id, a.name, a.allowsubmissionsfromdate, a.duedate, a.cutoffdate, a.grade,
                              cm.id AS cmid, cm.completionexpected,
                              cm.availability AS cm_availability,
                              cs.availability AS section_availability
                         FROM {assign} a
                         JOIN {course_modules} cm ON cm.instance = a.id AND cm.course = a.course
                         JOIN {modules} m ON m.id = cm.module
                    LEFT JOIN {course_sections} cs ON cs.id = cm.section
                        WHERE a.course = :courseid
                          AND m.name = 'assign'
                          AND cm.visible = 1
                          AND cm.deletioninprogress = 0
                          AND (cs.visible IS NULL OR cs.visible = 1)
                     ORDER BY cm.id ASC";
        $assignments = $DB->get_records_sql($assign_sql, ['courseid' => $courseid]);
        $assign_overrides = analytics_helper::get_user_assign_overrides(array_keys($assignments));

        foreach ($assignments as $a) {
            $total_activities++;
            $max_grade = (float)$a->grade;
            if ($max_grade > 0) {
                $has_any_graded_activity_def = true;
            }

            $avail_from = max(
                analytics_helper::extract_availability_from_date($a->cm_availability ?? null),
                analytics_helper::extract_availability_from_date($a->section_availability ?? null)
            );
            $base_time = analytics_helper::classify_activity_time_status(
                $now,
                (int)$a->allowsubmissionsfromdate,
                (int)$a->duedate,
                (int)$a->completionexpected,
                $avail_from
            );
            $scope_counts[$base_time['time_status']]++;
            $activity_time_by_cmid[(int)$a->cmid] = $base_time;

            $a_grade_rows = $DB->get_records(
                'assign_grades',
                ['assignment' => $a->id],
                'attemptnumber ASC, id ASC',
                'id, userid, grade'
            );
            $a_grades = [];
            foreach ($a_grade_rows as $gr) {
                $a_grades[(int)$gr->userid] = $gr;
            }
            $a_subs = $DB->get_records('assign_submission', ['assignment' => $a->id, 'latest' => 1], '', 'userid, status, timemodified');

            $a_percents = [];
            $submitted = 0;
            $eligible_students = 0;
            $missed = 0;
            $late = 0;
            $passed = 0;

            foreach ($students_map as $uid => $unused) {
                $ov = $assign_overrides[(int)$a->id][$uid] ?? null;
                if ($ov !== null) {
                    $u_open = !is_null($ov->allowsubmissionsfromdate) ? (int)$ov->allowsubmissionsfromdate : (int)$a->allowsubmissionsfromdate;
                    $u_due_raw = !is_null($ov->duedate) ? (int)$ov->duedate : (int)$a->duedate;
                    $u_time = analytics_helper::classify_activity_time_status(
                        $now,
                        $u_open,
                        $u_due_raw,
                        (int)$a->completionexpected,
                        $avail_from
                    );
                } else {
                    $u_time = $base_time;
                }

                $u_status = $u_time['time_status'];
                $u_due = $u_time['effective_due'];
                $is_closed = ($u_status === 'closed');
                $enrol_ts = $enrol_times[$uid] ?? 0;
                $enrolled_after_due = ($is_closed && $u_due > 0 && $enrol_ts > $u_due);

                $sub = $a_subs[$uid] ?? null;
                $is_submitted = $sub && ($sub->status === 'submitted');
                $g_rec = $a_grades[$uid] ?? null;
                $has_valid_grade = ($g_rec && !is_null($g_rec->grade) && (float)$g_rec->grade >= 0);

                if ($is_submitted || $has_valid_grade) {
                    $eligible_students++;
                    $submitted++;
                    $student_participated_all[$uid]++;
                    if ($is_closed) {
                        $student_due_activities[$uid]++;
                        $student_completed_due[$uid]++;
                    }

                    if ($is_submitted && $u_due > 0 && (int)$sub->timemodified > $u_due) {
                        $late++;
                        $student_late[$uid]++;
                    }

                    if ($has_valid_grade && $max_grade > 0) {
                        $earned = max(0.0, (float)$g_rec->grade);
                        $pct = round(($earned / $max_grade) * 100.0, 2);
                        $a_percents[] = $pct;
                        if ($pct >= 50.0) {
                            $passed++;
                        }
                        $student_graded_count[$uid]++;
                        $student_earned_points[$uid] += $earned;
                        $student_max_points[$uid] += $max_grade;
                        $student_chronological_scores[$uid][] = [
                            'ts' => ($sub && (int)$sub->timemodified > 0) ? (int)$sub->timemodified : $u_due,
                            'pct' => $pct,
                        ];
                    } elseif ($is_submitted && $max_grade > 0) {
                        // Đã nộp bài nhưng giảng viên chưa chấm -> KHÔNG tính 0 điểm
                        $student_submitted_ungraded[$uid]++;
                    }
                } elseif ($is_closed && !$enrolled_after_due) {
                    $eligible_students++;
                    $student_due_activities[$uid]++;
                    $missed++;
                    $student_missed[$uid]++;
                    if ($max_grade > 0) {
                        $student_max_points[$uid] += $max_grade;
                    }
                } elseif (!$is_closed) {
                    $eligible_students++;
                }
            }

            $activities_payload[] = [
                'name' => $a->name,
                'activity_type' => 'assign',
                'course_module_id' => (int)$a->cmid,
                'time_status' => $base_time['time_status'],
                'open_time' => ($base_time['effective_open'] > 0) ? $base_time['effective_open'] : null,
                'due_time' => ($base_time['effective_due'] > 0) ? $base_time['effective_due'] : null,
                'avg_percent' => !empty($a_percents) ? round(array_sum($a_percents) / count($a_percents), 1) : null,
                'submission_rate' => ($eligible_students > 0) ? round(($submitted / $eligible_students) * 100.0, 1) : 0.0,
                'pass_rate' => !empty($a_percents) ? round(($passed / count($a_percents)) * 100.0, 1) : null,
                'missed_count' => $missed,
                'late_count' => $late,
                'graded_count' => count($a_percents),
                'eligible_students_count' => $eligible_students,
            ];
        }

        // 5. Tỷ lệ hoàn thành học liệu có nhận thức thời gian (Due-Scoped + Cohort-Active Undated Modules).
        $comp_info = analytics_helper::compute_time_aware_completion(
            $courseid,
            $students_map,
            $now,
            $activity_time_by_cmid,
            $enrol_times
        );
        $completion_tracking_enabled = $comp_info['enabled'];
        $self_paced_median = analytics_helper::compute_median(array_values($student_participated_all));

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

        // 7. Tính phân bố điểm (TÁCH BIỆT no_grade khỏi poor) & dựng payload chi tiết từng học viên.
        $stats = [
            'total_students' => $student_count,
            'good' => 0,
            'average' => 0,
            'poor' => 0,
            'no_grade' => 0,
            'good_percent' => 0.0,
            'average_percent' => 0.0,
            'poor_percent' => 0.0,
            'no_grade_percent' => 0.0,
        ];
        $graded_students = [];
        $students_payload = [];
        $any_completion_baseline = false;

        foreach ($students_map as $uid => $stu) {
            if ($student_max_points[$uid] > 0.0) {
                $grade_pct = round(($student_earned_points[$uid] / $student_max_points[$uid]) * 100.0, 2);
            } elseif (!$has_any_graded_activity_def && isset($course_gradebook_by_user[$uid])) {
                $grade_pct = $course_gradebook_by_user[$uid];
            } else {
                $grade_pct = null;
            }

            if ($grade_pct === null) {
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
                $comp_pct = $comp_info['completion_by_user'][$uid] ?? 0.0;
                $overall_comp_pct = $comp_info['overall_completion_by_user'][$uid] ?? 0.0;
                $has_comp_baseline = $comp_info['has_baseline_by_user'][$uid] ?? false;
            } else {
                $overall_comp_pct = ($total_activities > 0)
                    ? min(100.0, round(($student_participated_all[$uid] / $total_activities) * 100.0, 1))
                    : 0.0;
                if ($student_due_activities[$uid] > 0) {
                    $comp_pct = min(
                        100.0,
                        round(($student_completed_due[$uid] / $student_due_activities[$uid]) * 100.0, 1)
                    );
                    $has_comp_baseline = true;
                } elseif ($scope_counts['no_deadline'] > 0 && $self_paced_median >= 1.0) {
                    $comp_pct = min(
                        100.0,
                        round(($student_participated_all[$uid] / $self_paced_median) * 100.0, 1)
                    );
                    $has_comp_baseline = true;
                } else {
                    $comp_pct = 0.0;
                    $has_comp_baseline = false;
                }
            }

            if ($has_comp_baseline) {
                $any_completion_baseline = true;
            }

            $inactivity = analytics_helper::compute_inactivity(
                $now,
                $lastaccess_by_user[$uid] ?? null,
                $course_startdate,
                $enrol_times[$uid] ?? 0
            );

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
                'overall_completion_percent' => $overall_comp_pct,
                'has_completion_baseline' => $has_comp_baseline,
                'days_inactive' => $inactivity['days_inactive'],
                'never_accessed' => $inactivity['never_accessed'],
                'in_grace_period' => $inactivity['in_grace_period'],
                'missed_count' => $student_missed[$uid],
                'late_count' => $student_late[$uid],
                'total_activities' => $total_activities,
                'due_activities' => $student_due_activities[$uid],
                'graded_activities_count' => $student_graded_count[$uid],
                'submitted_ungraded_count' => $student_submitted_ungraded[$uid],
                'recent_grade_points' => $recent_points,
                'previous_risk_score' => $prev_student_risk[$uid] ?? null,
            ];
        }

        if ($stats['total_students'] > 0) {
            $stats['good_percent'] = round(($stats['good'] / $stats['total_students']) * 100, 1);
            $stats['average_percent'] = round(($stats['average'] / $stats['total_students']) * 100, 1);
            $stats['poor_percent'] = round(($stats['poor'] / $stats['total_students']) * 100, 1);
            $stats['no_grade_percent'] = round(($stats['no_grade'] / $stats['total_students']) * 100, 1);
        }

        $has_graded_data = !empty($graded_students);
        $evaluation_scope = analytics_helper::build_evaluation_scope(
            $now,
            $course_startdate,
            $course_enddate,
            $scope_counts,
            $has_graded_data,
            $any_completion_baseline
        );

        usort($graded_students, function($a, $b) {
            return $b['course_completion_percentage'] <=> $a['course_completion_percentage'];
        });
        $top_students = array_slice(array_filter($graded_students, function($s) {
            return $s['course_completion_percentage'] >= 80;
        }), 0, 5);
        $bottom_students = array_reverse(array_slice(array_filter($graded_students, function($s) {
            return $s['course_completion_percentage'] < 40;
        }), -5, 5));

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
            'evaluation_scope' => $evaluation_scope,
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
        $raw_kpis = isset($res_obj->kpis) ? (array)$res_obj->kpis : [];
        $kpis = [
            'total_students' => (int)($raw_kpis['total_students'] ?? $stats['total_students']),
            'mean_grade' => (float)($raw_kpis['mean_grade'] ?? 0.0),
            'median_grade' => (float)($raw_kpis['median_grade'] ?? 0.0),
            'std_dev' => (float)($raw_kpis['std_dev'] ?? 0.0),
            'pass_rate' => (float)($raw_kpis['pass_rate'] ?? 0.0),
            'avg_completion' => (float)($raw_kpis['avg_completion'] ?? 0.0),
            'inactive_7d_count' => (int)($raw_kpis['inactive_7d_count'] ?? 0),
            'no_grade_count' => (int)($raw_kpis['no_grade_count'] ?? $stats['no_grade']),
            'high_risk_count' => (int)($raw_kpis['high_risk_count'] ?? 0),
            'due_activities' => (int)($raw_kpis['due_activities'] ?? $scope_counts['closed']),
            'total_activities' => (int)($raw_kpis['total_activities'] ?? $total_activities),
            'has_graded_data' => (bool)($raw_kpis['has_graded_data'] ?? $has_graded_data),
            'has_completion_baseline' => (bool)($raw_kpis['has_completion_baseline'] ?? $any_completion_baseline),
            'mean_grade_delta' => array_key_exists('mean_grade_delta', $raw_kpis) ? $raw_kpis['mean_grade_delta'] : null,
            'avg_completion_delta' => array_key_exists('avg_completion_delta', $raw_kpis) ? $raw_kpis['avg_completion_delta'] : null,
            'high_risk_delta' => array_key_exists('high_risk_delta', $raw_kpis) ? $raw_kpis['high_risk_delta'] : null,
        ];

        $bottlenecks = isset($res_obj->bottlenecks) ? array_map(function($b) {
            $arr = (array)$b;
            $arr['time_status'] = (string)($arr['time_status'] ?? 'closed');
            return $arr;
        }, $res_obj->bottlenecks) : [];

        $risk_students = isset($res_obj->risk_students) ? array_map(function($r) {
            $arr = (array)$r;
            $arr['risk_reasons'] = isset($arr['risk_reasons']) ? array_values((array)$arr['risk_reasons']) : [];
            $arr['evaluation_basis'] = (string)($arr['evaluation_basis'] ?? 'full');
            return $arr;
        }, $res_obj->risk_students) : [];

        $recommended_docs = isset($res_obj->recommended_docs) ? array_map(function($d) {
            return (array)$d;
        }, $res_obj->recommended_docs) : [];

        $ret_scope = isset($res_obj->evaluation_scope) ? array_merge($evaluation_scope, (array)$res_obj->evaluation_scope) : $evaluation_scope;

        // 9. Lưu snapshot định kỳ (tối đa 1 lần / 12 giờ) — CHỈ lưu khi đã có bài đến hạn hoặc có dữ liệu điểm để tránh làm nhiễu biểu đồ trend đầu khóa.
        $has_evaluable_course_data = ($scope_counts['closed'] > 0 || $has_graded_data);
        if (!empty($students_payload) && $has_evaluable_course_data && ($latest_snap_time === 0 || ($now - $latest_snap_time) >= 43200)) {
            $csnap = new \stdClass();
            $csnap->courseid = $courseid;
            $csnap->mean_grade = (float)$kpis['mean_grade'];
            $csnap->median_grade = (float)$kpis['median_grade'];
            $csnap->avg_completion = (float)$kpis['avg_completion'];
            $csnap->high_risk_count = (int)$kpis['high_risk_count'];
            $csnap->total_students = (int)$kpis['total_students'];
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
                'good_percent' => $stats['good_percent'],
                'average_percent' => $stats['average_percent'],
                'poor_percent' => $stats['poor_percent'],
                'no_grade_percent' => $stats['no_grade_percent'],
                'top_names' => $top_names_str,
                'bottom_names' => $bottom_names_str,
            ],
            'kpis' => $kpis,
            'bottlenecks' => $bottlenecks,
            'risk_students' => $risk_students,
            'recommended_docs' => $recommended_docs,
            'trend_history' => $snapshot_history,
            'evaluation_scope' => $ret_scope,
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
                'poor_percent' => new external_value(PARAM_FLOAT, 'Tỷ lệ % yếu (< 40% trên bài đã đánh giá)'),
                'no_grade_percent' => new external_value(PARAM_FLOAT, 'Tỷ lệ % học viên chưa có điểm đánh giá'),
                'top_names' => new external_value(PARAM_RAW, 'HTML danh sách học viên giỏi'),
                'bottom_names' => new external_value(PARAM_RAW, 'HTML danh sách học viên yếu'),
            ]),
            'kpis' => new external_single_structure([
                'total_students' => new external_value(PARAM_INT, 'Tổng số học viên'),
                'mean_grade' => new external_value(PARAM_FLOAT, 'Điểm trung bình lớp trên bài đến hạn'),
                'median_grade' => new external_value(PARAM_FLOAT, 'Trung vị điểm'),
                'std_dev' => new external_value(PARAM_FLOAT, 'Độ lệch chuẩn điểm'),
                'pass_rate' => new external_value(PARAM_FLOAT, 'Tỷ lệ đạt >= 50%'),
                'avg_completion' => new external_value(PARAM_FLOAT, 'Tỷ lệ hoàn thành TB theo tiến độ đến hạn'),
                'inactive_7d_count' => new external_value(PARAM_INT, 'Số HV không truy cập >= 7 ngày (ngoài thời gian ân hạn)'),
                'no_grade_count' => new external_value(PARAM_INT, 'Số HV chưa có điểm'),
                'high_risk_count' => new external_value(PARAM_INT, 'Số HV nguy cơ cao'),
                'due_activities' => new external_value(PARAM_INT, 'Số hoạt động đã đến hạn'),
                'total_activities' => new external_value(PARAM_INT, 'Tổng số hoạt động trong khóa'),
                'has_graded_data' => new external_value(PARAM_BOOL, 'Khóa học đã có dữ liệu điểm chấm hay chưa'),
                'has_completion_baseline' => new external_value(PARAM_BOOL, 'Đã có mốc hoàn thành kỳ vọng hay chưa'),
                'mean_grade_delta' => new external_value(PARAM_FLOAT, 'Chênh lệch điểm TB', VALUE_REQUIRED, null, NULL_ALLOWED),
                'avg_completion_delta' => new external_value(PARAM_FLOAT, 'Chênh lệch hoàn thành', VALUE_REQUIRED, null, NULL_ALLOWED),
                'high_risk_delta' => new external_value(PARAM_INT, 'Chênh lệch số HV nguy cơ cao', VALUE_REQUIRED, null, NULL_ALLOWED),
            ]),
            'bottlenecks' => new external_multiple_structure(
                new external_single_structure([
                    'name' => new external_value(PARAM_RAW, 'Tên hoạt động'),
                    'activity_type' => new external_value(PARAM_RAW, 'quiz hoặc assign'),
                    'course_module_id' => new external_value(PARAM_INT, 'CMID'),
                    'time_status' => new external_value(PARAM_RAW, 'closed | open | due_soon | no_deadline'),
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
                    'evaluation_basis' => new external_value(PARAM_RAW, 'full | early_graded | engagement_only'),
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
            'evaluation_scope' => new external_single_structure([
                'evaluated_at' => new external_value(PARAM_INT, 'Thời điểm đánh giá', VALUE_REQUIRED, null, NULL_ALLOWED),
                'course_startdate' => new external_value(PARAM_INT, 'Ngày bắt đầu khóa', VALUE_REQUIRED, null, NULL_ALLOWED),
                'course_enddate' => new external_value(PARAM_INT, 'Ngày kết thúc khóa', VALUE_REQUIRED, null, NULL_ALLOWED),
                'course_elapsed_percent' => new external_value(PARAM_FLOAT, '% thời gian khóa học đã trôi qua', VALUE_REQUIRED, null, NULL_ALLOWED),
                'total_activities' => new external_value(PARAM_INT, 'Tổng số quiz/assign'),
                'due_activities' => new external_value(PARAM_INT, 'Số bài đã đóng/đến hạn'),
                'open_activities' => new external_value(PARAM_INT, 'Số bài đang mở còn nhiều thời gian'),
                'due_soon_activities' => new external_value(PARAM_INT, 'Số bài sắp hết hạn'),
                'upcoming_activities' => new external_value(PARAM_INT, 'Số bài chưa mở'),
                'no_deadline_activities' => new external_value(PARAM_INT, 'Số bài không giới hạn hạn nộp'),
                'has_graded_data' => new external_value(PARAM_BOOL, 'Có dữ liệu điểm hay chưa'),
                'has_completion_baseline' => new external_value(PARAM_BOOL, 'Có mốc hoàn thành hay chưa'),
                'assessment_maturity' => new external_value(PARAM_RAW, 'pre_start | no_due_activities | early | mid | mature'),
            ]),
        ]);
    }
}
