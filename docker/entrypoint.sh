#!/bin/sh
set -eu
umask 077
export TMD_KEY_FILE="${TMD_KEY_FILE:-/keys/profile.key}"
# Recover a torn single-file mount before any command can parse it.
for pending in /state/.yaml-*.pending; do
    if [ -f "$pending" ]; then
        python -m module.mounted_yaml
        break
    fi
done
exec "$@"
