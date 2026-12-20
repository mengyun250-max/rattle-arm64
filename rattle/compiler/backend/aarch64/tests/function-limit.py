#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the first, last and excluded function indices in both ELF writers."""
import argparse
from pathlib import Path
import platform
import subprocess
import tempfile


BOUND = 8192


def program(count, *, main=0, target=BOUND - 1):
    # MIR v4. Function 0 makes a forward call to the last function,
    # which returns 73. None of the intervening functions returns 73.
    yield f"4 {main} 0 {count}"
    yield f"1 0 0 8 0 1 8 7 0 {target} 0 2 0 0 0"
    for i in range(1, count):
        code = 73 if i == BOUND - 1 else 31
        yield f"1 {i} 0 8 0 0 2 1 8 {code} 0"


def check(cc, seed):
    run = [] if platform.machine() in ("arm64", "aarch64") else ["qemu-aarch64"]
    with tempfile.TemporaryDirectory() as tmp:
        source, image = Path(tmp) / "many.mir", Path(tmp) / "many"
        for valid, data in [
            (True, program(BOUND)),
            (False, program(BOUND + 1)),
            (False, program(1, main=BOUND)),
            (False, program(1, target=BOUND)),
        ]:
            source.write_text(" ".join(data) + "\n")
            for opts in ([], ["--codegen", str(seed)]):
                result = subprocess.run([cc, "--unproved", *opts, "--from-wire", source,
                                         "-o", image], timeout=15, capture_output=True)
                if valid:
                    if result.returncode:
                        raise SystemExit(result.stderr[:384])
                    status = subprocess.run([*run, image], timeout=5).returncode
                    if status != 73:
                        raise SystemExit(f"expected status 73, got {status}")
                elif result.returncode == 0:
                    raise SystemExit("unexpected acceptance past the function limit")
                elif image.read_bytes() != previous:
                    raise SystemExit("failed compile replaced a valid output")
                previous = image.read_bytes()
    print(f"Both backends called function #{BOUND - 1} and rejected all three overflows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cc", type=Path)
    parser.add_argument("seed", type=Path)
    args = parser.parse_args()
    check(args.cc.resolve(), args.seed.resolve())
