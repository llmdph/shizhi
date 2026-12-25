#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
[[ $(id -u) == 0 ]] || { echo 'Run as root on the Docker host.' >&2; exit 1; }

dc() { docker compose -p shizhi -f compose.yaml "$@"; }
garage() { dc exec -T garage /garage "$@"; }

install -d -m 0700 secrets
for name in pg_admin pg_migrator pg_app valkey_password garage_rpc; do
    path="secrets/$name"
    if [[ ! -s "$path" ]]; then
        if [[ -n $(docker volume ls -q --filter 'name=^shizhi_') ]]; then
            echo "Restore missing $path before starting the existing deployment." >&2
            exit 1
        fi
        openssl rand -hex 32 > "$path"
    fi
    chmod 0400 "$path"
done

# The pinned PostgreSQL and Valkey images run their services as UID 999.
hash=$(printf '%s' "$(<secrets/valkey_password)" | sha256sum | cut -d' ' -f1)
printf 'user default on #%s ~* &* +@all -@admin -@dangerous\n' "$hash" > secrets/valkey_acl
chmod 0400 secrets/valkey_acl
chown 999 secrets/pg_* secrets/valkey_*
chmod 0644 init.sql garage.toml

dc config -q
dc up -d --wait --wait-timeout 100

# Only initialize the layout of an empty single-node Garage cluster.
layout=$(garage layout show)
if grep -qx 'Current cluster layout version: 0' <<< "$layout"; then
    node=$(garage node id -q | cut -d@ -f1)
    garage layout assign -z local -c 10G "$node" >/dev/null
    garage layout apply --version 1 >/dev/null
fi

if ! garage bucket info shizhi-materials >/dev/null 2>&1; then
    garage bucket create shizhi-materials >/dev/null
fi
garage bucket set-quotas --max-size 10GiB shizhi-materials >/dev/null
if ! garage key info shizhi-app >/dev/null 2>&1; then
    garage key create shizhi-app >/dev/null
fi
garage bucket allow --read --write --key shizhi-app shizhi-materials >/dev/null
garage key info --key-id shizhi-app > secrets/s3_access_key
garage key info --secret-key shizhi-app > secrets/s3_secret_key
chmod 0400 secrets/s3_access_key secrets/s3_secret_key
echo 'Shizhi infrastructure ready.'
