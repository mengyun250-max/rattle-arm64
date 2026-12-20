#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the untouched Point and corners declarations from a local Sculta checkout.

No Sculta source is redistributed with the compiler. Input files and both
executables must come from trusted locations. The reference CLI provides only
expected values, never input to the generated program.
"""
import argparse
from pathlib import Path
import struct
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("source", type=Path, help="Sculta-Rattle src/main.rt")
parser.add_argument("--compiler", default="target/release/rattle-aarch64")
parser.add_argument("--reference", default="sculta-rattle")
args = parser.parse_args()

source = args.source.read_bytes()
if not source.startswith(b"#![dialect(Rust)]"):
    raise SystemExit("Expected Sculta-Rattle's Rust dialect source")

def declaration(start):
    begin = source.index(start)
    end = source.index(b"\n}", begin) + 2
    return source[begin:end] + b"\n"

header = source[:source.index(b"use std::io")]
kernel = declaration(b"struct Point {") + declaration(b"fn corners(")
# Read the complete arrays back through Linux, independent of formatted I/O.
harness = b"""
fn main() -> u8 {
    let base = corners(8.5, 2.75, -3.75);
    let cap = corners(3.25, 1.5, 3.75);
    let a = unsafe { core::linux::write(1, &base as *const [Point; 4] as *const u8, 96) };
    let b = unsafe { core::linux::write(1, &cap as *const [Point; 4] as *const u8, 96) };
    if a == 96 && b == 96 { 0 } else { 1 }
}
"""
with tempfile.TemporaryDirectory() as work:
    path = Path(work) / "corners.rt"
    path.write_bytes(header + kernel + harness)
    binary = path.with_suffix("")
    subprocess.run([args.compiler, "--unproved", path, "-o", binary], check=True)
    data = subprocess.check_output([binary], timeout=5)
    obj = subprocess.check_output([args.reference, "frustum", "8.5", "2.75", "3.25", "1.5", "7.5"], timeout=5)
    points = [tuple(map(float, line.split()[1:])) for line in obj.splitlines() if line.startswith(b"v ")]
    expected = b"".join(struct.pack("<ddd", *point) for point in points)
    if len(points) != 8 or data != expected:
        raise SystemExit("Sculta vertex count, order or coordinates differ")
    print("Sculta corners: 8 vertices, all 24 coordinates identical")
