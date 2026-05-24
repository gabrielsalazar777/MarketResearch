#!/bin/zsh
set -e

cd "$(dirname "$0")"

finish() {
  echo ""
  echo "Press Return to close."
  read -r
}
trap finish EXIT

echo "Research Memory shared evidence sync"
echo "Working directory: $(pwd)"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required. Install/start Docker Desktop, then run this again."
  exit 1
fi

PYTHON_BIN=""
for candidate in python3.12 python3.11 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" - <<'PY'
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY
    then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "Python 3.10 or newer is required. Install Python 3.12, then run this again."
  exit 1
fi

if command -v docker-compose >/dev/null 2>&1; then
  export DOCKER_CONFIG="${TMPDIR:-/tmp}/marketresearch-docker-config"
  mkdir -p "$DOCKER_CONFIG"
  if [ ! -f "$DOCKER_CONFIG/config.json" ]; then
    printf '{"auths":{}}\n' > "$DOCKER_CONFIG/config.json"
  fi
  docker pull pgvector/pgvector:pg16-trixie || true
  docker-compose up -d
else
  docker compose up -d
fi

if [ ! -d ".venv" ]; then
  "$PYTHON_BIN" -m venv .venv
fi

. .venv/bin/activate
python - <<'PY'
import sys
if sys.version_info < (3, 10):
    raise SystemExit("Existing .venv is older than Python 3.10. Delete .venv and rerun.")
PY
python -m pip install -e .

EMBED_LIMIT="${RESEARCH_MEMORY_EMBED_LIMIT:-500}"
QUALITY_LIMIT="${RESEARCH_MEMORY_QUALITY_LIMIT:-1000}"
research-memory sync-shared-evidence \
  --repo-dir . \
  --base-dir . \
  --quality-limit "$QUALITY_LIMIT" \
  --embed-limit "$EMBED_LIMIT"

echo ""
echo "Done. Shared processed evidence from main has been synced into the local database."
