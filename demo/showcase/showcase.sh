#!/usr/bin/env bash
# FinSight — localhost functional showcase (interview / demo)
#
#   ./demo/showcase/showcase.sh            # fresh config store, start server, backtest report, guided tour
#   ./demo/showcase/showcase.sh --pause    # same, but wait for Enter between tour acts (present live)
#   ./demo/showcase/showcase.sh --no-tour  # just a clean server with the control plane on
#   ./demo/showcase/showcase.sh --stop     # stop the server
#
# Then open:  http://localhost:8000          (cockpit)
#             http://localhost:8000/config   (config control plane)
#
# Env: PORT (default 8000), SKIP_INSTALL=1, SKIP_TESTS=1, FINSIGHT_ADMIN_TOKEN (optional write guard)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
PORT="${PORT:-8000}"
URL="http://localhost:${PORT}"
TOUR=1
PAUSE=""

for arg in "$@"; do
  case "$arg" in
    --pause)   PAUSE="--pause" ;;
    --no-tour) TOUR="" ;;
    --stop)    exec ./demo/demo.sh --stop ;;
    -h|--help) sed -n 2,13p "$0"; exit 0 ;;
    *) echo "unknown flag: $arg" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1;36m◆ %s\033[0m\n' "$*"; }

# A showcase always starts from the v1 baseline: separate store, wiped each run.
export FINSIGHT_CONFIG_DIR="$ROOT/var/showcase-config"
export FINSIGHT_CONFIG_UI=1
rm -rf "$FINSIGHT_CONFIG_DIR"
say "Fresh config store at var/showcase-config (v1 = config/finsight.default.json)"

# Reuse the standard launcher: venv, deps, tests, server, smoke test. Offline
# so every number on screen is deterministic.
./demo/demo.sh --offline

if [[ -d .venv ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

say "Backtesting every scenario in config/candidates/ → docs/backtest/BACKTEST_REPORT.md"
python -m finsight.config_backtest --all --report docs/backtest/BACKTEST_REPORT.md --check-expectations

if [[ -n "$TOUR" ]]; then
  say "Guided tour (transcript → docs/showcase/SHOWCASE_RUN.md)"
  python demo/showcase/tour.py --url "$URL" $PAUSE --token "${FINSIGHT_ADMIN_TOKEN:-}" \
    --out docs/showcase/SHOWCASE_RUN.md
fi

say "Cockpit:        $URL"
say "Control plane:  $URL/config"
say "Script:         docs/SHOWCASE.md   ·   stop: ./demo/showcase/showcase.sh --stop"
