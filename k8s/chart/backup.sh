#!/bin/sh
set -eu
umask 077
export PGCONNECT_TIMEOUT=5
archive="/backups/notes-$(date -u +%Y%m%dT%H%M%SZ)-$HOSTNAME.dump"
tmp="$(mktemp -d /scratch/pg.XXXXXX)"
trap 'rm -f "$archive.part"' EXIT

# CI передаёт контрольную строку в разовое задание. Ежедневная копия
# не зависит от того, доступна ли читающая реплика.
if [ -n "${EXPECTED_NOTE:-}" ]; then
    for attempt in $(seq 1 30); do
        replicated="$(PGHOST="$REPLICA_HOST" psql -XAtq -v ON_ERROR_STOP=1 -v note="$EXPECTED_NOTE" <<'SQL' || true
SELECT pg_is_in_recovery() AND EXISTS(SELECT 1 FROM public.notes WHERE body = :'note');
SQL
        )"
        [ "$replicated" = t ] && break
        sleep 2
    done
    [ "$replicated" = t ] || { echo "Реплика не вернула контрольную запись" >&2; exit 1; }
    echo "Реплика PostgreSQL вернула контрольную запись."
fi

pg_dump --format=custom --no-privileges --file="$archive.part"

# Все последующие команды работают с отдельным сервером без сети.
unset PGPASSWORD
export PGHOST="$tmp" PGUSER=postgres PGDATABASE=postgres
initdb -D "$tmp/data" -U postgres --no-locale -E UTF8 --auth-local=trust --auth-host=reject >/dev/null
pg_ctl -D "$tmp/data" -l "$tmp/server.log" -o "-h '' -k $tmp" -w start
trap 'pg_ctl -D "$tmp/data" -m fast -w stop; rm -f "$archive.part"' EXIT
pg_restore --dbname=postgres --no-owner --no-acl --single-transaction "$archive.part"
if [ -n "${EXPECTED_NOTE:-}" ]; then
    found="$(psql -XAtq -v ON_ERROR_STOP=1 -v note="$EXPECTED_NOTE" <<'SQL'
SELECT EXISTS(SELECT 1 FROM public.notes WHERE body = :'note');
SQL
    )"
    [ "$found" = t ] || { echo "В восстановленной БД нет контрольной записи" >&2; exit 1; }
    echo "Восстановленная БД вернула контрольную запись."
fi

mv "$archive.part" "$archive"
sha256sum "$archive"
find /backups -type f -name 'notes-*.dump' -mtime "+$KEEP_DAYS" -delete
