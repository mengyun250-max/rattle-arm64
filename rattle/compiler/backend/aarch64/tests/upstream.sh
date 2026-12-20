#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Execute original source files from this checkout, without copying them
# into the distributed compiler package.
set -euo pipefail
compiler=${1:-${CARGO_TARGET_DIR:-target}/release/rattle-aarch64}
programs=../../../reference/tests/programs
options=../codegen/optimizing/passes/src/options.rt
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
runner=()
if [[ $(uname -m) != aarch64 ]]; then
    runner=(qemu-aarch64)
fi

run() {
    local name=$1 want=$2 status=0
    shift 2
    "$compiler" --unproved "$@" -o "$work/test"
    timeout 5 "${runner[@]}" "$work/test" || status=$?
    if [[ $status != "$want" ]]; then
        echo "$name: got $status, expected $want" >&2
        return 1
    fi
    echo "$name: exit $status"
}

for case in macros/promoted_block macros/promoted_if macros/literal_word \
    macros/internal_rules traits/one_arg_impl traits/winnow; do
    source_file=$programs/$case.rt
    want=$(sed -n 's/^\/\/= returns \([0-9]*\)$/\1/p' "$source_file")
    [[ -n $want ]]
    run "$case" "$want" "$source_file"
done

mkdir "$work/app"
ln -s "$(realpath "$options")" "$work/app/options.rt"
cat > "$work/app/main.rt" <<'RT'
mod options;
fn main() -> u8 {
    let opt = options::Options::usual();
    if opt.simplifies && opt.unrolls && opt.vectorizes && opt.doubles &&
       opt.splits_live_ranges && opt.shares_tails { 6 } else { 0 }
}
RT
run compiler/optimizing/options 6 --modules "$work/app/main.rt"
