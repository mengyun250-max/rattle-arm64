#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run from rattle/ with the full SDK on the path. Keep reports if an
# output directory is supplied. Never execute an externally supplied ELF.
set -euo pipefail
if (( $# > 1 )); then
    echo "Usage: bash tests/arm64_elf/control/check.sh [new-output-directory]" >&2
    exit 2
fi
if (( $# )); then
    mkdir -- "$1"
    out=$(realpath -- "$1")
else
    out=$(mktemp -d)
    trap 'rm -rf -- "$out"' EXIT
fi
export RATTLE_STACK_BYTES=${RATTLE_STACK_BYTES:-67108864}
fixture=tests/arm64_elf/control
driver=${RATTLE:-rattle}
opts=(--crate-name arm64_debit --target aarch64-android --threads 2)
elf="$out/debit"
RATTLE_ARM64_EMIT_CERTIFICATE=1 "$driver" build "${opts[@]}" --output "$elf" \
    --antt "Lib.antt=$fixture/proofs/Lib.antt" --antt "Invariants.antt=$fixture/proofs/Invariants.antt" \
    "arm64_debit=$fixture/src/main.rt"
"$driver" verdict --mir "${opts[@]}" --output "$elf.mir" "$elf.typed"
"$driver" mir "${opts[@]}" --output "$out/crate.mir" "$fixture/src/main.rt"
"$driver" interpret "${opts[@]}" --output "$out/status" "$out/crate.mir"
grep -Fx "returned 7" "$out/status"

check=(python3 tests/arm64_elf/machine.py --elf "$elf" --checked-mir "$elf.mir" --negative)
"${check[@]}" --case control --symbol arm64_debit::debit --report "$out/control.json"
python3 - "$out/control.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as report:
    negative = json.load(report)["negative"]
edges = [v for k, v in negative.items() if k.startswith("elf_back_edge_")]
if edges != [["place"], ["place"]]:
    raise SystemExit("expected independent rejections of both loop back edges")
PY
"${check[@]}" --case debit --report "$out/total.json"
"${check[@]}" --case checked --certificate "$elf.certificate.antt" --report "$out/checked.json"
if [[ $(uname -m) == aarch64 && $(uname -s) == Linux ]]; then
    status=0
    "$elf" || status=$?
    if (( status != 7 )); then
        echo "Expected native exit 7, got $status" >&2
        exit 1
    fi
    echo "Native exit 7"
fi
