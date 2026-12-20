#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Optional, expensive std integration test. The 0.15+ bundle includes
# the worker and the library table. Use only trusted sources.
set -euo pipefail
cc=${1:?supply an absolute path to bin/rattle-native}
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
base=../../../tests/first_programs
shift
if (( $# == 0 )); then set -- fraction_arithmetic sequences lunar_lander shape_report; fi
for name in "$@"; do
    [[ $name =~ ^[a-z_]+$ ]] || { echo "invalid example name" >&2; exit 2; }
    "$cc" --unproved --std "$base/$name/src/main.rt" -o "$work/$name"
    timeout 10 "$work/$name" >"$work/output"
    cmp "$work/output" "$base/$name/expected.txt"
    echo "Original $name output matches upstream"
done
