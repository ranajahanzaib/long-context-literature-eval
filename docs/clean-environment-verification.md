# Clean environment verification

Run `./scripts/verify-clean-environment.sh` from a Git checkout. The script archives the committed `HEAD` into a temporary directory and creates empty caches for Cargo, uv, pnpm, npm and Go. Uncommitted changes are excluded.

The host needs Git, a C toolchain, stable Rust with rustfmt and Clippy, Go, Python 3.12 or later, uv, Node.js and npm. The script installs the pinned pnpm version into the temporary directory. Set `UV_PYTHON` to an installed interpreter if needed. Otherwise uv can obtain the required interpreter.

The run requires network access for dependencies and one official validation book. Offline verification runs with networking denied using `sandbox-exec` on macOS or an unprivileged network namespace on Linux. The script fails if neither is available. Set `KEEP_CLEAN_CHECK=1` to retain the temporary directory for inspection.

The script runs `make setup`, `make test`, `make lint` and `make build`. It checks that all three lockfiles remain unchanged, downloads one validation book, verifies the split with networking disabled and confirms that a modified source fails checksum verification.

## Recorded run

On 2026-12-15, the clean archive of `22e3540` passed all four Make targets on macOS arm64. The run used Rust 1.99.1, Go 1.27.1, Python 3.12.11, uv 0.10.9, Node.js 22.22.2 and pnpm 10.6.3. Dependency caches started empty and the pnpm installation reported zero reused packages.

Offline verification passed for one downloaded validation book. After the source was modified, the same network-denied verification rejected it with a size/MD5 mismatch. The three lockfiles were unchanged.
