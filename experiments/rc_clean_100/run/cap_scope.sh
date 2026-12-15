#!/bin/bash
# Run an authorized command inside a disposable, exact user-cgroup envelope.
set -euo pipefail

readonly CAP_BYTES=335544320
readonly SWAP_BYTES=0

fail() {
    printf 'cap_scope: %s\n' "$*" >&2
    exit 125
}

# A requested CPU list can be spelled 2,3 or 2-3. Compare normalized sets.
normalized_cpus() {
    [[ $1 =~ ^[0-9]+(-[0-9]+)?(,[0-9]+(-[0-9]+)?)*$ ]] || return 1
    LC_ALL=C /usr/bin/awk -v spec="$1" 'BEGIN {
        n = split(spec, rows, ",")
        for (i = 1; i <= n; i++) {
            m = split(rows[i], pair, "-")
            lo = pair[1] + 0
            hi = m == 2 ? pair[2] + 0 : lo
            if (hi < lo || hi > 65535) exit 1
            for (j = lo; j <= hi; j++) seen[j] = 1
            if (hi > max) max = hi
        }
        sep=""
        for (j = 0; j <= max; j++) if (seen[j]) { printf "%s%d", sep, j; sep="," }
        printf "\n"
    }'
}

cpu_allowed() {
    LC_ALL=C /usr/bin/awk '/^Cpus_allowed_list:/ {print $2; found=1} END {exit !found}' "/proc/$$/status"
}

scalar() {
    local line
    IFS= read -r line < "$1" || return 1
    printf '%s\n' "$line"
}

snapshot() {
    local phase=$1 current peak
    current=$(scalar "$cg/memory.current") || fail "cannot read memory.current ($phase)"
    peak=$(scalar "$cg/memory.peak") || fail "cannot read memory.peak ($phase)"
    [[ $current =~ ^[0-9]+$ && $peak =~ ^[0-9]+$ ]] || fail "invalid memory counter ($phase)"
    printf '%s\n' "$current" > "$out/memory.current.$phase"
    printf '%s\n' "$peak" > "$out/memory.peak.$phase"
    /usr/bin/cat -- "$cg/memory.events" > "$out/memory.events.$phase" || fail "cannot read memory.events ($phase)"
    /usr/bin/cat -- "$cg/cpu.stat" > "$out/cpu.stat.$phase" || fail "cannot read CPU counters ($phase)"
    if [[ -r "$cg/cpu.max" ]]; then /usr/bin/cat -- "$cg/cpu.max" > "$out/cpu.max.$phase"; else printf "unavailable\n" > "$out/cpu.max.$phase"; fi
    [[ -s $out/memory.events.$phase ]] || fail "missing memory.events data ($phase)"
}

check_limits() {
    mem=$(scalar "$cg/memory.max") || fail "memory.max unavailable"
    swap=$(scalar "$cg/memory.swap.max") || fail "memory.swap.max unavailable"
    [[ $mem == "$CAP_BYTES" && $swap == "$SWAP_BYTES" ]] || fail "scope memory limits do not match"
}

