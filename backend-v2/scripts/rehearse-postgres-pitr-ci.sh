#!/usr/bin/env bash
# Run only after the logical restore acceptance in its disposable CI job.
set -euo pipefail

service=${POSTGRES_SERVICE:-}
if [[ ${GITHUB_ACTIONS:-} != true || ${APP_ENV:-} != ci || ! $service =~ ^[a-f0-9]{64}$ ]]; then
  echo 'PITR requires the isolated GitHub Actions PostgreSQL service' >&2
  exit 1
fi

primary() {
  docker exec -i "$service" psql -X -w -qAt \
    --username=ppe_ci --dbname=ppe_ci --set=ON_ERROR_STOP=1 "$@"
}

as_postgres() {
  docker exec --user postgres "$service" "$@"
}

[[ "$(primary -c "SELECT name FROM cameras WHERE id = 'restore-camera'")" == 'After backup' ]]
revision="$(primary -c 'SELECT version_num FROM alembic_version')"
[[ -n "$revision" ]]

scratch="$(as_postgres mktemp -d /tmp/ppe-ci-pitr.XXXXXXXX)"
[[ "$scratch" =~ ^/tmp/ppe-ci-pitr\.[a-zA-Z0-9]{8}$ ]]
archive="$scratch/archive"
target="$scratch/backup"
socket="$scratch/socket"
as_postgres mkdir -m 700 "$archive" "$socket"

cleanup() {
  local result="$1"
  if (( result != 0 )) && as_postgres test -f "$scratch/recovery.log"; then
    as_postgres tail -n 35 "$scratch/recovery.log" || true
  fi
  if as_postgres pg_ctl -D "$target" status >/dev/null 2>&1; then
    as_postgres pg_ctl -D "$target" -w -t 15 -m fast stop >/dev/null || true
  fi
}
trap 'cleanup "$?"' EXIT

primary -c 'ALTER SYSTEM SET archive_mode = on'
primary -c "ALTER SYSTEM SET archive_command = 'if test -f $archive/%f; then cmp -s %p $archive/%f; else cp %p $archive/%f.tmp && mv $archive/%f.tmp $archive/%f; fi'"
docker restart "$service" >/dev/null
deadline=$((SECONDS + 30))
until primary -c 'SELECT 1' >/dev/null 2>&1; do
  (( SECONDS < deadline )) || { echo 'Disposable primary did not restart' >&2; exit 1; }
  sleep 1
done
[[ "$(primary -c 'SHOW archive_mode')" == on ]]

as_postgres pg_basebackup --host=/var/run/postgresql --username=ppe_ci --no-password \
  --pgdata="$target" --checkpoint=fast --wal-method=stream
primary -c "UPDATE cameras SET name = 'At PITR target' WHERE id = 'restore-camera'"
segment="$(primary -c "SELECT pg_walfile_name(pg_create_restore_point('ppe_ci_recovery_point'))")"
[[ "$segment" =~ ^[0-9A-F]{24}$ ]]
primary -c "UPDATE cameras SET name = 'After PITR target' WHERE id = 'restore-camera'"
primary -c 'SELECT pg_switch_wal()' >/dev/null
deadline=$((SECONDS + 30))
until as_postgres test -f "$archive/$segment"; do
  (( SECONDS < deadline )) || { echo 'Recovery WAL segment was not archived' >&2; exit 1; }
  sleep 1
done

docker exec -i --user postgres "$service" sh -c 'cat >> "$1/postgresql.auto.conf"; touch "$1/recovery.signal"' sh "$target" <<EOF
archive_mode = off
archive_command = ''
listen_addresses = ''
unix_socket_directories = '$socket'
unix_socket_permissions = 0700
port = 5543
restore_command = 'cp $archive/%f %p'
recovery_target_name = 'ppe_ci_recovery_point'
recovery_target_action = 'pause'
hot_standby = on
EOF

recovered() {
  as_postgres psql -X -w -qAt --host="$socket" --port=5543 \
    --username=ppe_ci --dbname=ppe_ci --set=ON_ERROR_STOP=1 "$@"
}

monotonic_ms() {
  python -c 'from time import monotonic_ns; print(monotonic_ns() // 1_000_000)'
}

restore_start="$(monotonic_ms)"
as_postgres pg_ctl -D "$target" -l "$scratch/recovery.log" -w -t 30 start
deadline=$((SECONDS + 30))
until [[ "$(recovered -c "SELECT pg_is_in_recovery() AND pg_get_wal_replay_pause_state() = 'paused'" 2>/dev/null)" == t ]]; do
  (( SECONDS < deadline )) || { echo 'Recovery did not pause at the named target' >&2; exit 1; }
  sleep 1
done

[[ "$(recovered -c 'SELECT version_num FROM alembic_version')" == "$revision" ]]
[[ "$(recovered -c "SELECT name FROM cameras WHERE id = 'restore-camera'")" == 'At PITR target' ]]
[[ "$(primary -c "SELECT name FROM cameras WHERE id = 'restore-camera'")" == 'After PITR target' ]]
restore_ms=$(( $(monotonic_ms) - restore_start ))
printf 'PPE_POSTGRES_PITR {"restore_and_verify_ms":%d,"post_target_change_excluded":true}\n' "$restore_ms"
