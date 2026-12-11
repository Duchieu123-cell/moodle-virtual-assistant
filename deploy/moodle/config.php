<?php
unset($CFG);
global $CFG;
$CFG = new stdClass();

$CFG->dbtype    = 'mariadb';
$CFG->dblibrary = 'native';
$CFG->dbhost    = getenv('MOODLE_DB_HOST') ?: 'mariadb';
$CFG->dbname    = getenv('MOODLE_DB_NAME') ?: 'moodle';
$CFG->dbuser    = getenv('MOODLE_DB_USER') ?: 'moodleuser';
$CFG->dbpass    = getenv('MOODLE_DB_PASS') ?: '';
$CFG->prefix    = 'mdl_';
$CFG->dboptions = [
    'dbpersist'   => 0,
    'dbport'      => (int)(getenv('MOODLE_DB_PORT') ?: 3306),
    'dbsocket'    => '',
    'dbcollation' => 'utf8mb4_unicode_ci',
];

$wwwroot = rtrim(getenv('MOODLE_WWWROOT') ?: 'https://moodlechatbot.me', '/');
$CFG->wwwroot   = $wwwroot;
$CFG->dataroot  = '/var/www/moodledata';
$CFG->admin     = 'admin';

// Bắt buộc khi Moodle chạy sau Reverse Proxy SSL (Caddy HTTPS -> HTTP moodle:80).
if (strpos($wwwroot, 'https://') === 0) {
    $CFG->sslproxy = true;
}

$CFG->directorypermissions = 02777;

require_once(__DIR__ . '/lib/setup.php');
