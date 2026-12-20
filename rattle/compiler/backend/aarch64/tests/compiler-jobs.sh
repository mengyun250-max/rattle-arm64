#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Use the stage with the original compiler thread pool and its dependencies.
set -euo pipefail
cc=$(realpath "${1:?provide path to bin/rattle-native}")
index=$(realpath "${2:?provide path to the extended compiler index}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
args=()
for lib in encoding pool memo stack walk parallel; do
    grep -qx "$lib" "$index/crates.txt"
    args+=(--extern "$lib")
done
"$cc" --unproved --std --core-index "$index" "${args[@]}" \
    tests/indexed/compiler_jobs.rt -o "$work/jobs"
status=0
timeout 12 "$work/jobs" || status=$?
echo "Compiler work queue, storage and encoding returned $status"
test "$status" = 57
