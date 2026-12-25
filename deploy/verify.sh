#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
dc() { docker compose -p shizhi -f compose.yaml "$@"; }
pg() {
    dc exec -T postgres sh -ec 'PGPASSWORD=$(cat "/run/secrets/$1") exec psql -X -v ON_ERROR_STOP=1 -h 127.0.0.1 -U "$2" -d shizhi -Atq' sh "$1" "$2"
}

[[ $(pg pg_migrator shizhi_migrator <<< "SELECT current_schema()") == app ]]
[[ $(pg pg_app shizhi_app <<'SQL'
SELECT NOT rolsuper AND NOT rolbypassrls AND NOT has_schema_privilege('app','CREATE')
       AND NOT has_schema_privilege('public','CREATE') AND NOT pg_has_role('shizhi_migrator','MEMBER')
FROM pg_roles WHERE rolname = current_user;
SQL
) == t ]]
pg pg_app shizhi_app <<< "SELECT current_setting('server_version'), extversion FROM pg_extension WHERE extname='vector'"
result=$(pg pg_admin postgres < graph-probe.sql)
echo "$result"
[[ "$result" == 'deadlock -> lock -> critical section|{101,102}' ]]

dc exec -T valkey sh -eu <<'CACHE'
valkey-cli ping | grep -q NOAUTH
export VALKEYCLI_AUTH=$(cat /run/secrets/valkey_password)
key="shizhi:check:$(cat /proc/sys/kernel/random/uuid)"
[ "$(valkey-cli SET "$key" ok EX 60 NX)" = OK ]
[ "$(valkey-cli GET "$key")" = ok ]
[ "$(valkey-cli DEL "$key")" = 1 ]
echo 'Valkey authentication and SET / GET / DEL passed.'
CACHE

dc run --rm -T --no-deps s3-check <<'S3'
url="http://garage:3900/shizhi-materials/verify/$(cat /proc/sys/kernel/random/uuid)"
request() {
    printf 'user = "%s:%s"\n' "$(cat /run/secrets/s3_access_key)" "$(cat /run/secrets/s3_secret_key)" |
        curl -fsS --max-time 10 --config - --aws-sigv4 'aws:amz:garage:s3' "$@" "$url"
}
request -X PUT --data-binary 'shizhi-test'
trap 'request -X DELETE' EXIT
[ "$(request)" = shizhi-test ]
code=$(curl --max-time 5 -so /dev/null -w '%{http_code}' "$url")
[ "$code" = 403 ] || [ "$code" = 401 ]
request -X DELETE
trap - EXIT
echo 'S3 private PUT / GET / DELETE and anonymous denial passed.'
S3
