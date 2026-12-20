#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Requires a native Linux AArch64 host. The image writer is one component
# of the compiler. The driver and reference front end remain the same.
set -euo pipefail
compiler=${1:-${CARGO_TARGET_DIR:-target}/release/rattle-aarch64}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
"$compiler" --unproved bootstrap/elf.rt -o "$work/seed"
"$compiler" --unproved --elf-writer "$work/seed" bootstrap/elf.rt -o "$work/second"
cmp "$work/seed" "$work/second"
echo 'Rattle ELF writer reproduced its executable byte for byte'
cat >"$work/program.rt" <<'RT'
#![dialect(Rust)]
const N: &u8 = &if 7 < 8 { 5 } else { 0 };
fn main() -> u8 {
    let p = b"A64!\n" as *const [u8; 5] as *const u8;
    let written = unsafe { core::linux::write(1, p, *N as usize) };
    if written == 5 { 0 } else { 2 }
}
RT
"$compiler" --unproved "$work/program.rt" -o "$work/default"
"$compiler" --unproved --elf-writer "$work/second" "$work/program.rt" -o "$work/alternative"
cmp "$work/default" "$work/alternative"
timeout 5 "$work/alternative" >"$work/output"
printf 'A64!\n' | cmp - "$work/output"
echo 'Rattle writer with text, read-only and writable data: identical output'
# Refuse a truncated header.
status=0
printf 'RA64' | "$work/second" >/dev/null || status=$?
[[ $status == 1 ]]
