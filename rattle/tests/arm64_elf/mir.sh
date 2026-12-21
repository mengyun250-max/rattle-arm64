#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run from rattle/ on AArch64 with a matching compiler and a complete SDK.
set -euo pipefail
sdk=$(realpath "${1:?supply an unpacked SDK path}")
compiler="$sdk/bin/rattle"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export RATTLE_STACK_BYTES=${RATTLE_STACK_BYTES:-67108864}
target=aarch64-android
common=(build --target "$target" --threads 2)
whole=(-O3 --whole-program --no-fallback)
check_elf() {
    # Little-endian ELF64, ET_DYN, EM_AARCH64.
    local header
    header=$(od -An -tx1 -N20 "$1" | tr -d ' \n')
    [[ "$header" = 7f454c46020101??????????????????0300b700 ]] || {
        echo "unexpected ELF header $header" >&2
        return 1
    }
}
source=arm64_clamp=tests/arm64_elf/selector/src/main.rt
clamp=(--crate-name arm64_clamp --output "$work/clamp" "$source")
"$compiler" "${common[@]}" --unproved "${whole[@]}" "${clamp[@]}"
check_elf "$work/clamp"
status=0
"$work/clamp" || status=$?
test "$status" = 7
echo 'ARM64 MIR clamp exit 7'
# Reject the checked verdict, incomplete flags and the x86 worker options.
for bad in checked per-crate profile fuel; do
    case "$bad" in
        checked) flags=(-O3 --whole-program);;
        per-crate) flags=(--unproved -O3);;
        profile) flags=(--unproved -O3 --whole-program --profile /dev/null);;
        fuel) flags=(--unproved --fuel 1);;
    esac
    if "$compiler" "${common[@]}" "${flags[@]}" "${clamp[@]}" >"$work/log" 2>&1; then
        echo "unexpected success $bad" >&2
        exit 1
    fi
    grep -q 'error: ARM64' "$work/log"
done
echo 'ARM64 option boundaries passed'
if [[ "${2:-}" = --clamp-only ]]; then exit 0; fi
args=()
for module in core os access heap global alloc std; do
    test -s "$sdk/lib/$module.rtb"
    args+=("$module=$sdk/lib/$module.rti")
done
"$compiler" "${common[@]}" --unproved "${whole[@]}" \
    --library-crates core,os,access,heap,global,alloc,std \
    --crate-name records --output "$work/records" "${args[@]}" \
    records=tests/arm64_elf/records/src/main.rt,core,std
check_elf "$work/records"
"$work/records" >"$work/fast"
"$work/records" reference >"$work/slow"
test "$(wc -l <"$work/fast")" -eq 2765
cmp "$work/fast" "$work/slow"
echo 'ARM64 whole-program MIR linked all standard libraries and matched 2765 records'
# In particular, keep descriptor pointers, TLS initialization and the
# ARM64 syscall adapters when linking the optimized crate collection.
for part in src io; do
    "$compiler" "${common[@]}" --unproved "${whole[@]}" \
        --library-crates core,os,access,heap,global,alloc,std --crate-name sample \
        --output "$work/$part" "${args[@]}" \
        "sample=tests/arm64_elf/$part/main.rt,core,std"
    check_elf "$work/$part"
    "$work/$part"
    echo "ARM64 MIR $part passed"
done
