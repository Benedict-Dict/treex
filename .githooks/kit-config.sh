# shellcheck shell=bash
# Shared agent-kit guard configuration reader.

conf_get() {
  local value=
  if [ -f "$CONF" ]; then
    value="$(awk -v key="$1" '
      index($0, key "=") == 1 {
        value = substr($0, length(key) + 2)
        sub(/#.*/, "", value)
        sub(/^[[:space:]]+/, "", value)
        sub(/[[:space:]]+$/, "", value)
      }
      END { print value }
    ' "$CONF")"
  fi
  printf '%s\n' "${value:-$2}"
}

conf_num() {
  local value
  value="$(conf_get "$1" "$2")"
  case "$value" in
    ''|*[!0-9]*) value="$2" ;;
  esac
  if ! [ "$value" -ge 0 ] 2>/dev/null; then
    value="$2"
  fi
  printf '%s\n' "$value"
}
