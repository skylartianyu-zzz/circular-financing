#!/usr/bin/env bash
# Switch the scheduled data refresh on or off, or run it now.
#
#   scripts/refresh_mode.sh status          show current settings and last runs
#   scripts/refresh_mode.sh auto            weekly runs + manual runs allowed
#   scripts/refresh_mode.sh manual          manual runs only (default)
#   scripts/refresh_mode.sh off             nothing runs
#   scripts/refresh_mode.sh budget 5        USD cap for each scheduled run
#   scripts/refresh_mode.sh run [budget]    start a maintenance run now
#
# Requires the GitHub CLI (gh) logged in with access to this repository.
set -euo pipefail
cmd="${1:-status}"
case "$cmd" in
  auto|manual|off)
    gh variable set REFRESH_MODE --body "$cmd"
    echo "REFRESH_MODE=$cmd" ;;
  budget)
    gh variable set MAINTENANCE_BUDGET_USD --body "${2:?usage: budget <usd>}"
    echo "MAINTENANCE_BUDGET_USD=$2" ;;
  run)
    gh workflow run refresh.yml -f mode=maintenance -f budget_usd="${2:-5}"
    echo "Started. Follow with: gh run watch" ;;
  status)
    echo "REFRESH_MODE=$(gh variable get REFRESH_MODE 2>/dev/null || echo 'unset (= manual)')"
    echo "MAINTENANCE_BUDGET_USD=$(gh variable get MAINTENANCE_BUDGET_USD 2>/dev/null || echo 'unset (= 5)')"
    gh run list --workflow refresh.yml --limit 5 || true ;;
  *)
    sed -n '2,12p' "$0"; exit 1 ;;
esac
