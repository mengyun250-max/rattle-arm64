#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Checkpoints for the AArch64 ELF build, entered by arm64-{elf,image}.sh.

The opt-in settings and recovery model follow Sculta-Rattle PR #39. The
existing Rattle scheduler owns individual compiler steps. This module backs
up complete stage outputs separately from the mutable object and Cargo stores.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

LIBRARIES = ("core", "os", "access", "heap", "global", "alloc", "std")
GENERATED = (
    "build/compiler/backend/abi/tables/listings/src/lib.rt",
    "build/compiler/proving/logic-hashes/src/lib.rt",
    "build/compiler/cli/source-hash/src/lib.rt",
)
PRODUCTS = {
    "bootstrap": ("rattle-bootstrap",),
    "compiler": ("rattle.o", "antt.shims"),
    "library": tuple("lib/" + n + "." + ext for n in LIBRARIES for ext in ("rti", "rtc", "rto")),
    "android": ("rattle-android",),
    "musl": ("rattle-musl",),
}
EXE = {"rattle-android", "rattle-musl", "rattle-bootstrap"}
GIB = 1 << 30


def log(message):
    print("[arm64] " + message, file=sys.stderr, flush=True)


def positive(name, default):
    raw = os.environ.get(name, str(default))
    if not re.fullmatch(r"[1-9][0-9]{0,3}", raw):
        raise ValueError(name + " must be an integer from 1 to 9999")
    return int(raw)


def available():
    """Fit the initial job count to MemAvailable and any smaller cgroup allowance."""
    budgets = []
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                budgets.append(int(line.split()[1]) * 1024)
    except OSError:
        pass
    root = Path("/sys/fs/cgroup")
    groups = {root}
    try:
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if line.startswith("0::/"):
                rel = Path(line[4:])
                if not rel.is_absolute() and ".." not in rel.parts:
                    groups.update(root / p for p in (rel, *rel.parents))
    except OSError:
        pass
    for group in groups:
        try:
            cap = (group / "memory.max").read_text().strip()
            if cap.isdecimal():
                budgets.append(int(cap) - int((group / "memory.current").read_text()))
        except (OSError, ValueError):
            pass
    return max(0, min(budgets, default=0))


