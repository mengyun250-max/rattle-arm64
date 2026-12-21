#!/usr/bin/env bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
# Run from rattle/ after arm64-elf.sh compiler, using its real object, std and
# assembler crates. The stage0 Mac test still has its own stand-ins.
set -euo pipefail
export RATTLE_STACK_BYTES=${RATTLE_STACK_BYTES:-67108864}
target=${RATTLE_TARGET:-aarch64-android}
default="$PWD/build/$target"
if [[ ${RATTLE_RESUME:-0} == 1 ]]; then
    default+=-resume-v1
fi
work=$(realpath "${RATTLE_WORK:-$default}")
store=${RATTLE_STORE:-"$work/store"}
if [[ ${RATTLE_RESUME:-0} == 1 ]]; then
    store="$work/.arm64-resume-v1/$target/store"
    exec 9>>"$work/.arm64-resume-v1/lock"
    flock -n 9 || { echo "Another ARM64 build is running" >&2; exit 1; }
fi
seed=$(realpath "${RATTLE_SEED:?set RATTLE_SEED to the ARM64 compiler}")
testdir=compiler/backend/arm64/assembler/tests/stage0
# Use the keyed store so a matching compiler build only needs to compile
# the test itself. compiler.json and library.json stay unchanged.
graph="$work/assembler-test.crates"
cat "$work/compiler.crates" > "$graph"
printf 'asmcheck %s/%s/app/main.rt core assembler object std\n' "$PWD" "$testdir" >> "$graph"
python3 tools/arm64-port/W8.4/selfbuild.py build --rattle "$PWD" \
    --crates "$graph" --stage1 "$seed" --store "$store" \
    --target asmcheck --relative-sources --compile-target "$target" --jobs "${JOBS:-2}" --link
exe=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["linked"])' \
    "$store/last-build.json")
status=0
"$exe" || status=$?
if [[ $status -ne 42 ]]; then
    echo "ARM64 assembler test expected 42, got $status" >&2
    exit 1
fi
echo 'ARM64 assembler passed (39 instructions, 5 fixups, joined code and stack forwarding)'
