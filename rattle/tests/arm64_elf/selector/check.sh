#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run from rattle/ with the matching full SDK on PATH.
set -euo pipefail
if (( $# > 1 )); then
    echo "Usage: bash tests/arm64_elf/selector/check.sh [new-output-directory]" >&2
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
export PYTHONDONTWRITEBYTECODE=1
driver=${RATTLE:-rattle}
root=tests/arm64_elf

check_function() {
    local name=$1 crate=$2 fixture="$root/$3" mode=$4
    shift 4
    local elf="$out/$name" src="$fixture/src/main.rt"
    if [[ ! -f "$src" ]]; then src="$fixture/main.rt"; fi
    local opts=(--target aarch64-android --crate-name "$crate" --threads 2)
    "$driver" build "${opts[@]}" --output "$elf" --antt "Lib.antt=$fixture/proofs/Lib.antt" "$crate=$src"
    "$driver" verdict --mir "${opts[@]}" --output "$elf.mir" "$elf.typed"
    python3 "$root/machine.py" --case "$mode" --symbol "$crate::$name" \
        --elf "$elf" --checked-mir "$elf.mir" --report "$elf.json" "$@"
    if [[ $(uname -m) == aarch64 && $(uname -s) == Linux ]]; then
        local status=0
        "$elf" || status=$?
        if (( status != 7 )); then
            echo "$name expected native exit 7, got $status" >&2
            exit 1
        fi
        echo "$name native exit 7"
    fi
}

check_function tag arm64_tag tag total --negative
check_function gap arm64_gap gap total --negative
check_function shift arm64_shift shift total
check_function minimum arm64_min minimum total
check_function clamp arm64_clamp selector total
# The conditional theorem still applies. Here the strict add has only
# a source contract and no guard in the MIR, so total must refuse it.
check_function plus arm64_plus increment selector
python3 - "$root" "$out" <<'PY'
import json
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from machine import expect_mismatch, verify_integer

out = Path(sys.argv[2])
negative = json.loads((out / "tag.json").read_text(encoding="utf-8"))["negative"]
for opcode in ("movz", "movn", "orr_mask", "movk"):
    hits = [v for k, v in negative.items() if k.startswith(f"elf_{opcode}_")]
    if hits != [["place"]]:
        raise SystemExit(f"expected a word rejection for {opcode}")
with tempfile.TemporaryDirectory() as tmp:
    try:
        verify_integer("total", out / "plus", out / "plus.mir", Path(tmp), None, False,
                       "arm64_plus::plus")
    except ValueError as exc:
        if "rejected:user" not in str(exc):
            raise
        if expect_mismatch(Path(tmp) / "src", "A64Candidate") != ["initialized"]:
            raise SystemExit("expected rejection at the static safety proof")
    else:
        raise SystemExit("unguarded strict addition was accepted as total")
print("Unguarded addition rejected at initialized")
PY
