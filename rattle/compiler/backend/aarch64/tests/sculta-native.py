#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare a compiled application with a trusted Sculta-Rattle checkout.

Read the example command lines as data. Do not execute the Python test
suite or modify the checkout. Both executables must be trusted.
"""
import argparse
import ast
from pathlib import Path
import subprocess


def cases(root):
    path = root / "tests" / "compare_cli.py"
    tree = ast.parse(path.read_bytes(), filename=str(path))
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and any(
                isinstance(n, ast.Name) and n.id == "CASES" for n in stmt.targets):
            examples = ast.literal_eval(stmt.value)
            if examples and all(isinstance(case, (tuple, list)) and case and
                                all(isinstance(a, str) for a in case)
                                for case in examples):
                return examples
    raise ValueError(f"no literal CLI cases in {path}")


def run(exe, args):
    result = subprocess.run([exe, *args], capture_output=True, timeout=15)
    return result.returncode, result.stdout, result.stderr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    native = args.native.resolve()
    reference = (args.reference or args.checkout / "build/sculta-rattle").resolve()
    if reference.samefile(native):
        parser.error("choose different executables")
    with native.open("rb") as f:
        hdr = f.read(20)
    if hdr[:6] != b"\x7fELF\x02\x01" or hdr[18:] != b"\xb7\0":
        parser.error("expected little-endian ARM64 ELF")
    commands = cases(args.checkout)
    for cmd in commands:
        expected = run(reference, cmd)
        if expected[0] or not expected[1] or run(native, cmd) != expected:
            raise SystemExit(f"output or status mismatch for {cmd}")
    invalid = ("box", "-1", "1", "1")
    bad = run(reference, invalid)
    if bad[0] != 2 or not bad[2] or run(native, invalid) != bad:
        raise SystemExit("error output or exit status mismatch")
    print(f"{len(commands)} OBJ files byte-identical, invalid box matched (status 2)")


if __name__ == "__main__":
    main()
