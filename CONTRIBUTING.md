# Contributor workflow

Start with a short description of the problem and the expected behaviour. Use a dedicated branch and keep each pull request focused on one change. Include the commands used to check it, any limitations and a redacted example for permission changes.

Keep credentials, private code and raw agent transcripts out of issues and pull requests. Report sensitive defects to the maintainer privately.

## Local development

Use Linux with Git, OpenSSH (including ssh-keygen), OpenSSL, Python 3.12 and uv 0.13.15. A Windows contributor can use a Linux environment, but Windows and WSL support have not been verified. Start from a fresh clone or the extracted repository. The ZIP also includes a Git bundle. Run `git clone airsign-workbench.bundle workbench-clone` beside the bundle to restore history.

1. Run `uv sync --locked` once to populate the environment. For a warm cache and existing interpreter use `uv sync --locked --offline`.
2. Run `uv run --locked --offline python scripts/check.py` before opening a PR. This runs Ruff, formatting, strict mypy, pytest, Phase 0 unit tests, the disposable fixture, and installed CLI smoke tests. The fixture first confirms an intentional assertion failure and then applies a known fix to temporary files.
3. Run `bash scripts/check-wheel.sh` to build a wheel and install it in a temporary environment with runtime dependencies only. It checks both entry points outside the repository. To keep a wheel locally use `uv build --wheel --offline --no-build-isolation`.
4. Keep source in `runtime/airsign/`, package tests in `tests/` and disposable integration experiments in `phase0/`. For dependency changes commit both pyproject.toml and uv.lock. The wheel should include only the runtime package and metadata.

## CI boundary

The GitHub Actions workflow runs on pushes, pull requests and manual dispatch. Checkout, Python setup and initial dependency installation use the network. The subsequent commands use uv offline mode. The tests require local loopback sockets for fake endpoints. They do not contact a model provider or require credentials. Offline mode is a dependency setting, not an OS network sandbox.

The broader Linux integration suite has its own prerequisites in [Phase 0](docs/Phase-0.md). Keep it separate from this job.