def resources():
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    limit = positive("RATTLE_JOBS", os.environ.get("JOBS", cpus))
    mem = positive("RATTLE_JOB_GIB", 4)
    free = available()
    jobs = max(1, min(cpus, limit, (free - GIB) // (mem * GIB)))
    log(f"{jobs} worker(s), requested {limit}, {free / GIB:.1f} GiB available, {mem} GiB per job")
    return dict(JOBS=str(jobs), JOB_MEMORY=str(mem), CARGO_BUILD_JOBS=str(jobs),
                RATTLE_PROGRESS_SECONDS=str(positive("RATTLE_PROGRESS_SECONDS", 30)),
                ANTT_MEMORY=os.environ.get("ANTT_MEMORY", f"{mem}GiB"))


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def key(*items):
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


def files(roots, suffixes):
    for root in roots:
        for folder, dirs, names in os.walk(root, followlinks=True):
            dirs.sort()
            for name in sorted(names):
                if name.endswith(suffixes):
                    yield Path(folder, name)


def source_digest():
    # Include real bytes behind Rust/AnTT symlinks, Bazel dependency lists,
    # generated table inputs and the scheduler. Git HEAD omits local edits.
    roots = ["compiler", "library", "logic", "bazel", "antt/lib", "antt/port/collections",
             "antt/port/seplogic", "bootstrap/image"]
    paths = list(files(roots, (".rt", ".rs", ".antt", ".bazel", ".bzl", ".lock", ".sh", ".toml")))
    paths += [Path("bootstrap/steps.sh"), Path("bootstrap/arm64-elf.sh"), Path(__file__),
              Path("tools/arm64-port/W8.4/selfbuild.py")]
    x86 = Path(os.environ.get("X86_MODEL", "../x86-model"))
    for row in Path("logic/linux/table/model.lock").read_text().splitlines():
        paths.append(x86 / row.split()[1])
    return key([(str(p), sha(p)) for p in paths])


@contextlib.contextmanager
def lock(path):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("a") as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another ARM64 build holds " + str(path)) from None
        yield


def publish(src, dest, expected, exe=False):
    """Copies, never hard links. A damaged working file cannot alter its backup."""
    mode = 0o755 if exe else 0o644
    if dest.is_symlink():
        raise ValueError(f"refusing symlink output {dest}")
    if dest.is_file() and sha(dest) == expected and (not exe or os.access(dest, os.X_OK)):
        return
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        shutil.copyfile(src, temp)
        if sha(temp) != expected:
            raise ValueError(f"copy failed checksum for {src}")
        temp.chmod(mode)
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def read_snapshot(folder, names, identity):
    """Validate every file before publishing even the first one."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(f"unexpected checkpoint path {folder}")
    manifest = folder / "manifest.json"
    stamp = folder / "manifest.sha256"
    if manifest.is_symlink() or stamp.is_symlink() or sha(manifest) != stamp.read_text().strip():
        raise ValueError("damaged checkpoint manifest")
    data = json.loads(manifest.read_text())
    if not isinstance(data, dict) or data.get("identity") != identity:
        raise ValueError("wrong checkpoint identity")
    sums = data.get("files")
    if not isinstance(sums, dict):
        raise ValueError("invalid checkpoint manifest")
    if names == GENERATED:
        if not set(GENERATED).issubset(sums):
            raise ValueError("missing generated compiler inputs")
        extra = set(sums) - set(names)
        if ("build/call-table/src/Lib.antt" not in extra
                or any(not n.startswith("build/call-table/") or ".." in Path(n).parts for n in extra)):
            raise ValueError("invalid call-table inventory")
    elif set(sums) != set(names):
        raise ValueError("incomplete checkpoint inventory")
    for name, expected in sums.items():
        f = folder / name
        if f.is_symlink() or not f.is_file() or not f.stat().st_size or sha(f) != expected:
            raise ValueError(f"checksum mismatch for {name}")
    return sums


def checkpoint(state, stage, identity, names, dest, build):
    directory = state / "snapshots" / stage
    directory.mkdir(parents=True, exist_ok=True)
    snapshot = directory / identity
    if snapshot.exists() or snapshot.is_symlink():
        try:
            sums = read_snapshot(snapshot, names, identity)
        except (ValueError, OSError) as exc:
            if snapshot.is_symlink() or not snapshot.is_dir():
                raise ValueError(f"refusing unexpected checkpoint path {snapshot}") from exc
            quarantine = snapshot.with_name("bad-" + str(time.time_ns()))
            snapshot.rename(quarantine)
            log(f"{stage}: {exc}. Quarantined under {quarantine.name}, rebuilding")
        else:
            log(f"{stage}: verified checkpoint {identity[:12]} ({len(sums)} files)")
            for name, digest in sums.items():
                publish(snapshot / name, dest / name, digest, name in EXE)
            return sums
    log(f"{stage}: building {identity[:12]}")
    with tempfile.TemporaryDirectory(dir=directory, prefix=".saving-") as d:
        tmp = Path(d)
        src = build(tmp)
        inventory = list(names)
        if names == GENERATED:
            inventory += sorted(str(p.relative_to(src)) for p in (src / "build/call-table").rglob("*")
                                if p.is_file())
        sums = {}
        for name in inventory:
            path = src / name
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                raise ValueError(f"missing or empty output {path}")
            sums[name] = sha(path)
            if src != tmp:
                publish(path, tmp / name, sums[name], name in EXE)
        manifest = tmp / "manifest.json"
        manifest.write_text(json.dumps(dict(identity=identity, files=sums), sort_keys=True, indent=2) + "\n")
        (tmp / "manifest.sha256").write_text(sha(manifest) + "\n")
        read_snapshot(tmp, names, identity)
        os.replace(tmp, snapshot)
    for name, digest in sums.items():
        publish(snapshot / name, dest / name, digest, name in EXE)
    log(f"{stage}: saved {len(sums)} files")
    return sums


def run(script, action, env):
    setting = dict(os.environ, **env)
    setting["RATTLE_RESUME"] = "0"  # Re-enter the original stage, not the controller.
    proc = subprocess.Popen(["bash", f"bootstrap/arm64-{script}.sh", action],
                            env=setting, start_new_session=True)
    started = time.monotonic()
    try:
        while True:
            try:
                status = proc.wait(timeout=int(env["RATTLE_PROGRESS_SECONDS"]))
                break
            except subprocess.TimeoutExpired:
                log(f"{action}: {int(time.monotonic() - started)}s elapsed")
    except BaseException:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            proc.wait()
        raise
    if status:
        raise SystemExit(status if status > 0 else 128 - status)


class Build:
    def __init__(self, env, work, target):
        self.work = work
        self.target = target
        self.state = work / ".arm64-resume-v1" / target
        self.stage = self.state / "work"
        self.stage.mkdir(parents=True, exist_ok=True)
        self.env = dict(env, RATTLE_TARGET=target, RATTLE_WORK=str(self.stage),
                        RATTLE_STORE=str(self.state / "store"))
        self.inputs = None

    def prepare(self):
        if self.inputs:
            return
        local = Path("build/cargo/release/antt")
        antt = str(local) if os.access(local, os.X_OK) else shutil.which("antt")
        if not antt:
            raise ValueError("put the upstream antt executable on PATH for ARM64 source generation")
        self.env["ANTT_CACHE_DIR"] = os.getenv("ANTT_CACHE_DIR", str(self.state / "antt-cache"))
        identity = key(self.target, source_digest(), sha(antt))

        def generate(_):
            run("elf", "prepare", self.env)
            return Path.cwd()

        generated = checkpoint(self.state, "prepare", identity, GENERATED, Path.cwd(), generate)
        self.inputs = key(identity, generated, str(Path.cwd()), str(self.work))

    def compile(self, action, seed, independent=False):
        self.prepare()
        if not seed or not Path(seed).is_file() or not os.access(seed, os.X_OK):
            raise ValueError("set RATTLE_SEED to a trusted executable ARM64 compiler")
        seed = Path(seed).resolve()
        gen = self.state / "check" if independent else self.state
        dest = gen / "results" if independent else self.work
        env = dict(self.env, RATTLE_SEED=str(seed), RATTLE_WORK=str(gen / "work"),
                   RATTLE_STORE=str(gen / "store"))
        seed_hash = sha(seed)
        identity = key(self.inputs, seed_hash, action)

        def build(_):
            run("elf", action, env)
            if sha(seed) != seed_hash:
                raise ValueError("seed changed during the build")
            return gen / "work"

        names = PRODUCTS[action] + (action + ".crates", action + ".json")
        manifest = checkpoint(gen, action, identity, names, dest, build)
        return {n: manifest[n] for n in PRODUCTS[action]}

    def all(self):
        self.compile("bootstrap", os.environ.get("RATTLE_SEED"))
        seed = self.work / "rattle-bootstrap"
        return {s: self.compile(s, seed) for s in ("compiler", "library")}

    def verify(self):
        # Repeat in a distinct store with a full CLI. Completed verification
        # stages can be resumed. Always compare the final files again.
        expected = self.all()
        seed = os.getenv("RATTLE_VERIFY_SEED", self.work / "rattle-musl")
        if not Path(seed).is_file() or not os.access(seed, os.X_OK):
            raise ValueError("verify needs a runnable RATTLE_VERIFY_SEED or rattle-musl")
        for stage, products in expected.items():
            other = self.compile(stage, seed, independent=True)
            for name in products:
                if products[name] != other[name] or not same_bytes(
                        self.work / name, self.state / "check/results" / name):
                    raise ValueError(f"independent build differs at {name}")
        log("verified independent rattle.o, antt.shims and all 21 library artifacts byte for byte")

    def host(self, host):
        # Restore the verified Rattle object and shims first. Cargo manages
        # partial Rust compilations itself. Use the *completed* static library
        # and the exact NDK or musl link inputs as the final checkpoint key.
        compiled = self.all()["compiler"]
        for name, digest in compiled.items():
            publish(self.work / name, self.stage / name, digest)
        env = dict(self.env, RATTLE_LINK_PREPARE="1")
        run("image", host, env)
        recipe = self.stage / f"{host}.link-inputs"
        inputs = recipe.read_text().splitlines()
        if not inputs:
            raise ValueError("link input inventory is empty")
        identity = key(self.target, host, compiled, sha(recipe), sha("bootstrap/arm64-image.sh"))

        def link(_):
            run("image", host, dict(self.env, RATTLE_LINK_PREPARE="2"))
            return self.stage

        # A compiler driver may pull implicit files from a custom sysroot.
        # Let it make that choice again instead of guessing those paths.
        if host == "android" and not os.environ.get("ANDROID_LIBDIR"):
            link(None)
            identity = key(identity, sha(self.stage / "rattle-android"))
            checkpoint(self.state, host, identity, PRODUCTS[host], self.work, lambda _: self.stage)
        else:
            checkpoint(self.state, host, identity, PRODUCTS[host], self.work, link)

    def dispatch(self, action):
        if action == "prepare":
            self.prepare()
        elif action == "all":
            self.all()
        elif action == "verify":
            self.verify()
        elif action in ("compiler", "library", "bootstrap"):
            self.compile(action, os.getenv("RATTLE_SEED"))
        else:
            self.host(action)


def same_bytes(a, b):
    with a.open("rb") as left, b.open("rb") as right:
        while True:
            x = left.read(1024 * 1024)
            if x != right.read(1024 * 1024):
                return False
            if not x:
                return True


def main(argv):
    if not Path("bootstrap/arm64-elf.sh").is_file():
        raise ValueError("run the ARM64 build from rattle/")
    target = os.getenv("RATTLE_TARGET", "aarch64-android")
    if target not in ("aarch64-android", "aarch64-linux"):
        raise ValueError("unknown AArch64 ELF target")
    if len(argv) == 2 and argv[0] == "image" and argv[1] in ("android", "musl"):
        action = argv[1]
    elif len(argv) == 1 and argv[0] in ("prepare", "bootstrap", "compiler", "library", "all", "verify"):
        action = argv[0]
    else:
        raise ValueError("expected prepare, bootstrap, compiler, library, all, verify or image android|musl")
    env = resources()
    work = Path(os.getenv("RATTLE_WORK", "build/" + target + "-resume-v1")).resolve()
    # Source generation also writes build/compiler and build/call-table in
    # the checkout. Serialize those writes even across different work dirs.
    with lock(Path("build/.arm64-resume.lock")), lock(work / ".arm64-resume-v1/lock"):
        Build(env, work, target).dispatch(action)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:
        log("interrupted. Repeat the same command to resume")
        sys.exit(130)
    except (OSError, ValueError) as exc:
        log(str(exc))
        sys.exit(2)
