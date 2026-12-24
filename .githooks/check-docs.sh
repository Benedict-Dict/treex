#!/usr/bin/env bash
# Checks the docs of an agent-kit project. Prints one line per problem.
# Usage: check-docs.sh [--staged] [repo-root]
# Exit code: 0 = no problems, 1 = problems found, 2 = could not check.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STAGED=0
if [ "${1:-}" = --staged ]; then
  STAGED=1
  shift
fi

ROOT="${1:-}"
if [ -z "$ROOT" ]; then
  ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
fi
cd "$ROOT" || exit 2

CONF=".githooks/kit.conf"
# shellcheck source=kit-config.sh
. "$SCRIPT_DIR/kit-config.sh" || exit 2

doc_exists() {
  if [ "$STAGED" -eq 1 ]; then
    [ "$(git cat-file -t ":$1" 2>/dev/null)" = blob ]
  else
    [ -f "$1" ]
  fi
}

read_doc() {
  if [ "$STAGED" -eq 1 ]; then
    git cat-file blob ":$1"
  else
    cat "$1"
  fi
}

topic_paths() {
  local entry
  if [ "$STAGED" -eq 1 ]; then
    git ls-files --stage -z -- docs/ | while IFS= read -r -d '' entry; do
      # Only regular files in stage zero have Markdown content to check.
      case "${entry%%$'\t'*}" in
        100644\ *\ 0|100755\ *\ 0) printf '%s\0' "${entry#*$'\t'}" ;;
      esac
    done
  elif [ -d docs ]; then
    find -H docs \( -type f -o -type l \) -name '*.md' -print0
  fi
}

lines() {
  read_doc "$1" | awk 'END { print NR }'
}

AGENTS_MAX="$(conf_num AGENTS_MAX_LINES 150)"
NOTES_MAX="$(conf_num NOTES_MAX_LINES 150)"
ALWAYS_MAX="$(conf_num ALWAYS_READ_MAX_LINES 300)"

if [ "$STAGED" -eq 1 ]; then
  git rev-parse --show-toplevel >/dev/null || exit 2
fi
doc_exists AGENTS.md || exit 0

problems=0
say() {
  echo "kit: $1"
  problems=$((problems + 1))
}

a="$(lines AGENTS.md)" || exit 2
if [ "$a" -gt "$AGENTS_MAX" ]; then
  say "AGENTS.md has $a lines (limit $AGENTS_MAX)"
fi

n=0
if doc_exists docs/notes.md; then
  n="$(lines docs/notes.md)" || exit 2
  if [ "$n" -gt "$NOTES_MAX" ]; then
    say "docs/notes.md has $n lines (limit $NOTES_MAX)"
  fi
fi

total=$((a + n))
if [ "$total" -gt "$ALWAYS_MAX" ]; then
  say "always-read docs total $total lines (limit $ALWAYS_MAX)"
fi

# in_doc_map <path>: the doc map in AGENTS.md has a row whose first cell is the path.
in_doc_map() {
  read_doc AGENTS.md | KIT_DOC_PATH="$1" awk -F '|' '
    /^[[:blank:]]*\|/ {
      sub(/\r$/, "")
      cell = $2
      sub(/^[[:blank:]]+/, "", cell)
      sub(/[[:blank:]]+$/, "", cell)
      if (cell == ("`" ENVIRON["KIT_DOC_PATH"] "`")) found = 1
    }
    END { exit !found }
  '
}

# check_size_limit <file> <first-lines>: the doc states its own limit and fits into it.
check_size_limit() {
  local limit cnt
  limit="$(printf '%s\n' "$2" |
    sed -nE 's/^[[:blank:]]*[-*+][[:blank:]]+Size limit:[[:blank:]]+([1-9][0-9]*)[[:blank:]]+lines?[[:blank:]]*$/\1/p' |
    head -n 1)"
  if [ -z "$limit" ]; then
    say "$1: expected 'Size limit: N lines' with a positive limit"
    return 0
  fi
  cnt="$(lines "$1")" || return 2
  if [ "$cnt" -gt "$limit" ]; then
    say "$1 has $cnt lines (limit $limit)"
  fi
}

# check_spec <file>: a deferred task in docs/specs/ (format: docs/guide.md).
check_spec() {
  local body head_part section
  # LC_ALL=C: in other locales [a-z] can match uppercase letters.
  if ! LC_ALL=C grep -Eq '^[a-z0-9]+(-[a-z0-9]+)*\.md$' <<< "${1#docs/specs/}"; then
    say "$1: expected a kebab-case name directly in docs/specs/"
  fi
  body="$(read_doc "$1" | awk '{ sub(/\r$/, ""); print }')" || return 2
  head_part="$(awk 'NR <= 15' <<< "$body")"
  if ! grep -Eq '^[-*+][[:blank:]]+Status:[[:blank:]]+(deferred|in progress|done|dropped - [^[:blank:]].*)[[:blank:]]*$' <<< "$head_part"; then
    say "$1: expected 'Status: deferred', 'in progress', 'done' or 'dropped - <reason>'"
  fi
  for section in Goal Scope; do
    if ! grep -Eq "^## ${section}[[:blank:]]*\$" <<< "$body"; then
      say "$1: missing '## $section' section"
    fi
  done
  check_size_limit "$1" "$head_part"
}

check_topics() {
  local f field head_part specs_row_checked=0
  while IFS= read -r -d '' f; do
    [ "$STAGED" -eq 1 ] || [ -f "$f" ] || continue
    case "$f" in
      docs/notes.md|docs/guide.md|docs/ONBOARDING.md) continue ;;
      *.md) ;;
      *) continue ;;
    esac

    case "$f" in
      docs/specs/*)
        # One row covers the folder, so a new spec needs no change of the doc map.
        if [ "$specs_row_checked" -eq 0 ]; then
          specs_row_checked=1
          in_doc_map docs/specs/ || say "docs/specs/ is not listed in the AGENTS.md doc map"
        fi
        check_spec "$f" || return 2
        continue
        ;;
    esac

    in_doc_map "$f" || say "$f is not listed in the AGENTS.md doc map"

    head_part="$(read_doc "$f" | awk 'NR <= 15 { sub(/\r$/, ""); print }')" || return 2
    for field in Purpose 'Read when' 'Update when' Related; do
      if ! grep -Eq "^[[:blank:]]*[-*+][[:blank:]]+$field:[[:blank:]]+[^[:space:]]" <<< "$head_part"; then
        say "$f: missing or empty '$field:' header"
      fi
    done

    check_size_limit "$f" "$head_part" || return 2
  done
  [ "$problems" -eq 0 ]
}

topic_paths | check_topics
