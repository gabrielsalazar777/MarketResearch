# Shared timing helpers for double-click Research Memory scripts.

RM_TOTAL_START="$(date +%s)"
RM_PHASE_NAME=""
RM_PHASE_START=""

phase_start() {
  RM_PHASE_NAME="$1"
  RM_PHASE_START="$(date +%s)"
  echo ""
  echo "[$(date '+%H:%M:%S')] START: ${RM_PHASE_NAME}"
}

phase_end() {
  local ended_at elapsed
  ended_at="$(date +%s)"
  elapsed=$((ended_at - RM_PHASE_START))
  echo "[$(date '+%H:%M:%S')] DONE: ${RM_PHASE_NAME} (${elapsed}s)"
  RM_PHASE_NAME=""
  RM_PHASE_START=""
}

phase_fail() {
  if [ -n "${RM_PHASE_NAME:-}" ] && [ -n "${RM_PHASE_START:-}" ]; then
    local ended_at elapsed
    ended_at="$(date +%s)"
    elapsed=$((ended_at - RM_PHASE_START))
    echo "[$(date '+%H:%M:%S')] FAILED: ${RM_PHASE_NAME} (${elapsed}s)"
    RM_PHASE_NAME=""
    RM_PHASE_START=""
  fi
}

phase_total() {
  local label ended_at elapsed
  label="${1:-Total runtime}"
  ended_at="$(date +%s)"
  elapsed=$((ended_at - RM_TOTAL_START))
  echo ""
  echo "[$(date '+%H:%M:%S')] ${label}: ${elapsed}s"
}
