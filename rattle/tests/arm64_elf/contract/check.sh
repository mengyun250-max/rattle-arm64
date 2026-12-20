#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Use the original proof steps, once per process. Each checks a MIR contract.
# The semantics and program statement come from the upstream Linux model.
# RATTLE_ARM64_MACHINE=1 also checks two linked code slices in AnTT.
# It proves no general MIR-to-ELF translation theorem.
set -euo pipefail
if (( $# == 0 )); then
    echo "Run from rattle/ with the path to the complete rattle compiler" >&2
    exit 2
fi
runner=("$@")
export LC_ALL=C RATTLE_STACK_BYTES=${RATTLE_STACK_BYTES:-67108864}
out=${RATTLE_CHECK_DIR:-"$PWD/build/arm64-contract"}
mkdir -p "$out"
if [[ ! -s build/compiler/proving/logic-hashes/src/lib.rt || ! -e build/call-table/src/Lib.antt ]]; then
    echo "Run bootstrap/arm64-elf.sh prepare from rattle/ first" >&2
    exit 2
fi
# The first 37 libraries are fixed by the compiler. Four more provide the
# proof checker. Include the upstream Linux host statements for the verdict.
sed -En '/name = "(compiler_logic|stated_logic|logic)"/,/^\)/ s|.*"//(.*)": "(.*)",|\1 \2|p' bazel/BUILD.bazel |
    sed 's|^antt:std|antt/lib|; s|^antt:native|antt/lib/native|; s|^antt:reals|antt/lib/reals|; s|^antt:text|antt/lib/native-text|; s|^antt:|antt/port/|; s|^logic/linux/table|build/call-table|' > "$out/inputs"
echo 'logic/linux/host RattleLinuxHost' >> "$out/inputs"
args=(--threads 1 --target aarch64-android --logic-hashes "$out/hashes")
while read -r dir name; do
    mapfile -t files < <(find -L "$dir/src" -name '*.antt' -printf '%P\n' | sort)
    bash bazel/hash_library.sh "$name" "$dir/src" "${files[@]}"
    args+=(--logic "$name=$PWD/$dir/src")
done < "$out/inputs" > "$out/hashes"
"${runner[@]}" logic --crate-name logic "${args[@]}" --output "$out/checked"
args+=(--checked-logic "$out/checked")

check_program() {
    local name=$1 crate=$2 out=$3 status=0
    local testdir="tests/arm64_elf/$name"
    local -a proof_args=("${args[@]}" --crate-name "$crate")
    local -a plain=(--crate-name "$crate" --target aarch64-android --threads 1)
    mkdir -p "$out"
    echo "Checking $crate"
    "${runner[@]}" theorem "${proof_args[@]}" --output "$out/main.theorem" \
        --antt "Lib.antt=$testdir/proofs/Lib.antt" "$testdir/src/main.rt"
    "${runner[@]}" typing "${proof_args[@]}" --output "$out/main.typed" "$out/main.theorem"
    "${runner[@]}" verdict --mir "${proof_args[@]}" --output "$out/main.mir" "$out/main.typed"
    test -s "$out/main.mir"
    if "${runner[@]}" verdict "${proof_args[@]}" --output "$out/unverified-exe" "$out/main.typed" > "$out/guard.log" 2>&1; then
        echo 'The ARM64 target must reject an unsupported machine-code verdict' >&2
        exit 1
    fi
    grep -F 'no ARM64 machine-code theorem' "$out/guard.log"
    test ! -e "$out/unverified-exe"
    # The interpreter reads per-crate MIR. The verifier writes a whole program.
    "${runner[@]}" mir "${plain[@]}" --output "$out/crate.mir" "$testdir/src/main.rt"
    "${runner[@]}" interpret "${plain[@]}" --output "$out/exit-status" "$out/crate.mir"
    grep -Fx 'returned 7' "$out/exit-status"
    "${runner[@]}" build --unproved "${plain[@]}" --output "$out/contract-exe" \
        "$crate=$testdir/src/main.rt"
    if [[ ${RATTLE_ARM64_MACHINE:-0} == 1 ]]; then
        python3 tests/arm64_elf/machine.py --case "$name" --elf "$out/contract-exe" \
            --report "$out/arm64-slice.json"
    fi
    "$out/contract-exe" || status=$?
    if [[ $status != 7 ]]; then
        echo "Expected exit 7 from the unproved ARM64 build, got $status" >&2
        exit 1
    fi
    echo "Verified MIR written to $out/main.mir"
}

check_program contract arm64_contract "$out"
if [[ ${RATTLE_ARM64_MACHINE:-0} == 1 ]]; then
    check_program minimum arm64_min "$out/minimum"
fi
