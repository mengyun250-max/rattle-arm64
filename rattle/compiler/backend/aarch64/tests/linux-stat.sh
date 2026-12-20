#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Usage: bash tests/linux-stat.sh /path/to/rattle-aarch64 /path/to/rattle-a64-seed
set -euo pipefail
rust=$(realpath "${1:?provide path to rattle-aarch64}")
seed=$(realpath "${2:?provide path to rattle-a64-seed}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
# Only core can declare system calls. Keep the test declarations private.
mkdir -p "$work/core" "$work/fixtures"
cat runtime/core.rt tests/linux-stat-core.rt > "$work/core/lib.rt"
"$rust" --unproved --crate "core=$work/core/lib.rt" --emit-wire tests/linux-stat.rt > "$work/check.mir"
"$rust" --unproved --from-wire "$work/check.mir" -o "$work/rust"
"$seed" < "$work/check.mir" > "$work/native"
chmod 700 "$work/native"
cd "$work/fixtures"
printf 'A\000B\377\n' > data
ln data other
ln -s data alias
for backend in rust native; do
    status=0
    timeout 5 "$work/$backend" || status=$?
    echo "$backend file ABI, position, links and directory calls returned $status"
    test "$status" = 0
    test ! -e scratch
done
