#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Build a reusable core name index from a source checkout. No target code
# generation or proof of either backend is part of indexing a source library.
set -euo pipefail
shopt -s inherit_errexit
if [[ $# -lt 2 || $# -gt 3 || $1 != --unproved ]]; then
    echo 'usage: tools/core-index.sh --unproved NEW_INDEX_DIRECTORY [--alloc|--std]' >&2
    exit 2
fi
names=(core)
case ${3:-} in
    '') ;;
    --alloc) names+=(os access heap global alloc) ;;
    --std) names+=(os access heap global alloc std) ;;
    *) echo 'expected --alloc or --std' >&2; exit 2 ;;
esac
tools=$(cd "$(dirname "$0")" && pwd -P)
root=$(cd "$tools/../../../.." && pwd -P)
out=$(realpath -m "$2")
here="$root/reference/stage0"
stage="$here/stage0.sh"
export WORK="$out.work" JOBS=${JOBS:-1}
INDEX_ANTT=$(realpath -e "$(command -v "${ANTT:-antt}")")
export INDEX_ANTT ANTT="$tools/index-antt.sh" LC_ALL=C
manifest="$WORK/core.crates"

# Refuse to mix results across revisions of the inputs. WORK can be
# reused after interruption. Keep its ownership private to this build.
if [[ -e $out ]]; then echo "index already exists: $out" >&2; exit 1; fi
if [[ ! -d $WORK ]]; then
    mkdir -pm 700 "$WORK"
elif [[ ! -f $WORK/inputs.sha256 ]]; then
    echo "not an index working directory: $WORK" >&2
    exit 1
fi
hash=$(
    cd "$root"
    {
        sha256sum "$stage" "$INDEX_ANTT" "$tools/core-index.sh" bootstrap/modules.sh
        inputs=()
        for name in "${names[@]}"; do
            inputs+=("library/$name/src" "library/$name/BUILD.bazel")
        done
        find -L "${inputs[@]}" reference logic antt/lib -type f \
            \( -name '*.rt' -o -name '*.antt' -o -name 'antt-project.json' -o -name 'BUILD.bazel' \) -print0 |
            sort -z | xargs -0 sha256sum
        printf '%s\n' "${SEARCH_DEPTH:-}" "${MAX_MACRO_DEPTH:-}" "${MAX_TYPE_DEPTH:-}"
    } | sha256sum
)
if [[ -e $WORK/inputs.sha256 && $(cat "$WORK/inputs.sha256") != "$hash" ]]; then
    echo 'different core or toolchain inputs, choose a fresh index path' >&2
    exit 1
fi
printf '%s\n' "$hash" > "$WORK/inputs.sha256"
for name in "${names[@]}"; do
    deps=$(sed -En 's|^ *(deps = \[)?"//library/([a-z_]+)".*|\2|p' "$root/library/$name/BUILD.bazel" | xargs)
    echo "$name $root/library/$name/src/lib.rt $deps"
done > "$manifest"
"$root/reference/mounts/generate.sh" --check
"$root/bootstrap/mounts/generate.sh"

# Reuse the upstream projection of source to Named, with no copies of the
# syntax, macro and name resolution algorithms. Check the slice boundaries
# in case a rebase changes the layout of stage0.sh.
sed -n '/^mkdir -p .*WORK/,/^source .*modules.sh"$/p; /^# Writes "104 /,/^echo .*define Every Items/p' \
    "$stage" > "$WORK/naming.sh"
grep -q '^source .*modules.sh"$' "$WORK/naming.sh"
grep -q '^echo .*define Every Items' "$WORK/naming.sh"
if grep -Eq 'assemble.sh|^# MIR,|^rm ' "$WORK/naming.sh"; then
    echo 'stage0.sh structure changed' >&2
    exit 1
fi
# shellcheck disable=SC1090
source "$WORK/naming.sh"
python3 "$tools/compact_index.py" "$WORK" "$out" "${names[@]}"
echo "core index: $out"
