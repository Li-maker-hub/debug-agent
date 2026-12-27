#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ -z "${PYTHON:-}" ]; then
  if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 12) else 1)' 2>/dev/null; then
    PYTHON=python3
  elif command -v python >/dev/null 2>&1 && python -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 12) else 1)' 2>/dev/null; then
    PYTHON=python
  else
    PYTHON=python3
  fi
fi
echo "[ci] python: $PYTHON"

mapfile -t dsh_files < <(find dsh -name '*.py' -not -path '*/__pycache__/*' | sort)
"$PYTHON" -m py_compile agent.py "${dsh_files[@]}"
echo "[ci] py_compile: ok"

"$PYTHON" -m unittest discover -s tests
echo "[ci] unittest: ok"

"$PYTHON" scripts/skill_lint.py
echo "[ci] skill_lint: ok"

check_clean() {
  local label="$1"
  local pattern="$2"
  shift 2
  if git grep -nE -- "$pattern" -- "$@"; then
    echo "[ci] $label gate failed: forbidden pattern found"
    exit 1
  fi
  echo "[ci] $label: clean"
}

check_clean "forbidden symbols" "choose_playbooks|_apply_web_route_budget|chosen_playbooks|route_result|require_tool_round" "." ":!CHANGELOG.md" ":!scripts/check.ps1" ":!scripts/ci.sh"
check_clean "SYSTEM_PROMPT entity names" "Johnson|SPFA|Bellman|parsed_count|BeautifulSoup|index\.json|cmd\.exe|downloads/" "dsh/prompts.py"
check_clean "README stale terms" "JevDecisionLayer|semantic_choice|select_playbooks|reroute_playbooks|research/|probe/|78 项|53/53" "README.md"

"$PYTHON" -m ruff check dsh agent.py tests scripts evals
echo "[ci] ruff: ok"
echo "[ci] all passed"