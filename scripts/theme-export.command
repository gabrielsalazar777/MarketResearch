#!/bin/zsh
set -e

cd "$(dirname "$0")/.."

finish() {
  echo ""
  echo "Press Return to close."
  read -r
}
trap finish EXIT

echo "Research Memory shared theme export"
echo "Working directory: $(pwd)"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required. Install/start Docker Desktop, then run this again."
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  echo "Git is required. Install Git, then run this again."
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

GIT_REMOTE="${RESEARCH_MEMORY_GIT_REMOTE:-origin}"
GIT_BRANCH="${RESEARCH_MEMORY_GIT_BRANCH:-main}"
echo ""
echo "Pulling latest shared theme pack from ${GIT_REMOTE}/${GIT_BRANCH}..."
git pull --ff-only "$GIT_REMOTE" "$GIT_BRANCH"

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
research-memory db-health
research-memory migrate

ACTOR_DEFAULT="${RESEARCH_MEMORY_ACTOR:-$(git config user.name || true)}"
if [ -z "$ACTOR_DEFAULT" ]; then
  ACTOR_DEFAULT="${USER:-local-user}"
fi
echo ""
printf "Exporter name to record in the shared theme pack [${ACTOR_DEFAULT}]: "
read -r THEME_ACTOR
if [ -z "$THEME_ACTOR" ]; then
  THEME_ACTOR="$ACTOR_DEFAULT"
fi

echo ""
research-memory theme-export --actor "$THEME_ACTOR"

echo ""
if git status --short -- shared/themes/theme-pack.json | grep -q .; then
  printf "Commit and push the shared theme pack to ${GIT_REMOTE}/${GIT_BRANCH} now? [y/N] "
  read -r PUSH_THEMES
  case "$PUSH_THEMES" in
    y|Y|yes|YES)
      python scripts/commit_theme_pack.py \
        --base-dir . \
        --remote "$GIT_REMOTE" \
        --branch "$GIT_BRANCH"
      ;;
    *)
      echo "Shared theme pack was exported locally but not pushed."
      ;;
  esac
else
  echo "Shared theme pack has no uncommitted changes."
fi

echo ""
echo "Done. Local themes have been reviewed for export to the shared theme pack."
