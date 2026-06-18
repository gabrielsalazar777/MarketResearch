#!/bin/zsh
set -e

cd "$(dirname "$0")/.."
. scripts/phase_timing.zsh

finish() {
  echo ""
  echo "Press Return to close."
  read -r
}
trap 'phase_fail; finish' EXIT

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

if [ "${RESEARCH_MEMORY_ALLOW_CUSTOM_DB:-0}" != "1" ]; then
  export RESEARCH_MEMORY_DATABASE_URL="postgresql://research_memory:research_memory@localhost:54329/research_memory"
fi
echo "Using Research Memory DB: ${RESEARCH_MEMORY_DATABASE_URL}"

phase_start "Start local Docker database"
DB_IMAGE="marketresearch/research-memory-db:pg16-pgvector-age"
COMPOSE_BUILD_ARGS=()
if [ "${RESEARCH_MEMORY_REBUILD_DB:-0}" = "1" ]; then
  echo "Rebuilding the Research Memory DB image because RESEARCH_MEMORY_REBUILD_DB=1."
  COMPOSE_BUILD_ARGS=(--build)
elif ! docker image inspect "$DB_IMAGE" >/dev/null 2>&1; then
  echo "First-time setup: building the Research Memory DB image. This may download Docker packages once."
  COMPOSE_BUILD_ARGS=(--build)
else
  echo "Starting local DB without rebuilding the image. Set RESEARCH_MEMORY_REBUILD_DB=1 to rebuild."
fi

if command -v docker-compose >/dev/null 2>&1; then
  export DOCKER_CONFIG="${TMPDIR:-/tmp}/marketresearch-docker-config"
  mkdir -p "$DOCKER_CONFIG"
  if [ ! -f "$DOCKER_CONFIG/config.json" ]; then
    printf '{"auths":{}}\n' > "$DOCKER_CONFIG/config.json"
  fi
  docker-compose up -d "${COMPOSE_BUILD_ARGS[@]}"
else
  docker compose up -d "${COMPOSE_BUILD_ARGS[@]}"
fi
phase_end

phase_start "Prepare Python environment"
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
phase_end

phase_start "Database health, migrations, and preflight"
research-memory db-health
research-memory migrate
DOCS_BEFORE="$(python scripts/docker_document_count.py)"
python scripts/verify_inbox_ingest.py --preflight --current "$DOCS_BEFORE"
phase_end

EMBED_LIMIT="${RESEARCH_MEMORY_EMBED_LIMIT:-500}"
QUALITY_LIMIT="${RESEARCH_MEMORY_QUALITY_LIMIT:-1000}"
LANGUAGE_LIMIT="${RESEARCH_MEMORY_LANGUAGE_LIMIT:-10000}"
TRANSLATION_LIMIT="${RESEARCH_MEMORY_TRANSLATION_LIMIT:-500}"
TRANSLATION_EMBED_LIMIT="${RESEARCH_MEMORY_TRANSLATION_EMBED_LIMIT:-500}"
phase_start "Sync shared evidence pipeline"
research-memory sync-shared-evidence \
  --repo-dir . \
  --base-dir . \
  --skip-migrate \
  --language-limit "$LANGUAGE_LIMIT" \
  --quality-limit "$QUALITY_LIMIT" \
  --translation-limit "$TRANSLATION_LIMIT" \
  --translation-embed-limit "$TRANSLATION_EMBED_LIMIT" \
  --embed-limit "$EMBED_LIMIT"
phase_end

phase_start "Verify shared evidence sync"
DOCS_AFTER="$(python scripts/docker_document_count.py)"
python scripts/verify_inbox_ingest.py --update --current "$DOCS_AFTER"
phase_end

echo ""
echo "Done. Shared processed evidence from main has been synced into the local database."
phase_total "Total shared sync runtime"
