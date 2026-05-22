#!/bin/zsh
set -e

cd "$(dirname "$0")"

finish() {
  echo ""
  echo "Press Return to close."
  read -r
}
trap finish EXIT

echo "Research Memory Gmail sync and inbox ingestion"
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
research-memory sync-gmail-newsletters \
  --query "$GMAIL_QUERY" \
  --max-results "$GMAIL_LIMIT" \
  --skip-if-missing-credentials

research-memory ingest-inbox

QUALITY_LIMIT="${RESEARCH_MEMORY_QUALITY_LIMIT:-1000}"
echo ""
echo "Scoring document quality with limit ${QUALITY_LIMIT}..."
research-memory score-quality --limit "$QUALITY_LIMIT"

EMBED_LIMIT="${RESEARCH_MEMORY_EMBED_LIMIT:-500}"
if python - <<'PY'
from research_memory.config import env_value

raise SystemExit(0 if env_value("OPENAI_API_KEY", "OPENAI_KEY") else 1)
PY
then
  echo ""
  echo "Embedding missing chunks with limit ${EMBED_LIMIT}..."
  research-memory embed-chunks --limit "$EMBED_LIMIT"
else
  echo ""
  echo "Skipping embeddings: no OPENAI_KEY or OPENAI_API_KEY found."
fi

echo ""
echo "Done. Gmail sync ran first, then inbox ingestion. Use ingest.command when you want inbox ingestion without Gmail."
