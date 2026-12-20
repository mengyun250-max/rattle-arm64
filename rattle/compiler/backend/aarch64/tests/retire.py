#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Observe all workers running, then gone while main is still alive."""
from pathlib import Path
import select
import subprocess
import sys
import time


def check(program):
    with subprocess.Popen([Path(program).resolve()], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, bufsize=0) as child:
        try:
            tasks = Path(f"/proc/{child.pid}/task")
            counts = []
            for stage, expected in [(b"A", 4), (b"B", 1)]:
                if not select.select([child.stdout], [], [], 4)[0] or child.stdout.read(1) != stage:
                    raise SystemExit(f"missing handshake {stage} in {program}")
                deadline = time.monotonic() + 2
                while True:
                    count = len(list(tasks.iterdir()))
                    if count == expected:
                        break
                    if time.monotonic() >= deadline:
                        raise SystemExit(f"{program} expected {expected} tasks, observed {count}")
                    time.sleep(0.005)
                counts.append(count)
                child.stdin.write(stage)
            if child.wait(timeout=3) != 45:
                raise SystemExit(f"{program} exited with {child.returncode}")
            print(f"{program} had {counts[0]} live threads before release and {counts[1]} afterwards")
        finally:
            if child.poll() is None:
                child.kill()


if len(sys.argv) < 2:
    raise SystemExit("usage: tests/retire.py EXECUTABLE ...")
for executable in sys.argv[1:]:
    check(executable)
