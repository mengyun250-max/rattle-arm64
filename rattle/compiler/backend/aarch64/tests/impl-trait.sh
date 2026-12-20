#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# From the ARM64 backend directory. Run against a local driver or bundle.
set -euo pipefail
cc=${1:-${CARGO_TARGET_DIR:-target}/release/rattle-aarch64}
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
runner=()
if [[ $(uname -m) != aarch64 ]]; then runner=(qemu-aarch64); fi

run() {
    local code=0 want=$1
    shift
    "$cc" --unproved "$@" -o "$work/run"
    timeout 5 "${runner[@]}" "$work/run" || code=$?
    [[ $code == "$want" ]] || { echo "got $code, expected $want" >&2; exit 1; }
}
reject() {
    if "$cc" --unproved "$work/$1.rt" -o "$work/run" 2>"$work/diagnostic"; then
        echo "unexpected acceptance of $1" >&2
        exit 1
    fi
    grep -Fq "$2" "$work/diagnostic" || { head -c 320 "$work/diagnostic"; exit 1; }
    cmp "$work/saved" "$work/run"
}
run 48 examples/impl_args.rt
run 102 examples/impl_result.rt
mkdir -p "$work/library" "$work/client"
cat >"$work/library/lib.rt" <<'RT'
pub trait Pack { type Qty; fn qty(&self) -> Self::Qty; }
struct Record { n: u8 }
impl Pack for Record {
    type Qty = u8;
    fn qty(&self) -> u8 { self.n }
}
impl Record { fn qty(&self) -> u8 { 2 } }
pub fn create(n: u8) -> impl Pack<Qty = u8> { Record { n } }
RT
cat >"$work/client/main.rt" <<'RT'
use cargo::{Pack, create};
fn value(p: &impl Pack<Qty = u8>) -> u8 { p.qty() }
fn main() -> u8 {
    let v = create(34);
    value(&v) + v.qty()
}
RT
run 68 --crate "cargo=$work/library/lib.rt" "$work/client/main.rt"
echo "Distinct parameters, method resolution and cross-crate associated types passed"

cp "$work/run" "$work/saved"
s=examples/impl_result.rt
sed 's/pair(\&sheet, \&roll, 3)/pair(\&sheet, \&3u8, 3)/' examples/impl_args.rt >"$work/argument.rt"
sed 's/read(\&parcel) + parcel.weight()/parcel.units/' "$s" >"$work/field.rt"
sed 's/Parcel { units }/units/' "$s" >"$work/missing.rt"
sed 's/let parcel =/let parcel: Parcel =/' "$s" >"$work/ascribe.rt"
sed '/^fn main()/,$d' "$s" >"$work/mix.rt"
cat >>"$work/mix.rt" <<'RT'
fn other(units: u8) -> impl Weight { Parcel { units } }
fn both<T: Weight>(a: T, b: T) -> u8 { a.weight() + b.weight() }
fn main() -> u8 { both(send(17), other(6)) }
RT
reject argument "bound doesn't hold"
reject field "no such field"
reject missing "does not implement its declared bounds"
reject ascribe "mismatched types"
reject mix "mismatched types"
echo "Invalid bounds, concrete type leaks and distinct opaque results rejected"
