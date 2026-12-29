#!/usr/bin/env bash
set -euo pipefail

wait_for_db() {
    echo "[moodle-entrypoint] Waiting for MariaDB at ${MOODLE_DB_HOST:-mariadb}:${MOODLE_DB_PORT:-3306}..."
    for i in $(seq 1 60); do
        if php -r '
            $c = @mysqli_connect(
                getenv("MOODLE_DB_HOST") ?: "mariadb",
                getenv("MOODLE_DB_USER") ?: "moodleuser",
                getenv("MOODLE_DB_PASS") ?: "",
                getenv("MOODLE_DB_NAME") ?: "moodle",
                (int)(getenv("MOODLE_DB_PORT") ?: 3306)
            );
            if ($c) { mysqli_close($c); exit(0); }
            exit(1);
        '; then
            echo "[moodle-entrypoint] MariaDB is ready."
            return 0
        fi
        sleep 2
    done
    echo "[moodle-entrypoint] ERROR: MariaDB did not become ready in time." >&2
    return 1
}

is_moodle_installed() {
    php -r '
        $c = @mysqli_connect(
            getenv("MOODLE_DB_HOST") ?: "mariadb",
            getenv("MOODLE_DB_USER") ?: "moodleuser",
            getenv("MOODLE_DB_PASS") ?: "",
            getenv("MOODLE_DB_NAME") ?: "moodle",
            (int)(getenv("MOODLE_DB_PORT") ?: 3306)
        );
        if (!$c) { exit(1); }
        $r = @mysqli_query($c, "SHOW TABLES LIKE '\''mdl_config'\''");
        $ok = ($r && mysqli_num_rows($r) > 0);
        mysqli_close($c);
        exit($ok ? 0 : 1);
    '
}

mkdir -p /var/www/moodledata
chown -R www-data:www-data /var/www/moodledata
chmod 0770 /var/www/moodledata

if [ "${1:-}" = "cron" ]; then
    wait_for_db
    echo "[moodle-cron] Waiting for Moodle and local_mychatbot installation to finish..."
    until php -r '
        $c = @mysqli_connect(
            getenv("MOODLE_DB_HOST") ?: "mariadb",
            getenv("MOODLE_DB_USER") ?: "moodleuser",
            getenv("MOODLE_DB_PASS") ?: "",
            getenv("MOODLE_DB_NAME") ?: "moodle",
            (int)(getenv("MOODLE_DB_PORT") ?: 3306)
        );
        if (!$c) { exit(1); }
        $r = @mysqli_query($c, "SHOW TABLES LIKE '\''mdl_local_mychatbot_quiz_doc_settings'\''");
        $ok = ($r && mysqli_num_rows($r) > 0);
        mysqli_close($c);
        exit($ok ? 0 : 1);
    '; do
        sleep 5
    done
    sleep 10
    echo "[moodle-cron] Starting Moodle cron loop (every 60s as www-data)..."
    while true; do
        runuser -u www-data -- php /var/www/html/admin/cli/cron.php || true
        sleep 60
    done
fi

wait_for_db

if ! is_moodle_installed; then
    echo "[moodle-entrypoint] Fresh database detected — installing Moodle 4.5 + local_mychatbot via CLI..."
    runuser -u www-data -- php /var/www/html/admin/cli/install_database.php \
        --agree-license \
        --lang="${MOODLE_LANG:-en}" \
        --fullname="${MOODLE_SITE_FULLNAME:-Moodle Virtual Assistant}" \
        --shortname="${MOODLE_SITE_SHORTNAME:-MoodleAI}" \
        --adminuser="${MOODLE_ADMIN_USER:-admin}" \
        --adminpass="${MOODLE_ADMIN_PASS:?MOODLE_ADMIN_PASS is required}" \
        --adminemail="${MOODLE_ADMIN_EMAIL:-admin@moodlechatbot.me}"

    echo "[moodle-entrypoint] Configuring Moodle default timezone (${MOODLE_TIMEZONE:-Asia/Ho_Chi_Minh}) and country (${MOODLE_COUNTRY:-VN})..."
    runuser -u www-data -- php /var/www/html/admin/cli/cfg.php \
        --name=timezone \
        --set="${MOODLE_TIMEZONE:-Asia/Ho_Chi_Minh}"
    runuser -u www-data -- php /var/www/html/admin/cli/cfg.php \
        --name=country \
        --set="${MOODLE_COUNTRY:-VN}"

    echo "[moodle-entrypoint] Setting local_mychatbot/fastapi_url to ${FASTAPI_INTERNAL_URL:-http://fastapi-app:8000}..."
    runuser -u www-data -- php /var/www/html/admin/cli/cfg.php \
        --component=local_mychatbot \
        --name=fastapi_url \
        --set="${FASTAPI_INTERNAL_URL:-http://fastapi-app:8000}"
else
    echo "[moodle-entrypoint] Existing Moodle database detected — checking for plugin upgrades..."
    runuser -u www-data -- php /var/www/html/admin/cli/upgrade.php --non-interactive || true

    current_tz="$(runuser -u www-data -- php /var/www/html/admin/cli/cfg.php --name=timezone --no-eol 2>/dev/null || true)"
    if [ -z "${current_tz}" ] || [ "${current_tz}" = "Australia/Perth" ] || [ "${current_tz}" = "UTC" ] || [ "${current_tz}" = "99" ]; then
        echo "[moodle-entrypoint] Updating Moodle default timezone to ${MOODLE_TIMEZONE:-Asia/Ho_Chi_Minh}..."
        runuser -u www-data -- php /var/www/html/admin/cli/cfg.php \
            --name=timezone \
            --set="${MOODLE_TIMEZONE:-Asia/Ho_Chi_Minh}"
    fi

    current_country="$(runuser -u www-data -- php /var/www/html/admin/cli/cfg.php --name=country --no-eol 2>/dev/null || true)"
    if [ -z "${current_country}" ]; then
        runuser -u www-data -- php /var/www/html/admin/cli/cfg.php \
            --name=country \
            --set="${MOODLE_COUNTRY:-VN}"
    fi

    current_url="$(runuser -u www-data -- php /var/www/html/admin/cli/cfg.php --component=local_mychatbot --name=fastapi_url --no-eol 2>/dev/null || true)"
    if [ -z "${current_url}" ] || [ "${current_url}" = "http://127.0.0.1:8000" ]; then
        echo "[moodle-entrypoint] Updating local_mychatbot/fastapi_url to ${FASTAPI_INTERNAL_URL:-http://fastapi-app:8000}..."
        runuser -u www-data -- php /var/www/html/admin/cli/cfg.php \
            --component=local_mychatbot \
            --name=fastapi_url \
            --set="${FASTAPI_INTERNAL_URL:-http://fastapi-app:8000}"
    fi
fi

echo "[moodle-entrypoint] Starting Apache..."
exec "$@"
