#!/usr/bin/env bash
# Build on the oldest supported glibc, then run the same archive on the host.
set -euo pipefail

case "$1" in
  linux-x64)
    arch=amd64
    image=quay.io/pypa/manylinux_2_28_x86_64@sha256:70ef1f19865cfe172f19bc340a8937d119f29a00822803ae3f1880a6e5ae4de7
    ;;
  linux-arm64)
    arch=arm64
    image=quay.io/pypa/manylinux_2_28_aarch64@sha256:1f465d74b21124b939ef162897c89b92d97d287e3e82480618edd5a9ae5126a6
    ;;
  *) echo "Unsupported native Linux target: $1" >&2; exit 1 ;;
esac
target=$1
shift
mkdir -p dist
# Both images are native PyPA manylinux_2_28 builders. Mount the pinned uv
# from the runner and use a standalone Python with a shared libpython.
for attempt in 1 2 3; do
  if docker pull --platform "linux/$arch" "$image"; then break; fi
  if [[ $attempt == 3 ]]; then exit 1; fi
  sleep "$((attempt * 5))"
done
docker run --rm --pull never --platform "linux/$arch" \
  --user "$(id -u):$(id -g)" --cap-drop=ALL --security-opt=no-new-privileges \
  --mount "type=bind,src=$PWD,dst=/src,readonly" \
  --mount "type=bind,src=$PWD/dist,dst=/out" \
  --mount "type=bind,src=$(command -v uv),dst=/tools/uv,readonly" \
  --workdir /src --env HOME=/tmp --env UV_MANAGED_PYTHON=1 \
  --env PYTHONDONTWRITEBYTECODE=1 --env PYTHONUTF8=1 \
  "$image" bash -euc '
    test "$(getconf GNU_LIBC_VERSION)" = "glibc 2.28"
    export PATH="/tools:$PATH"
    exec /opt/python/cp312-cp312/bin/python ci/verify.py bundle --out /out "$@"
  ' -- --target "$target" "$@"
# The host-side first-run smoke test also reads the generated YAML.
uv run --no-project --python 3.12 --with "$(grep '^ruamel\.yaml==' requirements/runtime.txt)" \
  python ci/verify.py test-bundle --target "$target"
