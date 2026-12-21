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
export PYTHONDONTWRITEBYTECODE=1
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
# The item ids in the checked three-function fixture disambiguate the records.
target=(--symbol arm64_debit::debit --function-id 2752669733290446812)
"${check[@]}" --case control "${target[@]}" --report "$out/control.json"
python3 - "$out/control.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as report:
    negative = json.load(report)["negative"]
edges = [v for k, v in negative.items() if k.startswith("elf_back_edge_")]
if edges != [["place"], ["place"]]:
    raise SystemExit("expected independent rejections of both loop back edges")
PY
python3 tests/arm64_elf/machine.py --case forward "${target[@]}" --caller-id 14080107602950755806 \
    --elf "$elf" --checked-mir "$elf.mir" --report "$out/forward.json"
# Prove termination directly from the two counted loops before using the closed formula.
"${check[@]}" --case counted "${target[@]}" --report "$out/counted.json"
"${check[@]}" --case forward-total "${target[@]}" --caller-id 14080107602950755806 \
    --report "$out/forward-total.json"
python3 "$fixture/bad_balance.py" "$out"
"${check[@]}" --case process "${target[@]}" --caller-id 14080107602950755806 \
    --report "$out/process.json"
# Includes the entire --case debit proof and all of its negative tests.
"${check[@]}" --case charged --report "$out/total.json"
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

# A second shape has no loops and bounds the result by the second argument.
fee=tests/arm64_elf/fee
opts=(--crate-name arm64_fee --target aarch64-android --threads 2)
"$driver" build "${opts[@]}" --output "$out/fee" --antt "Lib.antt=$fee/proofs/Lib.antt" \
    "arm64_fee=$fee/src/main.rt"
"$driver" verdict --mir "${opts[@]}" --output "$out/fee.mir" "$out/fee.typed"
python3 tests/arm64_elf/machine.py --case forward-total --symbol arm64_fee::remainder \
    --function-id 4341175856596392549 --caller-id 1729615948630837418 \
    --elf "$out/fee" --checked-mir "$out/fee.mir" --report "$out/fee.json"
python3 tests/arm64_elf/machine.py --case process --symbol arm64_fee::remainder \
    --function-id 4341175856596392549 --caller-id 1729615948630837418 \
    --elf "$out/fee" --checked-mir "$out/fee.mir" --report "$out/fee-process.json"
