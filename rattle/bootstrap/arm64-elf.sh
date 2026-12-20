#!/usr/bin/env bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
# ARM64 ELF build using bootstrap/steps.sh, the original Rattle compiler and
# the dependency scheduler from punnerud/rattle. Run from rattle/.
set -euo pipefail

case ${RATTLE_RESUME:-0} in
    0) ;;
    1) exec python3 bootstrap/arm64_resume.py "${1:?expected an ARM64 build step}" ;;
    *) echo "RATTLE_RESUME must be 0 or 1" >&2; exit 2 ;;
esac
action=${1:?use prepare, bootstrap, compiler, or library}
export RATTLE_TARGET=${RATTLE_TARGET:-aarch64-android}
case $RATTLE_TARGET in
    aarch64-android|aarch64-linux) ;;
    *) echo "Choose aarch64-android or aarch64-linux" >&2; exit 2 ;;
esac
work=${RATTLE_WORK:-"$PWD/build/$RATTLE_TARGET"}
mkdir -p "$work"
work=$(realpath "$work")
source bootstrap/steps.sh
unset UNPROVED
export RATTLE_STACK_BYTES=${RATTLE_STACK_BYTES:-67108864}
jobs=${JOBS:-3}
library=core,os,access,heap,global,alloc,std

# AnTT's worker count is independent of the compilation process count.
if [[ $action == prepare ]]; then
    antt() {
        command antt "$@" -j 1 --memory-limit "${ANTT_MEMORY:-5100MiB}" --arena-nodes 48000000
    }
    generate_sources
    exit
fi

seed=$(realpath "${RATTLE_SEED:?set RATTLE_SEED to an ARM64 Rattle executable}")
[[ -x $seed ]]
for input in backend/abi/tables/listings proving/logic-hashes cli/source-hash; do
    if [[ ! -s build/compiler/$input/src/lib.rt ]]; then
        echo "Run bootstrap/arm64-elf.sh prepare first" >&2
        exit 1
    fi
done
# Keep the file format version tied to the same sources as bootstrap.sh.
hash_compiler | compiler/cli/source-hash/quote.sh > "$work/hash.rt"
cmp -s "$work/hash.rt" build/compiler/cli/source-hash/src/lib.rt ||
    cp "$work/hash.rt" build/compiler/cli/source-hash/src/lib.rt

case $action in
    bootstrap) top=compiler/cli/bootstrap; export UNPROVED=1 ;;
    compiler)  top=compiler/cli/rattle ;;
    library)   top=library/std ;;
    *) echo "Unknown build step $action" >&2; exit 2 ;;
esac

# The list contains no compiler options. It is the dependency graph used by
# the standard bootstrap, with the A64 assembler substituted by steps.sh.
graph="$work/$action.crates"
for crate in $(crates "$top"); do
    printf '%s %s' "$(name "$crate")" "$PWD/$(root "$crate")"
    for dep in $(dependencies "$crate"); do
        printf ' %s' "$(name "$dep")"
    done
    printf '\n'
done > "$graph"

store=${RATTLE_STORE:-"$work/store"}
resume_options=()
if [[ -n ${RATTLE_PROGRESS_SECONDS:-} ]]; then
    resume_options=(--progress-seconds "$RATTLE_PROGRESS_SECONDS" --retry-failed --rebuild-stale)
fi
python3 tools/arm64-port/W8.4/selfbuild.py build --rattle "$PWD" \
    --crates "$graph" --stage1 "$seed" --store "$store" \
    --relative-sources --compile-target "$RATTLE_TARGET" --jobs "$jobs" --link "${resume_options[@]}"
cp "$store/last-build.json" "$work/$action.json"

# Select an artifact by its key, even if multiple generations are cached.
artifact() {
    python3 - "$work/$action.json" "$store" "$@" <<'PY'
import json, pathlib, sys
manifest = json.load(open(sys.argv[1]))
if len(sys.argv) == 3:
    print(manifest["linked"])
else:
    name, kind = sys.argv[3:]
    print(pathlib.Path(sys.argv[2]) / "crates" / name / manifest["keys"][name] / (name + "." + kind))
PY
}
case $action in
    bootstrap)
        install -m 755 "$(artifact)" "$work/rattle-bootstrap"
        ;;
    compiler)
        install -m 644 "$(artifact)" "$work/rattle.o"
        read -ra row <<<"$(grep '^antt ' "$graph")"
        inputs=()
        for d in "${row[@]:2}"; do
            inputs+=(--interface "$(artifact "$d" interface)"
                     --codegen-interface "$(artifact "$d" codegen-interface)")
        done
        "$seed" shims --target "$RATTLE_TARGET" --library-crates "$library" \
            --crate-name antt --output "$work/antt.shims" "${inputs[@]}" "${row[1]#"$PWD"/}"
        ;;
    library)
        mkdir -p "$work/lib"
        for d in ${library//,/ }; do
            install -m 644 "$(artifact "$d" interface)" "$work/lib/$d.rti"
            install -m 644 "$(artifact "$d" codegen-interface)" "$work/lib/$d.rtc"
            install -m 644 "$(artifact "$d" object)" "$work/lib/$d.rto"
        done
        ;;
esac
