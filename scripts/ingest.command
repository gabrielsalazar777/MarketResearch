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

echo "Research Memory inbox ingestion"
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

RUN_STARTED_AT="$(python - <<'PY'
from datetime import datetime, timezone

print(datetime.now(timezone.utc).isoformat())
PY
)"

phase_start "Ingest local inbox"
research-memory ingest-inbox --skip-migrate --hide-article-candidates
phase_end

phase_start "Verify inbox ingest"
DOCS_AFTER="$(python scripts/docker_document_count.py)"
LATEST_LOG="$(ls -t data/logs/ingest-inbox-*.json 2>/dev/null | head -1)"
python scripts/verify_inbox_ingest.py --before "$DOCS_BEFORE" --after "$DOCS_AFTER" --log "$LATEST_LOG"
phase_end

LANGUAGE_LIMIT="${RESEARCH_MEMORY_LANGUAGE_LIMIT:-10000}"
echo "Detecting languages with limit ${LANGUAGE_LIMIT}..."
phase_start "Detect languages"
research-memory detect-languages --limit "$LANGUAGE_LIMIT" --ingested-since "$RUN_STARTED_AT"
phase_end

QUALITY_LIMIT="${RESEARCH_MEMORY_QUALITY_LIMIT:-1000}"
echo "Scoring document quality with limit ${QUALITY_LIMIT}..."
phase_start "Score document quality"
research-memory score-quality --limit "$QUALITY_LIMIT" --ingested-since "$RUN_STARTED_AT"
phase_end

HAS_OPENAI=0
if python - <<'PY'
from research_memory.config import env_value

raise SystemExit(0 if env_value("OPENAI_API_KEY", "OPENAI_KEY") else 1)
PY
then
  HAS_OPENAI=1
fi

TRANSLATION_LIMIT="${RESEARCH_MEMORY_TRANSLATION_LIMIT:-500}"
if [ "$HAS_OPENAI" = "1" ]; then
  echo "Translating missing non-English chunks with limit ${TRANSLATION_LIMIT}..."
  phase_start "Translate missing non-English chunks"
  if ! research-memory translate-missing --limit "$TRANSLATION_LIMIT" --ingested-since "$RUN_STARTED_AT"; then
    echo "Translation failed; continuing after preserving completed ingestion."
  fi
  phase_end
else
  echo ""
  echo "Skipping translations: no OPENAI_KEY or OPENAI_API_KEY found."
fi

echo "Syncing graph projection..."
phase_start "Sync graph projection"
research-memory graph-sync
phase_end

EMBED_LIMIT="${RESEARCH_MEMORY_EMBED_LIMIT:-500}"
if [ "$HAS_OPENAI" = "1" ]; then
  echo "Embedding missing chunks with limit ${EMBED_LIMIT}..."
  phase_start "Embed original chunks"
  research-memory embed-chunks --limit "$EMBED_LIMIT" --ingested-since "$RUN_STARTED_AT"
  phase_end
else
  echo ""
  echo "Skipping embeddings: no OPENAI_KEY or OPENAI_API_KEY found."
fi

TRANSLATION_EMBED_LIMIT="${RESEARCH_MEMORY_TRANSLATION_EMBED_LIMIT:-500}"
if [ "$HAS_OPENAI" = "1" ]; then
  echo "Embedding translated chunks with limit ${TRANSLATION_EMBED_LIMIT}..."
  phase_start "Embed translated chunks"
  if ! research-memory embed-translations --limit "$TRANSLATION_EMBED_LIMIT" --ingested-since "$RUN_STARTED_AT"; then
    echo "Translation embedding failed; continuing after preserving completed ingestion."
  fi
  phase_end
fi

echo ""
echo "Done. Drop future tweet JSON files into inbox/tweets, Markdown articles or X Article export JSON files into inbox/articles, PDFs into inbox/pdfs, or newsletter .eml files into inbox/newsletters and run this again."
echo ""
phase_start "Print X Article candidates"
research-memory article-candidates-from-log "$LATEST_LOG"
phase_end
phase_total "Total ingestion runtime"
