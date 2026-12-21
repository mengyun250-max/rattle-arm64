#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run from rattle/ with a full driver built from this branch.
set -euo pipefail
if (( $# > 1 )); then
    echo "Usage: bash tests/arm64_elf/process/check.sh [new-output-directory]" >&2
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
export RATTLE_ARM64_EMIT_CERTIFICATE=1
driver=${RATTLE:-rattle}
root=tests/arm64_elf
opts=(--target aarch64-android --threads 2)

check_program() {
    local name=$1 crate=$2 source=$3 proofs=$4 mode=${5:-process}
    local file="$out/$name" args=(--crate-name "$2" "${opts[@]}")
    local f status=0 modules=() extra=()
    if [[ $name == chain ]]; then extra=(--invocation "$root/chain/invocation.json"); fi
    for f in "$proofs"/*.antt; do modules+=(--antt "${f##*/}=$f"); done
    RATTLE_ARM64_PROOF="$mode" "$driver" build "${args[@]}" --output "$file" \
        "${modules[@]}" "$crate=$source"
    "$driver" verdict --mir "${args[@]}" --output "$file.mir" "$file.typed"
    python3 "$root/machine.py" --case "$mode" --elf "$file" --checked-mir "$file.mir" \
        --certificate "$file.certificate.antt" "${extra[@]}" --report "$file.json"
    # This fixture has 2^64 MIR loop restarts. Never execute it.
    if [[ $name == long ]]; then return; fi
    "$driver" mir "${args[@]}" --output "$file.crate" "$source"
    "$driver" interpret "${args[@]}" --output "$file.status" "$file.crate"
    grep -Fx "returned 7" "$file.status"
    if [[ $(uname -m) == aarch64 && $(uname -s) == Linux ]]; then
        "$file" || status=$?
        if (( status != 7 )); then echo "$name native exit $status" >&2; exit 1; fi
        echo "$name native exit 7"
        if [[ $name == chain ]]; then
            status=0
            python3 "$root/process/inputs.py" "$out" native || status=$?
            if (( status != 7 )); then echo "ticket profile exit $status" >&2; exit 1; fi
            echo "ticket profile native exit 7"
        fi
    fi
}

check_program debit arm64_debit "$root/control/src/main.rt" "$root/control/proofs"
check_program fee arm64_fee "$root/fee/src/main.rt" "$root/fee/proofs"
check_program drain arm64_drain "$root/drain/src/main.rt" "$root/drain/proofs"
check_program tag arm64_tag "$root/tag/src/main.rt" "$root/tag/proofs"
check_program plus arm64_plus "$root/increment/main.rt" "$root/increment/proofs"
check_program chain arm64_chain "$root/chain/src/main.rt" "$root/chain/proofs" chain
python3 "$root/process/inputs.py" "$out"
python3 "$root/process/boundaries.py" "$out"

# Identical typed inputs must yield identical ELF bytes.
args=("${opts[@]}" --crate-name arm64_debit)
RATTLE_ARM64_PROOF=replay "$driver" verdict "${args[@]}" --output "$out/replay" "$out/debit.typed"
cmp "$out/debit" "$out/replay"
python3 "$root/machine.py" --case checked --elf "$out/replay" --checked-mir "$out/debit.mir" \
    --certificate "$out/replay.certificate.antt" --report "$out/replay.json"

refuse() {
    local name=$1 mode=$2 input=$3 pattern=$4
    local args=("${opts[@]}" --crate-name "${5:-arm64_debit}")
    if RATTLE_ARM64_PROOF="$mode" "$driver" verdict "${args[@]}" --output "$out/$name" \
            "$input" >"$out/$name.log" 2>&1; then
        echo "Expected $name to be refused" >&2
        exit 1
    fi
    grep -Fq "$pattern" "$out/$name.log"
    test ! -e "$out/$name"
    test ! -e "$out/$name.certificate.antt"
    echo "Refused $name without emitting an executable"
}
refuse unknown typo "$out/debit.typed" 'RATTLE_ARM64_PROOF must be replay, process or chain'

# total on the concrete argument only: a chain verdict may not fall back
# to a process verdict or a replay of this well-behaved call.
refuse partial chain "$out/plus.typed" 'ARM64 machine certificate failed' arm64_plus
grep -Fq 'expected type `false ≡ true`' "$out/partial.log"

proof_root=${RATTLE_ARM64_SDK:-"$(dirname "$(dirname "$(realpath "$(command -v "$driver")")")")/share/verify"}
cp -R "${RATTLE_ARM64_PROOFS:-$proof_root/machine}" "$out/modified"
# Integrity checks must cover the raw semantics as well as both bridge libraries.
for library in A64Semantics/Screen RattleBehavior/Behavior A64Behavior/Startup; do
    path="$out/modified/$library.antt"
    cp "$path" "$out/original.antt"
    chmod u+w "$path"
    printf '\n-- mutation\n' >>"$path"
    RATTLE_ARM64_PROOFS="$out/modified" refuse "changed-${library%%/*}" process "$out/debit.typed" \
        "missing or changed ARM64 proof library ${library%%/*}"
    mv -f "$out/original.antt" "$path"
done

# Change only the invocation. Re-run all contracts and type checks.
sed 's/charged(11, 2, 3) == 6/charged(11, 4294967296, 4294967295) == 11/' \
    "$root/control/src/main.rt" > "$out/long.rt"
grep -Fq 'charged(11, 4294967296, 4294967295) == 11' "$out/long.rt"
check_program long arm64_debit "$out/long.rt" "$root/control/proofs"
RATTLE_ARM64_PROOF=chain "$driver" verdict "${args[@]}" --output "$out/long-chain" "$out/long.typed"
cmp "$out/long" "$out/long-chain"
python3 "$root/machine.py" --case chain --elf "$out/long-chain" --checked-mir "$out/long.mir" \
    --certificate "$out/long-chain.certificate.antt" --report "$out/long-chain.json"
# The deepest active frames depend on static layout, even for 2^64 restarts.
python3 - "$out" <<'CHECK'
import json
import sys
from pathlib import Path

for case, expected in (("chain", (384, 496)), ("long-chain", (288, 400))):
    report = Path(sys.argv[1]) / f"{case}.json"
    data = json.loads(report.read_text())["arm64"]
    if (data["stack_bytes"], data["frame_bytes"]) != expected:
        raise SystemExit(f"unexpected stack requirement in {case}")
CHECK
# Establish the exact loop count and saturation law on this very ELF.
python3 "$root/machine.py" --case charged --elf "$out/long" --checked-mir "$out/long.mir" \
    --report "$out/long-charged.json"
refuse exhausted replay "$out/long.typed" 'ARM64 machine certificate failed'
grep -Fq 'TypeMismatch' "$out/exhausted.log"
grep -Fq 'A64Check.Exit.observe' "$out/exhausted.log"
