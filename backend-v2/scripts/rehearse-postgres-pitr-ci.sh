#!/usr/bin/env bash
# Run only after the logical restore acceptance in its disposable CI job.
set -euo pipefail

service=${POSTGRES_SERVICE:-}
if [[ ${GITHUB_ACTIONS:-} != true || ${APP_ENV:-} != ci || ! $service =~ ^[a-f0-9]{64}$ || ! -d ${RUNNER_TEMP:-} ]]; then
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

monotonic_ms() {
  python -c 'from time import monotonic_ns; print(monotonic_ns() // 1_000_000)'
}

[[ "$(primary -c "SELECT name FROM cameras WHERE id = 'restore-camera'")" == 'After backup' ]]
revision="$(primary -c 'SELECT version_num FROM alembic_version')"
[[ -n "$revision" ]]
image="$(docker inspect --type container --format '{{.Image}}' "$service")"
[[ "$image" =~ ^sha256:[a-f0-9]{64}$ ]]

transfer=''
restore=''
cleanup() {
  local result="$1"
  if [[ "$restore" =~ ^[a-f0-9]{64}$ && "$restore" != "$service" ]]; then
    if (( result != 0 )); then
      docker exec --user postgres "$restore" tail -n 35 /tmp/ppe-ci-recovery/recovery.log || true
    fi
    docker exec --user postgres "$restore" pg_ctl -D /tmp/ppe-ci-recovery/data \
      -w -t 15 -m fast stop >/dev/null 2>&1 || true
    docker rm -fv "$restore" >/dev/null || true
  fi
  if [[ -n "$transfer" && "${transfer%/*}" == "$RUNNER_TEMP" && "${transfer##*/}" =~ ^ppe-ci-pitr-transfer\.[a-zA-Z0-9]{8}$ ]]; then
    rm -rf -- "$transfer"
  fi
}
trap 'cleanup "$?"' EXIT

scratch="$(as_postgres mktemp -d /tmp/ppe-ci-pitr.XXXXXXXX)"
[[ "$scratch" =~ ^/tmp/ppe-ci-pitr\.[a-zA-Z0-9]{8}$ ]]
archive="$scratch/archive"
backup="$scratch/backup"
as_postgres mkdir -m 700 "$archive"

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
  --pgdata="$backup" --checkpoint=fast --wal-method=stream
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

[[ "$(primary -c "SELECT name FROM cameras WHERE id = 'restore-camera'")" == 'After PITR target' ]]
transfer="$(mktemp -d "$RUNNER_TEMP/ppe-ci-pitr-transfer.XXXXXXXX")"
docker stop --time 20 "$service" >/dev/null
[[ "$(docker inspect --type container --format '{{.State.Running}}' "$service")" == false ]]

restore_start="$(monotonic_ms)"
docker cp "$service:$backup" "$transfer/data"
docker cp "$service:$archive" "$transfer/archive"
restore="$(docker run -d --pull=never --network none --entrypoint sleep "$image" infinity)"
[[ "$restore" =~ ^[a-f0-9]{64}$ && "$restore" != "$service" ]]
[[ "$(docker inspect --type container --format '{{.HostConfig.NetworkMode}}' "$restore")" == none ]]

recovery=/tmp/ppe-ci-recovery
target="$recovery/data"
socket="$recovery/socket"
docker exec "$restore" mkdir -m 700 "$recovery" "$socket"
docker cp "$transfer/data" "$restore:$target"
docker cp "$transfer/archive" "$restore:$recovery/archive"
docker exec "$restore" chown -R postgres:postgres "$recovery"

as_recovery() {
  docker exec --user postgres "$restore" "$@"
}

as_recovery pg_verifybackup "$target"
docker exec -i --user postgres "$restore" sh -c 'cat >> "$1/postgresql.auto.conf"; touch "$1/recovery.signal"' sh "$target" <<EOF
archive_mode = off
archive_command = ''
listen_addresses = ''
unix_socket_directories = '$socket'
unix_socket_permissions = 0700
port = 5543
restore_command = 'cp $recovery/archive/%f %p'
recovery_target_name = 'ppe_ci_recovery_point'
recovery_target_action = 'pause'
hot_standby = on
EOF

recovered() {
  as_recovery psql -X -w -qAt --host="$socket" --port=5543 \
    --username=ppe_ci --dbname=ppe_ci --set=ON_ERROR_STOP=1 "$@"
}

as_recovery pg_ctl -D "$target" -l "$recovery/recovery.log" -w -t 30 start
deadline=$((SECONDS + 30))
until [[ "$(recovered -c "SELECT pg_is_in_recovery() AND pg_get_wal_replay_pause_state() = 'paused'" 2>/dev/null)" == t ]]; do
  (( SECONDS < deadline )) || { echo 'Recovery did not pause at the named target' >&2; exit 1; }
  sleep 1
done

[[ "$(recovered -c 'SELECT version_num FROM alembic_version')" == "$revision" ]]
[[ "$(recovered -c "SELECT name FROM cameras WHERE id = 'restore-camera'")" == 'At PITR target' ]]
[[ "$(docker inspect --type container --format '{{.State.Running}}' "$service")" == false ]]
restore_ms=$(( $(monotonic_ms) - restore_start ))
printf 'PPE_POSTGRES_PITR {"restore_and_verify_ms":%d,"source_stopped":true,"backup_manifest_verified":true,"post_target_change_excluded":true}\n' "$restore_ms"
