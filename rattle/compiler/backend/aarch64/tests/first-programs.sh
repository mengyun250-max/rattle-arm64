#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Optional, expensive std integration test. The 0.16+ bundle includes
# the worker and the library table. Use only trusted sources.
set -euo pipefail
cc=${1:?supply an absolute path to bin/rattle-native}
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
ulimit -c 0
base=../../../tests/first_programs
shift
if (( $# == 0 )); then set -- fraction_arithmetic sequences lunar_lander shape_report; fi
for name in "$@"; do
    [[ $name =~ ^[a-z_]+$ ]] || { echo "invalid example name" >&2; exit 2; }
    "$cc" --unproved --std "$base/$name/src/main.rt" -o "$work/$name"
    want=0
    if grep -Eq '^ +status = PANICKED,' "$base/$name/BUILD.bazel"; then want=132; fi
    status=0
    timeout 10 "$work/$name" >"$work/output" 2>"$work/err" || status=$?
    if (( status != want )); then
        echo "$name status $status, expected $want" >&2
        head -c 256 "$work/err" >&2
        exit 1
    fi
    if (( want == 132 )); then grep -q '^panicked' "$work/err"; fi
    cmp "$work/output" "$base/$name/expected.txt"
    echo "Original $name output and status $status match upstream"
done
