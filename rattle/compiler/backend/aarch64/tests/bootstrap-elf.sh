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
"$compiler" --unproved --linker "$work/second" bootstrap/elf.rt -o "$work/third"
cmp "$work/seed" "$work/third"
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
"$compiler" --unproved --emit-wire "$work/program.rt" > "$work/program.mir"
"$compiler" --unproved --from-wire "$work/program.mir" --linker "$work/third" -o "$work/linked"
cmp "$work/default" "$work/linked"
timeout 5 "$work/linked" >"$work/output"
printf 'A64!\n' | cmp - "$work/output"
echo 'Rattle writer with text, read-only and writable data: identical output'
# Refuse a truncated header.
status=0
printf 'RA64' | "$work/second" >/dev/null || status=$?
[[ $status == 1 ]]

# The v2 stream must reject invalid patch sites, targets and opcode masks.
python3 - "$work/third" <<'PYTEST'
import struct
import subprocess
import sys

def link(body, record, wanted):
    head = struct.pack("<8s8Q", b"RA64ELF\x02", len(body), 0, 0, 1, *record)
    result = subprocess.run([sys.argv[1]], input=head + body,
                            stdout=subprocess.PIPE, timeout=5)
    assert result.returncode == wanted, (record, result.returncode, wanted)
    return result.stdout[320:320+len(body)]

branch = struct.pack("<I", 0x14000000)
assert link(branch, (0,26,0,0), 0) == branch
link(branch, (1,26,0,0), 8)
link(branch, (0,26,1,0), 8)
link(branch, (0,19,0,0), 8)
link(branch, (0,0,0,9), 8)
print("Rattle AArch64 linker verified forward and backward fixups and rejected malformed records")
PYTEST
