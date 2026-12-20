#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run in the AArch64 backend directory in a complete upstream source tree.
set -euo pipefail
cc=$(realpath "${1:?provide path to bin/rattle-native}")
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
test -f ../../limits/src/lib.rt
test -f ../../base/src/lib.rt
"$cc" --unproved --std --crate limits=../../limits/src/lib.rt,std \
    --crate base=../../base/src/lib.rt,std,limits \
    tests/indexed/compiler_base.rt -o "$scratch/base"
status=0
timeout 5 "$scratch/base" || status=$?
echo "The upstream base and limits crates returned $status"
test "$status" = 62
