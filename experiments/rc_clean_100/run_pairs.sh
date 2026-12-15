#!/bin/bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"
export LC_ALL=C

if [[ ! -d out || -L out ]]; then
 printf '%s\n' 'Create an empty, non-symlink output directory.' >&2
 exit 2
fi
shopt -s nullglob dotglob
entries=(out/*)
if (( ${#entries[@]} != 0 )); then
 printf '%s\n' 'Refusing to reuse a nonempty output directory.' >&2
 exit 2
fi
SRC=$(realpath "$1")
test "$(cat /sys/devices/system/cpu/cpu2/topology/thread_siblings_list)" = '2,14'
test "$(cat /sys/devices/system/cpu/cpu3/topology/thread_siblings_list)" = '3,15'
for pair in 1 2; do
 if [[ "$pair" == 1 ]]; then slots=(1 2); else slots=(2 1); fi
 for n in "${slots[@]}"; do
  key="$pair-$n"
  echo "START $key $(date -Iseconds)"
  cat /proc/loadavg > "out/$key.host-load.before"
  CAP_SCOPE_TIMEOUT_SECONDS=247 "$ROOT/run/cap_scope.sh" "$ROOT/out/$key-cap" 2,3 \
    /usr/bin/python3 -BI "$ROOT/run/pool.py" --source "$SRC" --inputs "$ROOT/inputs" --output "$ROOT/out/$key" --slots "$n" --seconds 240
  cat /proc/loadavg > "out/$key.host-load.after"
  unit=$(cat "out/$key-cap/scope.unit")
  state=''
  for i in {1..20}; do
   state=$(systemctl --user show -p LoadState --value "$unit")
   [[ "$state" = not-found ]] && break
   sleep 0.05
  done
  printf '%s\n' "$state" > "out/$key-cap/scope.loadstate.final"
  test "$state" = not-found
  echo "END $key $(date -Iseconds)"
 done
done
