#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Use the original proof steps, once per process. Each checks a MIR contract.
# The semantics and program statement come from the upstream Linux model.
# RATTLE_ARM64_MACHINE=1 also relates both MIR outputs to their linked code in AnTT.
# RATTLE_ARM64_BYTE=0..255 checks the parameterized main instead.
# RATTLE_ARM64_SELECT=x,y,k,yes,no checks a minimum caller with two return paths.
# It proves no general MIR-to-ELF translation theorem.
set -euo pipefail
if (( $# == 0 )); then
    echo "Run from rattle/ with the path to the complete rattle compiler" >&2
    exit 2
fi
runner=("$@")
export LC_ALL=C RATTLE_STACK_BYTES=${RATTLE_STACK_BYTES:-67108864}
if [[ -v RATTLE_ARM64_BYTE ]]; then
    if [[ ! $RATTLE_ARM64_BYTE =~ ^(0|[1-9][0-9]{0,2})$ ]] || (( RATTLE_ARM64_BYTE > 255 )); then
        echo 'RATTLE_ARM64_BYTE must be a decimal byte (0..255)' >&2
        exit 2
    fi
fi
if [[ -v RATTLE_ARM64_SELECT ]]; then
    if [[ -v RATTLE_ARM64_BYTE ]]; then
        echo 'Select one of RATTLE_ARM64_BYTE and RATTLE_ARM64_SELECT' >&2
        exit 2
    fi
    # A verified main calling minimum(a,b) and selecting either u8.
    # Never interpolate unchecked source text into the example.
    if [[ ! ${RATTLE_ARM64_SELECT:-} =~ ^(0|[1-9][0-9]{0,4}),(0|[1-9][0-9]{0,4}),(0|[1-9][0-9]{0,3}),(0|[1-9][0-9]{0,2}),(0|[1-9][0-9]{0,2})$ ]]; then
        echo 'RATTLE_ARM64_SELECT needs five canonical decimal integers x,y,k,yes,no' >&2
        exit 2
    fi
    IFS=, read -r x y k yes no <<< "$RATTLE_ARM64_SELECT"
    if (( x > 65535 || y > 65535 || k > 4095 || yes > 255 || no > 255 )); then
        echo 'Expected 16-bit x and y, 12-bit k, 8-bit yes and no' >&2
        exit 2
    fi
fi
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
    local name=$1 crate=$2 out=$3 expected=${4:-7} status=0
    local testdir="tests/arm64_elf/$name"
    local -a proof_args=("${args[@]}" --crate-name "$crate")
    local -a plain=(--crate-name "$crate" --target aarch64-android --threads 1)
    mkdir -p "$out"
    local source="${5:-$testdir/src/main.rt}"
    echo "Checking $crate"
    "${runner[@]}" theorem "${proof_args[@]}" --output "$out/main.theorem" \
        --antt "Lib.antt=$testdir/proofs/Lib.antt" "$source"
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
    "${runner[@]}" mir "${plain[@]}" --output "$out/crate.mir" "$source"
    "${runner[@]}" interpret "${plain[@]}" --output "$out/exit-status" "$out/crate.mir"
    grep -Fx "returned $expected" "$out/exit-status"
    "${runner[@]}" build --unproved "${plain[@]}" --output "$out/contract-exe" \
        "$crate=$source"
    "$out/contract-exe" || status=$?
    if [[ $status != "$expected" ]]; then
        echo "Expected exit $expected from the unproved ARM64 build, got $status" >&2
        exit 1
    fi
    echo "Verified MIR written to $out/main.mir"
}

if [[ -v RATTLE_ARM64_BYTE ]]; then
    dir="$out/byte-$RATTLE_ARM64_BYTE"
    mkdir -p "$dir"
    sed "s/ 7/ $RATTLE_ARM64_BYTE/g" tests/arm64_elf/contract/src/main.rt > "$dir/main.rt"
    check_program contract arm64_contract "$dir" "$RATTLE_ARM64_BYTE" "$dir/main.rt"
    python3 tests/arm64_elf/machine.py --case literal --elf "$dir/contract-exe" \
        --literal-mir "$dir/main.mir" --report "$dir/arm64-slice.json"
    exit
fi

if [[ -v RATTLE_ARM64_SELECT ]]; then
    expected=$(( (x < y ? x : y) == k ? yes : no ))
    dir="$out/select-$x-$y-$k-$yes-$no"
    mkdir -p "$dir"
    sed -e "s/ensures { result ≡ 7 }/ensures { result ≡ $expected }/" \
        -e "s/minimum(7, 10) == 7 { 7 } else { 1 }/minimum($x, $y) == $k { $yes } else { $no }/" \
        tests/arm64_elf/minimum/src/main.rt > "$dir/main.rt"
    check_program minimum arm64_min "$dir" "$expected" "$dir/main.rt"
    python3 tests/arm64_elf/machine.py --case selection --elf "$dir/contract-exe" \
        --selection-mir "$dir/main.mir" --report "$dir/arm64-selection.json"
    exit
fi

check_program contract arm64_contract "$out"
if [[ ${RATTLE_ARM64_MACHINE:-0} == 1 ]]; then
    check_program minimum arm64_min "$out/minimum"
    python3 tests/arm64_elf/machine.py --case contracts --mir-dir "$out" \
        --report "$out/arm64-slice.json"
fi
