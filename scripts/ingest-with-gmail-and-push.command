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

echo "Research Memory Gmail sync, inbox ingestion, and processed-evidence push"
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

if [ -n "$RESEARCH_MEMORY_GMAIL_QUERY" ]; then
  GMAIL_QUERY="$RESEARCH_MEMORY_GMAIL_QUERY"
  GMAIL_DAYS=""
else
  GMAIL_DAYS_DEFAULT="${RESEARCH_MEMORY_GMAIL_DAYS:-2}"
  echo ""
  printf "How many days back should Gmail sync query? [${GMAIL_DAYS_DEFAULT}]: "
  read -r GMAIL_DAYS
  if [ -z "$GMAIL_DAYS" ]; then
    GMAIL_DAYS="$GMAIL_DAYS_DEFAULT"
  fi
  if ! [[ "$GMAIL_DAYS" =~ '^[0-9]+$' ]] || [ "$GMAIL_DAYS" -lt 1 ]; then
    echo "Please enter a whole number of days, such as 2, 5, or 14."
    exit 1
  fi
  GMAIL_QUERY="from:noreply@news.bloomberg.com newer_than:${GMAIL_DAYS}d"
fi

GMAIL_LIMIT="${RESEARCH_MEMORY_GMAIL_MAX_RESULTS:-25}"
echo ""
if [ -n "$GMAIL_DAYS" ]; then
  echo "Syncing Gmail newsletters for the last ${GMAIL_DAYS} day(s) when OAuth credentials are available..."
else
  echo "Syncing Gmail newsletters with RESEARCH_MEMORY_GMAIL_QUERY when OAuth credentials are available..."
fi
phase_start "Sync Gmail newsletters"
if ! research-memory sync-gmail-newsletters \
  --query "$GMAIL_QUERY" \
  --max-results "$GMAIL_LIMIT" \
  --skip-if-missing-credentials; then
  echo ""
  echo "Gmail sync failed; continuing with local inbox ingestion."
  echo "Run this command again after Gmail authorization is refreshed."
fi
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
echo "Committing and pushing shareable processed files..."
phase_start "Commit and push processed evidence"
python scripts/commit_processed_from_log.py \
  --log "$LATEST_LOG" \
  --base-dir . \
  --remote "${RESEARCH_MEMORY_GIT_REMOTE:-origin}" \
  --branch "${RESEARCH_MEMORY_GIT_BRANCH:-main}"
phase_end

echo ""
echo "Done. Gmail sync ran first, then inbox ingestion, then shareable processed evidence was pushed."
echo ""
phase_start "Print X Article candidates"
research-memory article-candidates-from-log "$LATEST_LOG"
phase_end
phase_total "Total ingestion runtime"
