#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Quick recovery checks. Run from rattle/ with an executable ARM64 seed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bootstrap"))
import arm64_resume as resume  # noqa: E402


def budgets():
    with patch.dict(os.environ, {"RATTLE_JOBS": "6", "RATTLE_JOB_GIB": "3"}), \
         patch.object(os, "sched_getaffinity", return_value=set(range(8))), \
         patch.object(resume, "available", return_value=7 * resume.GIB):
        assert resume.resources()["JOBS"] == "2"
        os.environ["RATTLE_JOB_GIB"] = "8"
        assert resume.resources()["JOBS"] == "1"
        os.environ["RATTLE_JOBS"] = "0"
        try:
            resume.resources()
        except ValueError:
            pass
        else:
            raise AssertionError("zero jobs accepted")


def snapshots(root):
    dest = root / "outputs"
    builds = []

    def generate(tmp):
        builds.append(tmp)
        (tmp / "result").write_bytes(b"complete")
        return tmp

    def save(identity="key"):
        return resume.checkpoint(root, "tiny", identity, ("result",), dest, generate)

    def interrupt(tmp):
        (tmp / "result").write_bytes(b"partial")
        raise KeyboardInterrupt

    save()
    (dest / "result").write_bytes(b"broken")
    save()
    assert (dest / "result").read_bytes() == b"complete" and len(builds) == 1
    checkpoint = root / "snapshots/tiny/key"
    (checkpoint / "result").write_bytes(b"broken")
    save()
    assert len(builds) == 2 and (checkpoint / "result").read_bytes() == b"complete"
    (checkpoint / "manifest.json").write_bytes(b"{")
    save()
    assert len(builds) == 3
    try:
        resume.checkpoint(root, "tiny", "next", ("result",), dest, interrupt)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("interrupted stage succeeded")
    assert not (root / "snapshots/tiny/next").exists()
    assert (dest / "result").read_bytes() == b"complete"
    save("next")
    assert len(builds) == 4


def compile_one(root, seed):
    store = root / "store"
    graph = root / "graph"
    source = root / "src/main.rt"
    source.parent.mkdir()
    shutil.copyfile(ROOT / "tests/arm64_elf/contract/src/main.rt", source)
    graph.write_text(f"tiny {source} \n")
    cmd = [sys.executable, "tools/arm64-port/W8.4/selfbuild.py", "build", "--crates", str(graph),
           "--store", str(store), "--stage1", str(seed), "--jobs", "1", "--relative-sources",
           "--compile-target", "aarch64-android", "--retry-failed", "--rebuild-stale"]

    def build(*args):
        p = subprocess.run(cmd + list(args), cwd=ROOT, capture_output=True, text=True)
        assert p.returncode == 0, p.stderr + p.stdout
        results = json.loads((store / "last-build.json").read_text())
        return results["crates"][0]["ran"], results["linked"]

    # Resume an actual compiler graph with only its first two steps complete.
    assert build("--steps", "interface,codegen-interface")[0] == ["interface", "codegen-interface"]
    steps, binary = build("--link")
    assert steps == ["object"]
    binary = Path(binary)
    expected = resume.sha(binary)
    obj, = store.glob("crates/tiny/*/tiny.object")
    binary.write_bytes(b"unfinished link")
    assert build("--link")[0] == [] and resume.sha(binary) == expected
    obj.write_bytes(b"corrupt object")
    with (store / "log.jsonl").open("ab") as f:
        f.write(b'{"partially-written":')
    assert build("--link")[0] == ["object"]
    assert subprocess.run([str(binary)]).returncode == 7
    meta = obj.parent / "meta.json"
    damaged = json.loads(meta.read_text())
    damaged["steps"]["interface"]["inputs"] = {"core": {"interface": 1}}
    meta.write_text(json.dumps(damaged))
    assert len(build("--link")[0]) == 3
    source.write_text(source.read_text() + "\n// a changed source input\n")
    assert len(build("--link")[0]) == 3
    with resume.lock(root / "lock"):
        try:
            with resume.lock(root / "lock"):
                raise AssertionError("same cache locked twice")
        except ValueError:
            pass


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 tests/arm64_elf/resume.py PATH_TO_SEED")
    with tempfile.TemporaryDirectory() as tmp:
        budgets()
        snapshots(Path(tmp))
        compile_one(Path(tmp), Path(sys.argv[1]).resolve())
    print("ARM64 recovery, incomplete stages, damaged files, link reuse, job limits and locking passed")
