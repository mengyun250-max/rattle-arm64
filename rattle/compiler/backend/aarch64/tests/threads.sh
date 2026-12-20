#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# A single translation of each source drives both instruction selectors.
set -euo pipefail
ulimit -c 0
cc=$(realpath "${1:?provide path to bin/rattle-aarch64}")
seed=$(realpath "${2:?provide path to bin/rattle-a64-seed}")
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT

for f in threads clocks; do
    "$cc" --unproved --emit-wire "examples/$f.rt" > "$tmp/$f.mir"
done

"$cc" --unproved --emit-wire tests/retire.rt > "$tmp/retire.mir"

reject() {
    printf '%s\n' "$1" > "$tmp/error.mir"
    if "$cc" --unproved "${args[@]}" --from-wire "$tmp/error.mir" -o "$tmp/test" \
            >"$tmp/log" 2>&1; then
        echo "accepted malformed TLS data" >&2
        exit 1
    fi
    cmp "$tmp/test" "$tmp/saved"
}

for backend in rust rattle; do
    args=()
    if [[ $backend == rattle ]]; then args=(--codegen "$seed"); fi
    for pair in threads:42 clocks:43; do
        "$cc" --unproved "${args[@]}" --from-wire "$tmp/${pair%:*}.mir" -o "$tmp/test"
        status=0
        timeout 8 "$tmp/test" || status=$?
        echo "$backend ${pair%:*} $status"
        test "$status" = "${pair#*:}"
    done
    "$cc" --unproved "${args[@]}" --from-wire "$tmp/retire.mir" -o "$tmp/retire-$backend"
    cp "$tmp/test" "$tmp/saved"
    # Reject nonzero initializers, pointers into TLS from statics, and
    # objects exceeding the 16 MiB TLS limit. Preserve an existing output.
    main='1 1 0 0 8 0 0 2 1 8 42 0'
    reject "4 0 1 2 64 0 9 $main"
    reject "4 0 2 2 64 4 0 364 3 0 0 $main"
    reject "4 0 1 2 502 16777217 8 4 $main"
done
python3 tests/retire.py "$tmp/retire-rust" "$tmp/retire-rattle"
echo 'Both selectors passed the Linux thread, clock and rejected-input checks'
