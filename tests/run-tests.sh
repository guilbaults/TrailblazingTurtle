#!/bin/bash
# Run the Django tests against the local fixture stack
# (a MariaDB server and a Prometheus that contains the fixture
# data).
# The script does not access the production databases or Prometheus.
#
# Usage:
#   bash tests/run-tests.sh [--keep]
#
# --keep keeps the stack running after the tests. You can then open
# the portal at http://localhost:8899. The script skips the
# database creation on the next run.
#
# The host needs Docker only. Docker builds the app service
# container from the production Containerfile and runs the tests in it.
# The CI workflow pre-builds the image with that tag, then it sets
# the APP_IMAGE_PREBUILT variable. The script then skips the build
# and runs the tests against the pre-built image.
set -euo pipefail
cd "$(dirname "$0")/.."

KEEP=0
if [ "${1:-}" = '--keep' ]; then
    KEEP=1
fi

COMPOSE="docker compose -f tests/fixtures/docker-compose.yml"

cleanup() {
    if [ "$KEEP" -eq 0 ]; then
        $COMPOSE down -v >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

# Shift the fixture data to the present. The fixture data is a
# historical snapshot of a production job. The tests that query
# with the default window query the data ending at the current
# time, so the snapshot ages out of the window 7 days after it is
# taken and those tests fail. The prometheus-prepare service shifts
# the Prometheus timestamps by FIXTURE_SHIFT, and the slurmdb load
# below shifts the job times by the same amount, so the job window
# and the metric window stay aligned.
FIXTURE_MAX_TS=$(awk '/^#/{next} $NF+0>m{m=$NF+0} END{print int(m)}' tests/fixtures/prometheus/fixture.prom)
FIXTURE_SHIFT=$(( $(date +%s) - FIXTURE_MAX_TS ))
export FIXTURE_SHIFT

# Start the stack. The command runs safely a second time.
if [ -n "${APP_IMAGE_PREBUILT:-}" ]; then
    # The CI workflow pre-built the image with this tag.
    $COMPOSE up -d
else
    # --build rebuilds the app image.
    # The tests must run the code of the current checkout.
    # The build cache keeps the rebuild fast.
    $COMPOSE up -d --build
fi

# Wait for MariaDB
for i in $(seq 1 60); do
    if $COMPOSE exec -T mariadb healthcheck.sh --connect --innodb_initialized >/dev/null 2>&1; then
        break
    fi
    sleep 2
done
$COMPOSE exec -T mariadb healthcheck.sh --connect --innodb_initialized >/dev/null

# Wait for Prometheus
for i in $(seq 1 60); do
    if $COMPOSE exec -T prometheus wget -qO- http://127.0.0.1:9090/-/ready >/dev/null 2>&1; then
        break
    fi
    sleep 2
done
$COMPOSE exec -T prometheus wget -qO- http://127.0.0.1:9090/-/ready >/dev/null

# Build the documentation, like the CI workflow does.
# The image carries the mkdocs tools from requirements.txt.
# The command fails the run on a broken documentation build.
$COMPOSE exec -T app /opt/userportal-env/bin/mkdocs build --strict

# The Django test runner creates the test database for the default
# alias. The app user needs the CREATE privilege for that.
# The script loads the slurm database below.
# The test runner skips that database.
if ! $COMPOSE exec -T mariadb mysql -uroot -proot -N -e "SELECT 1 FROM information_schema.tables WHERE table_schema='slurmdbtest' AND table_name='testcluster_job_table'" | grep -q 1; then
    $COMPOSE exec -T mariadb mysql -uroot -proot -e "
        GRANT ALL ON *.* TO 'userportal_test'@'%';
        FLUSH PRIVILEGES;
        CREATE DATABASE IF NOT EXISTS slurmdbtest CHARACTER SET utf8mb4;
    "
    $COMPOSE exec -T mariadb mysql -uroot -proot slurmdbtest < tests/fixtures/slurmdb/schema.sql
    $COMPOSE exec -T mariadb mysql -uroot -proot slurmdbtest < tests/fixtures/slurmdb/data.sql
    # Shift the job times by the same amount as the Prometheus
    # timestamps. A running job (time_end 0) stays running.
    $COMPOSE exec -T mariadb mysql -uroot -proot slurmdbtest -e "
        UPDATE testcluster_job_table SET
            time_submit = time_submit + $FIXTURE_SHIFT,
            time_eligible = time_eligible + $FIXTURE_SHIFT,
            time_start = time_start + $FIXTURE_SHIFT,
            mod_time = mod_time + $FIXTURE_SHIFT,
            time_end = CASE WHEN time_end > 0 THEN time_end + $FIXTURE_SHIFT ELSE time_end END;
    "
fi

# The compose file sets CI_TESTS, the database host and the
# Prometheus URL in the environment of the app service
# The image runs Python from /opt/userportal-env
$COMPOSE exec -T app /opt/userportal-env/bin/python manage.py test jobstats accountstats usersummary top notes slurm tokens tests
