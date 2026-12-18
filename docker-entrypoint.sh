#!/bin/sh
set -eu
umask 077
export TMD_KEY_FILE="${TMD_KEY_FILE:-/keys/profile.key}"
exec "$@"
