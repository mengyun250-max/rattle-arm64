#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run in rattle/ after an ARM64 library build. Emit matching whole-program MIR.
set -euo pipefail
work=$(realpath "${RATTLE_WORK:-build/aarch64-android}")
compiler=${1:-"$work/rattle-musl"}
lib=${2:-"$work/lib"}
graph="$work/library.crates"
test -s "$graph"
test -x "$compiler"
export RATTLE_STACK_BYTES=${RATTLE_STACK_BYTES:-67108864}
args=(--target "${RATTLE_TARGET:-aarch64-android}" --threads "${RATTLE_MIR_THREADS:-2}"
      --library-crates core,os,access,heap,global,alloc,std)
tmp=$(mktemp -d "$lib/.bodies.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
while read -r name root dependencies; do
    test -f "$lib/$name.rti"
    test -f "$lib/$name.rtc"
    inputs=()
    for dep in $dependencies; do
        inputs+=(--interface "$lib/$dep.rti" --codegen-interface "$lib/$dep.rtc")
    done
    # Keep the source paths exactly as they were in the interface step.
    source_file=${root#"$PWD"/}
    test -f "$source_file"
    echo "ARM64 MIR $name"
    "$compiler" bodies "${args[@]}" --crate-name "$name" --output "$tmp/$name.rtb" \
        "${inputs[@]}" "$source_file"
    test -s "$tmp/$name.rtb"
done < "$graph"
for name in core os access heap global alloc std; do
    test -s "$tmp/$name.rtb"
done
for name in core os access heap global alloc std; do
    install -m 644 "$tmp/$name.rtb" "$lib/$name.rtb"
done
