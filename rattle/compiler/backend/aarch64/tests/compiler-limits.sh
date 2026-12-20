#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run in the AArch64 backend directory in a complete upstream source tree.
set -euo pipefail
cc=$(realpath "${1:?provide path to bin/rattle-native}")
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
test -f ../../limits/src/lib.rt
"$cc" --unproved --std --crate limits=../../limits/src/lib.rt,std \
    tests/indexed/compiler_limits.rt -o "$scratch/limits"
status=0
timeout 5 "$scratch/limits" || status=$?
echo "CompilationConfig in the upstream compiler/limits crate returned $status"
test "$status" = 61
