#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Original Rattle theorem and typing, checked ARM64 build from the very
# same .typed file, interpreter and native exit. Also replay from MIR
# and ELF with standalone AnTT when asked. Requires the full driver.
# RATTLE_ARM64_MACHINE=1 includes the helper-call case and independent replay.
# RATTLE_ARM64_BYTE=0..255 checks a parameterized main instead.
# RATTLE_ARM64_SELECT=x,y,k,yes,no checks either path of a minimum caller.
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
    RATTLE_ARM64_EMIT_CERTIFICATE=1 "${runner[@]}" build "${proof_args[@]}" \
        --output "$out/contract-exe" "$out/main.typed"
    # The interpreter reads per-crate MIR. The verifier writes a whole program.
    "${runner[@]}" mir "${plain[@]}" --output "$out/crate.mir" "$source"
    "${runner[@]}" interpret "${plain[@]}" --output "$out/exit-status" "$out/crate.mir"
    grep -Fx "returned $expected" "$out/exit-status"
    "$out/contract-exe" || status=$?
    if [[ $status != "$expected" ]]; then
        echo "Expected exit $expected from the checked ARM64 build, got $status" >&2
        exit 1
    fi
    if [[ ${RATTLE_ARM64_MACHINE:-0} == 1 || -v RATTLE_ARM64_BYTE || -v RATTLE_ARM64_SELECT ]]; then
        python3 tests/arm64_elf/machine.py --case checked --elf "$out/contract-exe" \
            --checked-mir "$out/main.mir" --certificate "$out/contract-exe.certificate.antt" \
            --report "$out/arm64-slice.json"
    fi
    echo "Checked $out/main.mir and $out/contract-exe"
}

if [[ -v RATTLE_ARM64_BYTE ]]; then
    dir="$out/byte-$RATTLE_ARM64_BYTE"
    mkdir -p "$dir"
    sed "s/ 7/ $RATTLE_ARM64_BYTE/g" tests/arm64_elf/contract/src/main.rt > "$dir/main.rt"
    check_program contract arm64_contract "$dir" "$RATTLE_ARM64_BYTE" "$dir/main.rt"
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
    exit
fi

check_program contract arm64_contract "$out"
if [[ ${RATTLE_ARM64_MACHINE:-0} == 1 ]]; then
    check_program minimum arm64_min "$out/minimum"
fi
