<?php
namespace local_mychatbot\external;

defined('MOODLE_INTERNAL') || die();

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_value;
use core_external\external_single_structure;
use core_external\external_multiple_structure;

class get_current_quiz_suggestions extends external_api {
    public static function execute_parameters() {
        return new external_function_parameters([]);
    }

    public static function execute() {
        global $DB, $USER;

        self::validate_parameters(self::execute_parameters(), []);
        self::validate_context(\context_system::instance());

        $userid = (int)$USER->id;
        $suggestions = $DB->get_records(
            'local_mychatbot_quiz_time_suggestions',
            ['userid' => $userid],
            'id ASC',
            'id, quizid, quizname, coursename, cmid, suggestedtime, accepted'
        );
        $suggestion_title = $DB->get_record(
            'local_mychatbot_quiz_time_suggestion_titles',
            ['userid' => $userid],
            'title, timecreated',
            IGNORE_MISSING
        );
        if (!empty($suggestions) && !empty($suggestion_title)) {
            $list_suggestions = [];
            foreach ($suggestions as $suggestion) {
                $exists = $DB->record_exists(
                    'local_mychatbot_quiz_time_suggestion_calendar_events',
                    ['userid' => $userid, 'quizid' => (int)$suggestion->quizid]
                );
                $list_suggestions[] = [
                    'id'            => (int)$suggestion->id,
                    'quizname'      => (string)$suggestion->quizname,
                    'coursename'    => (string)($suggestion->coursename ?? ''),
                    'cmid'          => (int)($suggestion->cmid ?? 0),
                    'suggestedtime' => (int)$suggestion->suggestedtime,
                    'accepted'      => (int)$suggestion->accepted,
                    'exists'        => (bool)$exists,
                ];
            }
            return [
                'title'       => (string)$suggestion_title->title,
                'suggestions' => $list_suggestions,
                'timecreated' => !empty($suggestion_title->timecreated) ? (int)$suggestion_title->timecreated : time(),
            ];
        }
        return [
            'title'       => '',
            'suggestions' => [],
            'timecreated' => time(),
        ];
    }

    public static function execute_returns() {
        return new external_single_structure([
            'title'       => new external_value(PARAM_RAW, 'Suggestion Title'),
            'suggestions' => new external_multiple_structure(
                new external_single_structure([
                    'id'            => new external_value(PARAM_INT, 'Suggestion ID'),
                    'quizname'      => new external_value(PARAM_RAW, 'Quiz Name'),
                    'coursename'    => new external_value(PARAM_RAW, 'Course Name', VALUE_DEFAULT, ''),
                    'cmid'          => new external_value(PARAM_INT, 'Course Module ID of the quiz', VALUE_DEFAULT, 0),
                    'suggestedtime' => new external_value(PARAM_INT, 'Suggested Time (Unix Timestamp)'),
                    'accepted'      => new external_value(PARAM_INT, 'Accepted Status (1 = accepted, 0 = not accepted yet)'),
                    'exists'        => new external_value(PARAM_BOOL, 'Whether a calendar event for this quiz already exists'),
                ])
            ),
            'timecreated' => new external_value(PARAM_INT, 'Time when the suggestion was created (Unix Timestamp)'),
        ]);
    }
}
