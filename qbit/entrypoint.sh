#!/bin/sh
set -eu

bool_true() {
  case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')" in
    1|true|yes|y|on) return 0 ;;
    *) return 1 ;;
  esac
}

add_arg_if_set() {
  var_name="$1"
  arg_name="$2"
  # POSIX-safe indirect expansion through eval.
  eval "value=\${$var_name:-}"
  if [ -n "$value" ]; then
    set -- "$@" "$arg_name" "$value"
  fi
}

run_once() {
  catch_magic_rss_url="http://u2-catchmagic-rss:8787/rss.xml"
  if ! bool_true "${CATCH_MAGIC:-True}" && [ -z "${QB_RSS_URL:-}" ]; then
    echo "ERROR: QB_RSS_URL is required when CATCH_MAGIC is false." >&2
    return 2
  fi
  if [ -z "${QB_PASSWORD:-}" ]; then
    echo "ERROR: QB_PASSWORD is required." >&2
    return 2
  fi

  torrent_category="${TORRENT_CATEGORY:-rss}"
  if [ -n "${CATEGORY:-}" ] && [ -z "${TORRENT_CATEGORY:-}" ]; then
    torrent_category="$CATEGORY"
  fi
  clean_category="${CLEAN_CATEGORY:-rss}"

  set -- \
    --qb-url "${QB_URL:-http://host.docker.internal:8080}" \
    --qb-user "${QB_USER:-admin}" \
    --qb-pass "${QB_PASSWORD}" \
    --save-path "${SAVE_PATH:-/downloads}" \
    --buffer "${BUFFER:-5G}" \
    --state-file "${STATE_FILE:-/state/seen.json}" \
    --max-items "${MAX_ITEMS:-10}" \
    --category "$torrent_category" \
    --tags "${TORRENT_TAGS:-rss-auto}" \
    --clean-category "$clean_category" \
    --min-ratio "${MIN_RATIO:-0.0}" \
    --keep-days "${KEEP_DAYS:-0}" \
    --delete-wait "${DELETE_WAIT:-30}" \
    --timeout "${TIMEOUT:-30}"

  if [ -n "${QB_RSS_URL:-}" ]; then
    set -- "$@" --rss-url "${QB_RSS_URL}"
  fi
  if bool_true "${CATCH_MAGIC:-True}"; then
    set -- "$@" --rss-url "$catch_magic_rss_url"
  fi

  if [ -n "${FALLBACK_SIZE:-}" ]; then set -- "$@" --fallback-size "${FALLBACK_SIZE}"; fi
  if [ -n "${INCLUDE_REGEX:-}" ]; then set -- "$@" --include-regex "${INCLUDE_REGEX}"; fi
  if [ -n "${EXCLUDE_REGEX:-}" ]; then set -- "$@" --exclude-regex "${EXCLUDE_REGEX}"; fi
  if [ -n "${AUTO_TMM:-}" ]; then set -- "$@" --auto-tmm "${AUTO_TMM}"; fi

  if bool_true "${PAUSED:-false}"; then set -- "$@" --paused; fi
  if bool_true "${CLEAN_ALL_SAVEPATHS:-false}"; then set -- "$@" --clean-all-savepaths; fi
  if bool_true "${FIRST_RUN_SKIP_EXISTING:-true}"; then set -- "$@" --first-run-skip-existing; fi

  if [ -n "${PROTECT_TAGS:-}" ]; then
    old_ifs="$IFS"
    IFS=','
    for tag in ${PROTECT_TAGS}; do
      IFS="$old_ifs"
      tag=$(printf '%s' "$tag" | sed 's/^ *//;s/ *$//')
      if [ -n "$tag" ]; then set -- "$@" --protect-tag "$tag"; fi
      IFS=','
    done
    IFS="$old_ifs"
  fi

  if bool_true "${DRY_RUN:-false}"; then
    set -- "$@" --dry-run
  else
    set -- "$@" --yes
  fi

  python3 /app/qbit_rss_space_manager.py "$@"
}

interval="${RSS_INTERVAL_SECONDS:-600}"
case "$interval" in
  ''|*[!0-9]*)
    echo "ERROR: RSS_INTERVAL_SECONDS must be a positive integer, got: $interval" >&2
    exit 2
    ;;
esac
if [ "$interval" -le 0 ]; then
  echo "ERROR: RSS_INTERVAL_SECONDS must be greater than 0." >&2
  exit 2
fi

echo "qbit-rss-space-manager started. RSS refresh interval: ${interval}s"
echo "Default save path: ${SAVE_PATH:-/downloads}; state file: ${STATE_FILE:-/state/seen.json}"

while :; do
  echo "======================================================================"
  echo "Run started at $(date -Iseconds)"
  if run_once; then
    echo "Run finished successfully at $(date -Iseconds)"
  else
    code=$?
    echo "Run failed with exit code ${code} at $(date -Iseconds)" >&2
  fi
  echo "Sleeping ${interval}s before next RSS refresh..."
  sleep "$interval"
done
