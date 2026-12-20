#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# From the backend checkout, extend a trusted --std index with upstream compiler crates.
# Every new crate is named by upstream stage0 before any bodies are demanded.
set -euo pipefail
shopt -s inherit_errexit
umask 077
if [[ $# -ne 3 || $1 != --unproved ]]; then
    echo "usage: tools/compiler-index.sh --unproved TRUSTED_STD_OR_SYNTAX_INDEX NEW_DIRECTORY" >&2
    exit 2
fi
base=$(realpath -e -- "$2")
out=$(realpath -m -- "$3")
if [[ -e $out || -L $out ]]; then echo "output already exists" >&2;exit 1;fi
std=(core os access heap global alloc std)
syntax=(limits base syntax)
if cmp -s <(printf '%s\n' "${std[@]}") "$base/crates.txt"; then
    extra=0
    names=("${syntax[@]}")
    dirs=(limits base syntax)
elif cmp -s <(printf '%s\n' "${std[@]}" "${syntax[@]}") "$base/crates.txt"; then
    extra=1
    names=(encoding pool memo stack walk parallel expansion)
    dirs=(encoding pool base/memo base/stack base/walk pool/parallel syntax/expand)
else
    echo "expected a standard or syntax index" >&2
    exit 1
fi
script=$(realpath -e "$0")
tools=$(dirname "$script")
root=$(cd "$tools/../../../.." && pwd -P)
here="$root/reference/stage0"
stage="$here/stage0.sh"
export WORK="$out.work" JOBS=${JOBS:-1}
INDEX_ANTT=$(realpath -e "$(command -v "${ANTT:-antt}")")
export INDEX_ANTT ANTT="$tools/index-antt.sh" LC_ALL=C
manifest="$WORK/compiler.crates"
if [[ ! -d $WORK ]]; then
    mkdir -pm700 -- "$WORK"
elif [[ ! -f $WORK/inputs.sha256 || -L $WORK ]]; then
    echo "not a private index working directory" >&2
    exit 1
fi
hash=$(
    cd "$root"
    {
        printf '%s\0' "${MAX_TYPE_DEPTH:-DEFAULT_TYPE_DEPTH}" "${SEARCH_DEPTH:-DEFAULT_SEARCH_DEPTH}" \
            "${MAX_MACRO_DEPTH:-DEFAULT_MACRO_DEPTH}"
        sha256sum "$stage" "$here/imports" "$INDEX_ANTT" "$base"/{src/Every.antt,antt-project.json,crates.txt} bootstrap/modules.sh \
            "$tools/compact_index.py" "$tools/index-antt.sh" "$tools/extend_compiler.py" "$script"
        src=()
        for dir in "${dirs[@]}"; do src+=("compiler/$dir/src"); done
        find -L "${src[@]}" reference logic antt/lib -type f \
            \( -name '*.rt' -o -name '*.antt' -o -name 'antt-project.json' \) -print0 |
            sort -z | xargs -0 sha256sum
    } | sha256sum
)
if [[ -e $WORK/inputs.sha256 && $(cat "$WORK/inputs.sha256") != "$hash" ]]; then
    echo "changed inputs, choose a fresh output directory" >&2; exit 1
fi
printf '%s\n' "$hash" > "$WORK/inputs.sha256"
# The upstream manifest is space-separated. Keep absolute paths out of
# its fields so a checkout in a directory containing spaces still works.
ln -sfnT "$root/compiler" "$WORK/sources"
if ((extra)); then
    cat > "$manifest" <<'MANIFEST'
encoding sources/encoding/src/lib.rt std limits base
pool sources/pool/src/lib.rt std limits
memo sources/base/memo/src/lib.rt std
stack sources/base/stack/src/lib.rt std limits
walk sources/base/walk/src/lib.rt std limits base
parallel sources/pool/parallel/src/lib.rt std limits base pool
expansion sources/syntax/expand/src/lib.rt std limits base encoding syntax
MANIFEST
else
    cat > "$manifest" <<'MANIFEST'
limits sources/limits/src/lib.rt std
base sources/base/src/lib.rt std limits
syntax sources/syntax/src/lib.rt std limits base
MANIFEST
fi
# The index writer relies on the order of the manifest, including aliases.
diff -u <(printf '%s\n' "${names[@]}") <(cut -d' ' -f1 "$manifest")
"$root/reference/mounts/generate.sh" --check
"$root/bootstrap/mounts/generate.sh"
mkdir -p "$WORK/src"
cp "$base/src/Every.antt" "$WORK/src/Baseline.antt"
grep -qx 'pub mod Baseline' "$WORK/src/Lib.antt" 2>/dev/null || echo 'pub mod Baseline' >> "$WORK/src/Lib.antt"

# Reuse the parser and name resolver without running the x86 backend.
sed -n '/^mkdir -p .*WORK/,/^source .*modules.sh"$/p; /^# Writes "104 /,/^echo .*define Every Items/p' "$stage" \
    | sed 's/^every=.*crates=()$/every="Baseline.earlier" items=Baseline crates=(Baseline)/' > "$WORK/naming.sh"
grep -q '^source .*modules.sh"$' "$WORK/naming.sh"
grep -q '^every="Baseline.earlier" items=Baseline crates=(Baseline)$' "$WORK/naming.sh"
grep -q '^echo .*define Every Items' "$WORK/naming.sh"
if grep -Eq 'assemble.sh|^# MIR,|^rm ' "$WORK/naming.sh"; then
    echo "stage0.sh changed, check the naming slice" >&2
    exit 1
fi
# shellcheck disable=SC1090
source "$WORK/naming.sh"
python3 -B "$tools/extend_compiler.py" "$base" "$WORK" "$out" "${names[@]}"
