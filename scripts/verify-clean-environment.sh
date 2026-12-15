#!/usr/bin/env bash
set -euo pipefail

# Run against a fresh archive of the committed tree and empty dependency caches.
repo="$(git -C "$(dirname "$0")/.." rev-parse --show-toplevel)"
root="$(mktemp -d "${TMPDIR:-/tmp}/literature-clean.XXXXXX")"
cleanup() {
  if [[ "${KEEP_CLEAN_CHECK:-0}" == 1 ]]; then
    echo "Clean verification directory: $root"
  else
    rm -rf "$root"
  fi
}
trap cleanup EXIT
mkdir -p "$root/work" "$root/cache" "$root/tools"
git -C "$repo" archive HEAD | tar -x -C "$root/work"

export CARGO_HOME="$root/cache/cargo"
export CARGO_TARGET_DIR="$root/cache/target"
export UV_CACHE_DIR="$root/cache/uv"
export UV_PYTHON_INSTALL_DIR="$root/cache/python"
export GOCACHE="$root/cache/go-build"
export GOMODCACHE="$root/cache/go-mod"
export GOPATH="$root/cache/gopath"
export GOTOOLCHAIN=local
export PNPM_HOME="$root/cache/pnpm-home"
export npm_config_store_dir="$root/cache/pnpm-store"
export npm_config_cache="$root/cache/npm"
export NPM_CONFIG_USERCONFIG="$root/cache/npmrc"
export XDG_CACHE_HOME="$root/cache/xdg-cache"
export XDG_DATA_HOME="$root/cache/xdg-data"
export NEXT_TELEMETRY_DISABLED=1
unset VIRTUAL_ENV PYTHONPATH NODE_PATH
mkdir -p "$PNPM_HOME"
touch "$NPM_CONFIG_USERCONFIG"

cd "$root/work"
manager="$(node -p 'require("./apps/web/package.json").packageManager')"
if [[ "$manager" != pnpm@* ]]; then
  echo "Expected a pinned pnpm package manager, got $manager" >&2
  exit 1
fi
echo "Bootstrapping $manager into an empty cache"
npm install --prefix "$root/tools" --no-save --no-package-lock "$manager"
export PATH="$root/tools/node_modules/.bin:$PATH"
echo "Tool versions"
rustc --version
cargo --version
go version
uv --version
node --version
pnpm --version

cp Cargo.lock "$root/Cargo.lock"
cp python/uv.lock "$root/uv.lock"
cp apps/web/pnpm-lock.yaml "$root/pnpm-lock.yaml"

for target in setup test lint build; do
  echo "Running make $target"
  make "$target"
done
cmp Cargo.lock "$root/Cargo.lock"
cmp python/uv.lock "$root/uv.lock"
cmp apps/web/pnpm-lock.yaml "$root/pnpm-lock.yaml"

echo "Acquiring one official validation book for offline verification"
cargo run --locked -p literature_core -- download --split validation --limit 1 --output-dir "$root/work/data/raw"
verify="$CARGO_TARGET_DIR/debug/literature_core"
if command -v sandbox-exec >/dev/null 2>&1; then
  offline_verify() {
    sandbox-exec -p '(version 1)(allow default)(deny network*)' "$verify" verify-split --split validation --data-dir "$root/work/data"
  }
elif command -v unshare >/dev/null 2>&1 && unshare -Urn true 2>/dev/null; then
  offline_verify() {
    unshare -Urn "$verify" verify-split --split validation --data-dir "$root/work/data"
  }
else
  echo "A network-denying sandbox is required for offline verification." >&2
  exit 1
fi

echo "Verifying the split with networking disabled"
offline_verify
books=("$root/work/data/raw/validation/"*.txt)
if [[ ${#books[@]} != 1 || ! -f "${books[0]}" ]]; then
  echo "Expected exactly one downloaded book" >&2
  exit 1
fi
printf 'checksum test' >> "${books[0]}"
echo "Confirming that offline verification rejects a modified source"
if offline_verify; then
  echo "Modified source unexpectedly passed verification" >&2
  exit 1
fi
echo "Clean setup, tests, lint, build and offline checksum verification passed"