inside() {
    [[ $# -ge 6 ]] || fail "wrong internal scope arguments"
    local out=$1 wanted=$2 unit=$3 budget=$4
    shift 4
    [[ $1 == -- ]] || fail "missing command boundary"
    shift
    local hierarchy controllers relative='' cg='' mem swap wanted_set actual actual_set
    local start_uptime end_uptime start_epoch end_epoch spare rc
    while IFS=: read -r hierarchy controllers candidate; do
        if [[ $hierarchy == 0 && -z $controllers ]]; then relative=$candidate; break; fi
    done < "/proc/$$/cgroup"
    [[ $relative == /*/"$unit" && $relative != *'/../'* ]] || fail "not in the requested transient cgroup v2 scope"
    export RC_EXPECTED_CGROUP="0::$relative"
    cg="/sys/fs/cgroup$relative"
    [[ -d $cg ]] || fail "cgroup directory unavailable"
    check_limits
    wanted_set=$(normalized_cpus "$wanted") || fail "invalid requested CPU list"
    actual=$(cpu_allowed) || fail "cannot read scope CPU affinity"
    actual_set=$(normalized_cpus "$actual") || fail "unrecognized effective CPU list"
    [[ $wanted_set == "$actual_set" ]] || fail "effective CPU affinity differs from requested set"
    printf '%s\n' "$cg" > "$out/cgroup.path"
    printf '%s\n' "$mem" > "$out/memory.max"
    printf '%s\n' "$swap" > "$out/memory.swap.max"
    printf '%s\n' "$actual" > "$out/cpu.allowed_list"
    snapshot before
    printf 'verified\n' > "$out/scope.verified"

    # proc uptime is a monotonic boot-clock counter with centisecond resolution.
    read -r start_uptime spare < /proc/uptime
    start_epoch=$EPOCHREALTIME
    printf '%s\n' "$start_uptime" > "$out/timing.start_uptime_seconds"
    printf '%s\n' "$start_epoch" > "$out/timing.start_epoch_seconds"
    if [[ $budget == external ]]; then
        if "$@"; then rc=0; else rc=$?; fi
    else
        if /usr/bin/timeout --signal=TERM --kill-after=1s -- "$budget" "$@"; then
            rc=0
        else
            rc=$?
        fi
    fi
    # Keep the wrapper alive in the scope until all final counters are captured.
    end_epoch=$EPOCHREALTIME
    read -r end_uptime spare < /proc/uptime
    printf '%s\n' "$rc" > "$out/command.exit_code"
    printf '%s\n' "$end_uptime" > "$out/timing.end_uptime_seconds"
    printf '%s\n' "$end_epoch" > "$out/timing.end_epoch_seconds"
    LC_ALL=C /usr/bin/awk -v a="$start_uptime" -v b="$end_uptime" \
        'BEGIN { if(b<a)exit 1; printf "%.2f\n", b-a }' > "$out/timing.elapsed_seconds"
    check_limits
    printf '%s\n' "$mem" > "$out/memory.max.after"
    printf '%s\n' "$swap" > "$out/memory.swap.max.after"
    actual=$(cpu_allowed) || fail "cannot read final CPU affinity"
    actual_set=$(normalized_cpus "$actual") || fail "unrecognized final CPU list"
    [[ $wanted_set == "$actual_set" ]] || fail "effective CPU affinity changed"
    printf '%s\n' "$actual" > "$out/cpu.allowed_list.after"
    snapshot after
    LC_ALL=C /usr/bin/awk '
        NF != 2 || $1 !~ /^[a-z_]+$/ || $2 !~ /^[0-9]+$/ {bad=1; next}
        NR==FNR { if($1 in start) bad=1; start[$1]=$2; next }
        { if(!($1 in start) || ($1 in seen) || $2<start[$1]) bad=1
          seen[$1]=1; printf "%s %.0f\n", $1, $2-start[$1] }
        END { for (k in start) if(!(k in seen)) bad=1; exit bad }
    ' "$out/memory.events.before" "$out/memory.events.after" > "$out/memory.events.delta" \
        || fail "memory.events counters were not comparable"
    printf 'recorded\n' > "$out/scope.complete"
    return "$rc"
}

main() {
    if [[ ${1:-} == --_inside ]]; then
        shift
        inside "$@"
        return
    fi
    [[ $# -ge 3 ]] || fail "usage: cap_scope.sh OUTDIR CPU_LIST command [args...]"
    local out=$1 wanted=$2 budget=${CAP_SCOPE_TIMEOUT_SECONDS:-external}
    local script unit launch_exit cmd_exit
    shift 2
    [[ $out != '' && $out != / && ! -L $out ]] || fail "invalid or symlinked output path"
    normalized_cpus "$wanted" >/dev/null || fail "invalid CPU_LIST"
    if [[ $budget != external ]]; then
        [[ $budget =~ ^[0-9]+([.][0-9]+)?$ ]] || fail "invalid CAP_SCOPE_TIMEOUT_SECONDS"
        LC_ALL=C /usr/bin/awk -v b="$budget" 'BEGIN { exit !(b>0 && b<=3600) }' \
            || fail "timeout must be in (0, 3600] seconds"
        [[ -x /usr/bin/timeout ]] || fail "GNU timeout unavailable"
    fi
    [[ -x /usr/bin/systemd-run && -x /usr/bin/taskset ]] || fail "systemd-run or taskset unavailable"
    [[ -r /sys/fs/cgroup/cgroup.controllers ]] || fail "cgroup v2 unavailable"
    if [[ ! -d $out ]]; then /usr/bin/mkdir -m 700 -- "$out" || fail "cannot create output directory"; fi
    out=$(/usr/bin/realpath -e -- "$out") || fail "cannot resolve output directory"
    shopt -s nullglob dotglob
    local files=("$out"/*)
    (( ${#files[@]} == 0 )) || fail "output directory must be empty"
    script=$(/usr/bin/realpath -e -- "${BASH_SOURCE[0]}") || fail "cannot resolve wrapper path"
    unit="dot-rc-cap-$UID-$$-$RANDOM-$RANDOM.scope"
    printf '%s\n' "$unit" > "$out/scope.unit"
    printf '%s\n' "$wanted" > "$out/cpu.requested_list"
    printf '%s\n' "$budget" > "$out/deadline.seconds"

    # Use an existing user-session bus if the launcher lacked the usual variables.
    if [[ -z ${XDG_RUNTIME_DIR:-} && -S /run/user/$UID/bus ]]; then
        export XDG_RUNTIME_DIR="/run/user/$UID"
    fi
    if /usr/bin/systemd-run --user --scope --quiet --collect --unit="$unit" \
         --property="MemoryMax=$CAP_BYTES" --property="MemorySwapMax=$SWAP_BYTES" \
         --property=MemoryAccounting=yes -- \
         /usr/bin/taskset --cpu-list "$wanted" /bin/bash "$script" \
         --_inside "$out" "$wanted" "$unit" "$budget" -- "$@"; then
        launch_exit=0
    else
        launch_exit=$?
    fi
    printf '%s\n' "$launch_exit" > "$out/launcher.exit_code"
    [[ -f $out/scope.verified && -f $out/scope.complete && -f $out/command.exit_code ]] \
        || fail "transient scope unavailable or incomplete; do not treat as a capped result"
    cmd_exit=$(scalar "$out/command.exit_code") || fail "invalid recorded command exit"
    [[ $launch_exit == "$cmd_exit" ]] || fail "systemd and command exit statuses differ"
    return "$launch_exit"
}
main "$@"
