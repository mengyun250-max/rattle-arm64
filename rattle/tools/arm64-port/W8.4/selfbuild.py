#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
# Modified for reproducible ARM64 Android/Linux source locations.
"""selfbuild.py: a DAG-parallel, content-keyed driver that builds Rattle's crates with a native stage-1
compiler, step by step, the way bootstrap/steps.sh's source_step calls it for stage 2.

Each crate has three steps: interface, codegen-interface and object. A crate's steps start as soon as
the interface and codegen-interface of every crate it depends on exist. At most --jobs compiler
processes run at once. Each crate's outputs are stored under a key: a hash of the compiler binary, the
crate's name, every file of its source folder, the step options, and the sha256 of each dependency's
interface and codegen-interface outputs, which every step reads (early cutoff: a dependency rebuilt
with the same interface bytes leaves its dependents' keys as they were). So a crate's key is known only
once its dependencies' interface steps are done. A crate whose key is in the store is not rebuilt.

A cached crate is used only if the interfaces it was built against are byte for byte the ones its
dependencies have now (the "built-against" check). A key that misses a dependency is caught there.
A store written by selfbuild-2 (keys over the dependencies' keys) is taken over entry by entry: an entry
under the old key of the same sources whose steps were built against today's dependency files is linked
under the new key (--no-adopt turns that off).

Commands:
  build   build crates (the closure of --target, by default every crate of --top) and optionally link
  graph   print the crate graph: crate, level, dependencies; --check FILE compares with a .crates list
  plan    critical path and list-scheduled makespan from the measured times of a store
  verify  run the built-against check on every crate of a store's last build
  predict what the --override changes make rerun, from graph/regions.py's invalidated (before hashing),
          against what the keys rebuild and what the outputs in --store show

It uses only the Python 3 standard library (3.9 or later).
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

VERSION = "selfbuild-3"  # 2: symbolic links in the key; 3: dependencies' output hashes in the key (early cutoff)
LEGACY_VERSION = "selfbuild-2"  # its keys can still be computed, to take over a store it wrote
LIBRARY_CRATES = "core,os,access,heap,global,alloc,std"
STEPS = ("interface", "codegen-interface", "object")
GATE = ("interface", "codegen-interface")  # what a dependent waits for


def log(msg):
    sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    sys.stderr.flush()


def sha256_file(path, h=None):
    own = h is None
    h = h or hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() if own else h


def folder_hash(folder):
    """A hash of every file below folder: its path relative to folder and its contents. A symbolic link
    counts as the file it points to (the compiler reads through it: hundreds of the crates' sources
    are links into third_party/), and its target path is hashed too; a broken link as broken."""
    h = hashlib.sha256()
    entries = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames.sort()
        for name in filenames:
            entries.append(os.path.relpath(os.path.join(dirpath, name), folder))
    for rel in sorted(entries):
        p = os.path.join(folder, rel)
        if os.path.islink(p):
            target = os.readlink(p)
            body = sha256_file(p) if os.path.isfile(p) else "broken"
            h.update(rel.encode() + b"\0-> " + target.encode() + b"\0" + body.encode() + b"\n")
        elif os.path.isfile(p):
            h.update(rel.encode() + b"\0" + sha256_file(p).encode() + b"\n")
    return h.hexdigest(), len(entries)


# ---------------------------------------------------------------------------------------------------
# The crate graph, read the way bootstrap/steps.sh reads it.

DEP_RE = re.compile(r'^ *(deps = \[)?"//([^"]*).*')


def label_name(label):
    return re.split(r"[/:]", label)[-1]


def label_root(rattle, label):
    folder = label.split(":")[0]
    for cand in (folder + "/src/lib.rt", folder + "/src/main.rt", "build/" + folder + "/src/lib.rt"):
        if os.path.exists(os.path.join(rattle, cand)):
            return os.path.join(rattle, cand)
    return None


def label_deps(rattle, label):
    out = [] if label == "library/core" else ["library/core"]
    with open(os.path.join(rattle, label.split(":")[0], "BUILD.bazel")) as f:
        for line in f:
            m = DEP_RE.match(line.rstrip("\n"))
            if m:
                out.append(m.group(2))
    return out


def graph_from_bazel(rattle, top):
    """[(name, root, [dependency names])], each crate after its dependencies, as steps.sh's crates()."""
    seen, order = set(), []

    def visit(label):
        seen.add(label)
        for d in label_deps(rattle, label):
            if d not in seen:
                visit(d)
        order.append(label)

    sys.setrecursionlimit(10000)
    visit(top)
    return [(label_name(l), label_root(rattle, l), [label_name(d) for d in label_deps(rattle, l)]) for l in order]


def graph_from_file(path):
    out = []
    with open(path) as f:
        for line in f:
            parts = line.split()
            if parts:
                out.append((parts[0], parts[1], parts[2:]))
    return out


class Crate:
    def __init__(self, name, root, deps, index):
        self.name, self.root, self.deps, self.index = name, root, deps, index
        self.dependents = []
        self.level = 0


def load_graph(args):
    rows = graph_from_file(args.crates) if args.crates else graph_from_bazel(args.rattle, args.top)
    overrides = dict(o.split("=", 1) for o in (args.override or []))
    crates = {}
    for i, (name, root, deps) in enumerate(rows):
        if name in crates:
            continue
        root = overrides.pop(name, root)
        if not root or not os.path.exists(root):
            sys.exit("error: crate %s has no root file (%s)" % (name, root))
        crates[name] = Crate(name, os.path.abspath(root), list(dict.fromkeys(deps)), i)
    if overrides:
        sys.exit("error: --override names unknown crates: %s" % ", ".join(overrides))
    for c in crates.values():
        for d in c.deps:
            if d not in crates:
                sys.exit("error: %s depends on %s, which is not in the graph" % (c.name, d))
            crates[d].dependents.append(c.name)
    for c in sorted(crates.values(), key=lambda c: c.index):
        c.level = 1 + max((crates[d].level for d in c.deps), default=-1)
    return crates


def closure(crates, targets):
    out, stack = set(), list(targets)
    while stack:
        n = stack.pop()
        if n in out:
            continue
        if n not in crates:
            sys.exit("error: unknown crate %s" % n)
        out.add(n)
        stack.extend(crates[n].deps)
    return out


# ---------------------------------------------------------------------------------------------------
# Keys and the store.

class Store:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        os.makedirs(os.path.join(self.path, "crates"), exist_ok=True)
        os.makedirs(os.path.join(self.path, "tmp"), exist_ok=True)
        self.log_path = os.path.join(self.path, os.environ.get("SELFBUILD_LOG", "log.jsonl"))
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)  # SELFBUILD_LOG=logs/NAME.jsonl in CI

    def dir(self, name, key):
        return os.path.join(self.path, "crates", name, key)

    def meta_path(self, name, key):
        return os.path.join(self.dir(name, key), "meta.json")

    def meta(self, name, key):
        try:
            with open(self.meta_path(name, key)) as f:
                meta = json.load(f)
            if (not isinstance(meta, dict) or meta.get("crate") != name or meta.get("key") != key
                    or not isinstance(meta.get("steps"), dict)
                    or not all(isinstance(r, dict) and isinstance(r.get("inputs", {}), dict)
                               and all(isinstance(d, dict) and all(isinstance(v, str) for v in d.values())
                                       for d in r.get("inputs", {}).values())
                               and (r.get("status") != 0 or isinstance(r.get("sha256"), str))
                               for r in meta["steps"].values())):
                raise ValueError("malformed crate record")
            return meta
        except FileNotFoundError:
            return None
        except (ValueError, UnicodeError):
            log("invalid metadata for %s %s, discarding entry" % (name, key))
            return None

    def write_meta(self, name, key, meta):
        os.makedirs(self.dir(name, key), exist_ok=True)
        tmp = self.meta_path(name, key) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(meta, f, indent=1, sort_keys=True)
        os.replace(tmp, self.meta_path(name, key))

    def output(self, name, key, step):
        return os.path.join(self.dir(name, key), "%s.%s" % (name, step))

    def event(self, **kw):
        kw["time"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        with open(self.log_path, "a") as f:
            f.write(json.dumps(kw, sort_keys=True) + "\n")

    def history(self):
        """Measured times per (crate, step): the last ok run of each in this store."""
        out = {}
        for e in self.events():
            if (e.get("event") == "end" and e.get("status") == 0
                    and isinstance(e.get("wall"), (int, float))
                    and isinstance(e.get("crate"), str) and isinstance(e.get("step"), str)):
                out[(e["crate"], e["step"])] = e
        return out

    def events(self):
        """Every event of every log of this store (log.jsonl, and the logs/*.jsonl of CI jobs)."""
        paths = [os.path.join(self.path, "log.jsonl")]
        logs = os.path.join(self.path, "logs")
        if os.path.isdir(logs):
            paths += [os.path.join(logs, n) for n in sorted(os.listdir(logs)) if n.endswith(".jsonl")]
        if self.log_path not in paths:
            paths.append(self.log_path)
        for p in paths:
            if os.path.exists(p):
                with open(p, "rb") as f:
                    for line in f:
                        if line.strip():
                            # A killed writer can leave a truncated timing event.
                            # Outputs and their checksums live in separate records.
                            try:
                                event = json.loads(line)
                            except (ValueError, UnicodeError):
                                continue
                            if isinstance(event, dict):
                                yield event


def parse_ignored(specs):
    """--ignore-dep CRATE:DEP[:STEP] as {crate: {dep: {steps}}} (a deliberately wrong key)."""
    out = {}
    for spec in specs or []:
        parts = spec.split(":")
        if len(parts) not in (2, 3) or (len(parts) == 3 and parts[2] not in GATE):
            sys.exit("error: --ignore-dep CRATE:DEP or CRATE:DEP:%s" % "|".join(GATE))
        out.setdefault(parts[0], {}).setdefault(parts[1], set()).update(parts[2:] or GATE)
    return out


def source_path(crate, args):
    # file!() and panic locations preserve the exact spelling passed to the
    # compiler. Do not put either a developer's home directory or a store
    # key in an ELF. The working directory for these commands is rattle/.
    if args.relative_sources:
        return os.path.relpath(crate.root, args.rattle)
    return crate.root


def own_keys(crates, names, tool_hash, args):
    """Per crate, the hash of what is its own: the binary, its name and root file name, its source
    folder, the library list and the step options. Also {crate: (folder hash, files)}."""
    own, srcs = {}, {}
    for c in sorted((crates[n] for n in names), key=lambda c: c.index):
        src, files = folder_hash(os.path.dirname(c.root))
        srcs[c.name] = (src, files)
        h = hashlib.sha256()
        if args.relative_sources:
            h.update(b"relative-sources\0" + source_path(c, args).encode() + b"\0")
        for part in (VERSION, tool_hash, c.name, os.path.basename(c.root), src, LIBRARY_CRATES,
                     " ".join(args.step_option or [])):
            h.update(part.encode() + b"\n")
        own[c.name] = h.hexdigest()
    return own, srcs


def legacy_keys(crates, names, tool_hash, args, srcs):
    """selfbuild-2's keys (its own parts, then the keys of the dependencies), to take over its store."""
    keys = {}
    for c in sorted((crates[n] for n in names), key=lambda c: c.index):
        h = hashlib.sha256()
        for part in (LEGACY_VERSION, tool_hash, c.name, os.path.basename(c.root), srcs[c.name][0], LIBRARY_CRATES,
                     " ".join(args.step_option or [])):
            h.update(part.encode() + b"\n")
        for d in sorted(c.deps):
            h.update(("dep %s %s\n" % (d, keys[d])).encode())
        keys[c.name] = h.hexdigest()[:20]
    return keys


def key_inputs(c, out_hash, ignored):
    """What a crate's key hashes of its dependencies: {dep: {step: sha256}}. Every step (interface,
    codegen-interface, object) is given and reads each direct dependency's interface and codegen
    interface (steps.sh's source_step; compiler/cli/src/steps.rt's load reads both for every step), so
    one key covers the three. --ignore-dep leaves some out."""
    skip = ignored.get(c.name, {})
    return {d: {s: out_hash[(d, s)] for s in GATE if s not in skip.get(d, ())} for d in sorted(c.deps)}


def crate_key(own, inputs):
    h = hashlib.sha256((own + "\n").encode())
    for d in sorted(inputs):
        for s in sorted(inputs[d]):
            h.update(("dep %s %s %s\n" % (d, s, inputs[d][s])).encode())
    return h.hexdigest()[:20]


def adoptable(meta, inputs, steps):
    """The steps of a selfbuild-2 entry that can be taken over: ok, and built against these dependency
    files (the built-against check; its key already covered the same sources)."""
    if not meta:
        return []
    out = []
    for s in steps:
        rec = meta.get("steps", {}).get(s)
        if rec and rec.get("status") == 0 and rec.get("sha256") and rec.get("inputs") == inputs:
            out.append(s)
    return out


def store_keys(crates, names, own, legacy, store, ignored):
    """The keys a build would use, from what the store holds, without running a step: {crate: (key, meta)}.
    key is None where a dependency's interfaces are not in the store (that crate's outputs are not known
    before it is built); meta is the entry the build would take (its own, or selfbuild-2's that it would
    adopt), or None."""
    out, hashes = {}, {}
    for c in sorted((crates[n] for n in names), key=lambda c: c.index):
        if not all((d, s) in hashes for d in c.deps for s in GATE):
            out[c.name] = (None, None)
            continue
        key = crate_key(own[c.name], key_inputs(c, hashes, ignored))
        meta = store.meta(c.name, key) if store else None
        if not (meta and all(meta["steps"].get(s, {}).get("status") == 0 for s in GATE)) and store and legacy:
            now = {d: {s: hashes[(d, s)] for s in GATE} for d in sorted(c.deps)}
            lm = store.meta(c.name, legacy[c.name])
            if set(GATE) <= set(adoptable(lm, now, GATE)):
                meta = lm
        out[c.name] = (key, meta)
        if meta and all(meta["steps"].get(s, {}).get("status") == 0 for s in GATE):
            for s in GATE:
                hashes[(c.name, s)] = meta["steps"][s]["sha256"]
    return out


# ---------------------------------------------------------------------------------------------------
# Running steps.

class Slot:
    """The build slot: a directory that exists while we have processes running."""

    def __init__(self, path, poll):
        self.path, self.poll, self.held, self.since = path, poll, False, 0

    def take(self):
        if not self.path or self.held:
            return
        waited = next_note = 0
        while True:
            try:
                os.mkdir(self.path)
                break
            except FileExistsError:
                if waited >= next_note:
                    log("waiting for slot %s" % self.path)
                    next_note += 300
                time.sleep(self.poll)
                waited += self.poll
        self.held, self.since = True, time.time()
        log("slot taken")

    def give(self):
        if self.path and self.held:
            try:
                os.rmdir(self.path)
            except FileNotFoundError:
                log("warning: slot %s was already gone" % self.path)
            self.held = False
            log("slot released")


def human(n):
    return "%.0f MB" % (n / 1e6)


class Build:
    def __init__(self, args):
        self.args = args
        self.crates = load_graph(args)
        self.targets = args.target or list(self.crates)
        self.names = closure(self.crates, self.targets)
        self.store = Store(args.store)
        self.stage1 = os.path.abspath(args.stage1)
        self.tool_hash = sha256_file(self.stage1)
        self.own, self.srcs = own_keys(self.crates, self.names, self.tool_hash, args)
        self.legacy = legacy_keys(self.crates, self.names, self.tool_hash, args, self.srcs) if args.adopt else {}
        self.ignored = parse_ignored(args.ignore_dep)
        self.keys = {}       # crate -> key, set when its dependencies' interfaces are known (its gate opens)
        self.key_inputs = {}  # crate -> {dep: {step: sha}} that its key hashes
        self.adopted = []    # (crate, legacy key, steps) taken over from a selfbuild-2 entry
        self.slot = Slot(args.slot, args.slot_poll)
        self.state = {}      # (crate, step) -> "wait" | "run" | "ok" | "fail" | "blocked"
        self.running = {}    # pid -> (crate, step, start, tmpdir, popen)
        self.input_hashes = {}  # crate -> {dep: {step: sha}}
        self.out_hash = {}   # (crate, step) -> sha of its output
        self.problems = []   # (crate, step, text)
        self.ran = []        # (crate, step) run in this invocation
        self.history = self.store.history()
        self.steps = [s for s in STEPS if s in args.steps.split(",")]
        if not all(g in self.steps for g in GATE):
            sys.exit("error: --steps must include %s, which dependents read" % " and ".join(GATE))
        self.target_set = set(self.targets)

    def steps_of(self, name):
        """The steps a crate needs: with --objects-only-for-targets, a crate below the targets needs only
        what its dependents read."""
        if self.args.objects_only_for_targets and name not in self.target_set:
            return [s for s in self.steps if s in GATE]
        return self.steps

    # -- the built-against check ---------------------------------------------------------------
    def dep_inputs(self, c):
        """The hashes of the dependency files a crate's steps read now."""
        return {d: {s: self.out_hash[(d, s)] for s in GATE} for d in sorted(c.deps)}

    def check_cached(self, c, meta):
        """None if the cached crate was built against today's dependency interfaces, else the reason."""
        now = self.dep_inputs(c)
        bad = []
        for step in self.steps_of(c.name):
            rec = meta.get("steps", {}).get(step)
            if not rec or rec.get("status") != 0:
                continue
            was = rec.get("inputs", {})
            for d, files in now.items():
                for s, h in files.items():
                    if was.get(d, {}).get(s) != h:
                        bad.append("%s: %s.%s was %s, is %s" % (step, d, s, (was.get(d, {}).get(s) or "absent")[:12], h[:12]))
        return "; ".join(bad) or None

    # -- scheduling ------------------------------------------------------------------------------
    def estimate(self, name, step):
        e = self.history.get((name, step))
        if e:
            return e["wall"]
        size = os.path.getsize(self.crates[name].root)
        return {"interface": 60, "codegen-interface": 40, "object": 20}[step] + size / 1000.0

    def priorities(self):
        """Bottom level: the longest estimated chain from a step to the end of the build."""
        bl = {}
        for c in sorted((self.crates[n] for n in self.names), key=lambda c: -c.index):
            down = max((bl[(d, "interface")] for d in c.dependents if d in self.names), default=0)
            for s in self.steps_of(c.name):
                bl[(c.name, s)] = self.estimate(c.name, s) + (down if s in GATE else 0)
        return bl

    def gate_ok(self, c):
        return all(self.state.get((d, s)) == "ok" for d in c.deps for s in GATE)

    def gate_failed(self, c):
        return any(self.state.get((d, s)) in ("fail", "blocked") for d in c.deps for s in GATE)

    def adopt(self, c, key, meta):
        """Take over the steps of selfbuild-2's entry for the same sources that were built against
        today's dependency files and that this entry lacks: link their outputs under key."""
        lk = self.legacy.get(c.name)
        lm = self.store.meta(c.name, lk) if lk else None
        have = {s for s, rec in meta["steps"].items() if rec.get("status") == 0}
        take = [s for s in adoptable(lm, self.dep_inputs(c), self.steps_of(c.name)) if s not in have]
        # (whether the files still have their recorded sha256 is checked next, as for any cached step)
        take = [s for s in take if os.path.exists(self.store.output(c.name, lk, s))]
        if not take:
            return meta
        os.makedirs(self.store.dir(c.name, key), exist_ok=True)
        for s in take:
            src, dst = self.store.output(c.name, lk, s), self.store.output(c.name, key, s)
            tmp = dst + ".adopt"
            try:
                os.link(src, tmp)
            except OSError:
                shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
            meta["steps"][s] = dict(lm["steps"][s], adopted_from=lk)
        meta.update(own=self.own[c.name], key_inputs=self.key_inputs[c.name])
        self.store.write_meta(c.name, key, meta)
        self.adopted.append((c.name, lk, take))
        log("adopt %-18s selfbuild-2 key %s -> %s (%s)" % (c.name, lk, key, ",".join(take)))
        return meta

    def resolve_cached(self, c):
        """When a crate's gate opens: its key from its dependencies' outputs; then use what the store
        has, or leave its steps to run."""
        self.key_inputs[c.name] = key_inputs(c, self.out_hash, self.ignored)
        key = self.keys[c.name] = crate_key(self.own[c.name], self.key_inputs[c.name])
        meta = self.store.meta(c.name, key) or {"crate": c.name, "key": key, "steps": {}}
        if self.args.adopt:
            meta = self.adopt(c, key, meta)
        why = None
        if any(meta["steps"].get(s, {}).get("status") is not None for s in self.steps_of(c.name)):
            why = self.check_cached(c, meta)
        if why:
            log("STALE %s (key %s): %s" % (c.name, key, why))
            if not self.args.rebuild_stale:
                self.problems.append((c.name, "*", "STALE: built against other interfaces than its dependencies have now: " + why))
                for s in self.steps_of(c.name):
                    self.state[(c.name, s)] = "fail"
                return
            meta = {"crate": c.name, "key": key, "steps": {}}
            shutil.rmtree(self.store.dir(c.name, key), ignore_errors=True)
        for s in self.steps_of(c.name):
            rec = meta["steps"].get(s)
            out = self.store.output(c.name, key, s)
            if rec and rec.get("status") == 0 and os.path.isfile(out) and not os.path.islink(out) and sha256_file(out) == rec.get("sha256"):
                self.state[(c.name, s)] = "ok"
                self.out_hash[(c.name, s)] = rec["sha256"]
            elif rec and rec.get("status") not in (None, 0) and rec.get("deterministic") and not self.args.retry_failed:
                self.state[(c.name, s)] = "fail"
                self.problems.append((c.name, s, "cached failure: " + rec.get("error", "")))
            elif self.args.deps_cached_only and c.name not in self.target_set:
                self.state[(c.name, s)] = "fail"
                self.problems.append((c.name, s, "not in the store, and --deps-cached-only builds only the targets"))
            else:
                self.state[(c.name, s)] = "ready"

    def command(self, c, step, outdir):
        cmd = [self.stage1, step, "--library-crates", LIBRARY_CRATES, "--crate-name", c.name,
               "--output", os.path.join(outdir, "%s.%s" % (c.name, step))]
        for d in c.deps:
            k = self.keys[d]
            cmd += ["--interface", self.store.output(d, k, "interface"),
                    "--codegen-interface", self.store.output(d, k, "codegen-interface")]
        if step == "object":
            cmd.append("--baseline")
        cmd += self.args.step_option or []
        cmd.append(source_path(c, self.args))
        return cmd

    def launch(self, name, step):
        c = self.crates[name]
        key = self.keys[name]
        # An orphan from an interrupted invocation must not write the next one's files.
        tmp = tempfile.mkdtemp(prefix="%s.%s.%s." % (name, key, step), dir=os.path.join(self.store.path, "tmp"))
        cmd = self.command(c, step, tmp)
        inputs = self.dep_inputs(c)
        with open(os.path.join(tmp, "cmd.json"), "w") as f:
            json.dump({"cmd": cmd, "inputs": inputs}, f, indent=1)
        out = open(os.path.join(tmp, "stdout"), "wb")
        err = open(os.path.join(tmp, "stderr"), "wb")
        cwd = self.args.rattle if self.args.relative_sources else tmp
        p = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                             start_new_session=True)
        out.close()
        err.close()
        self.running[p.pid] = (name, step, time.time(), tmp, p, inputs)
        self.state[(name, step)] = "run"
        self.store.event(event="start", crate=name, step=step, key=key, pid=p.pid)
        log("start %-18s %-17s key %s pid %d" % (name, step, key, p.pid))

    def finish(self, pid, status, ru):
        name, step, start, tmp, p, inputs = self.running.pop(pid)
        wall = time.time() - start
        key = self.keys[name]
        code = os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (status >> 8)
        produced = os.path.join(tmp, "%s.%s" % (name, step))
        with open(os.path.join(tmp, "stderr"), "rb") as f:
            stderr = f.read().decode("utf-8", "replace")
        # macOS reports ru_maxrss in bytes, Linux in KiB.
        rss = ru.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
        rec = {"status": code, "wall": round(wall, 2), "user": round(ru.ru_utime, 2), "sys": round(ru.ru_stime, 2),
               "maxrss": rss, "inputs": inputs, "cmd": self.command(self.crates[name], step, "OUT")}
        if code == 0 and (not os.path.isfile(produced) or os.path.islink(produced) or not os.path.getsize(produced)):
            code = rec["status"] = 1
            stderr += "\n[selfbuild] exit 0 but no complete output file"
        meta = self.store.meta(name, key) or {"crate": name, "key": key, "steps": {}}
        meta.update(own=self.own[name], key_inputs=self.key_inputs[name])
        if code == 0:
            os.makedirs(self.store.dir(name, key), exist_ok=True)
            final = self.store.output(name, key, step)
            os.replace(produced, final)
            rec["sha256"] = sha256_file(final)
            rec["bytes"] = os.path.getsize(final)
            self.out_hash[(name, step)] = rec["sha256"]
            self.state[(name, step)] = "ok"
        else:
            lines = [l for l in stderr.splitlines() if l.strip() and not l.startswith("rattle-shim: ENOSYS statx")]
            rec["error"] = "\n".join(lines[-12:])[-2000:]
            rec["deterministic"] = code > 0  # a signal (killed, timeout) may not happen again
            self.state[(name, step)] = "fail"
            self.problems.append((name, step, "exit %d: %s" % (code, rec["error"])))
            keep = os.path.join(self.store.path, "failed", "%s.%s.%s" % (name, key, step))
            shutil.rmtree(keep, ignore_errors=True)
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            shutil.copytree(tmp, keep)
        meta["steps"][step] = rec
        self.store.write_meta(name, key, meta)
        shutil.rmtree(tmp, ignore_errors=True)
        self.ran.append((name, step))
        self.store.event(event="end", crate=name, step=step, key=key, status=code, wall=rec["wall"],
                         user=rec["user"], sys=rec["sys"], maxrss=rss, bytes=rec.get("bytes"))
        log("end   %-18s %-17s exit %d wall %.1f s user %.1f s RSS %s%s" % (
            name, step, code, wall, ru.ru_utime, human(rss), "" if code == 0 else "  <-- FAILED"))

    def kill_all(self):
        for pid, (name, step, *_rest) in list(self.running.items()):
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for pid in list(self.running):
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
        self.running.clear()

    def run(self):
        a = self.args
        names = sorted(self.names, key=lambda n: self.crates[n].index)
        log("%d crates, %d steps each, jobs %d, stage 1 %s (sha256 %s)" % (
            len(names), len(self.steps), a.jobs, self.stage1, self.tool_hash[:16]))
        if a.dry_run:
            sk = store_keys(self.crates, self.names, self.own, self.legacy, self.store, self.ignored)
            for n in names:
                key, meta = sk[n]
                how = "build (a dependency is not in the store)" if key is None else \
                    "build" if not meta else ("adopt " + meta["key"]) if meta.get("key") != key else "cached"
                print("%-20s level %2d key %-20s %s" % (n, self.crates[n].level, key or "-", how))
            return 0
        bl = self.priorities()
        resolved = set()
        deadline = time.time() + a.max_hours * 3600 if a.max_hours else None
        draining = False

        def stop(signum, frame):
            log("signal %d: stopping" % signum)
            self.kill_all()
            self.slot.give()
            sys.exit(130)
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        if a.progress_seconds:
            def progress(signum, frame):
                counts = {s: 0 for s in STEPS}
                for (name, step), state in tuple(self.state.items()):
                    if state == "ok":
                        counts[step] += 1
                msg = "ARM64 progress " + ", ".join("%s %d/%d" % (s, counts[s], len(names))
                                                      for s in self.steps)
                os.write(2, ("%s, active %d\n" % (msg, len(self.running))).encode())
            signal.signal(signal.SIGALRM, progress)
            signal.setitimer(signal.ITIMER_REAL, a.progress_seconds, a.progress_seconds)
        try:
            while True:
                # Open gates and resolve cached crates; propagate failures.
                changed = True
                while changed:
                    changed = False
                    for n in names:
                        if n in resolved:
                            continue
                        c = self.crates[n]
                        if self.gate_failed(c):
                            for s in self.steps_of(n):
                                self.state[(n, s)] = "blocked"
                            resolved.add(n)
                            changed = True
                        elif self.gate_ok(c):
                            self.resolve_cached(c)
                            resolved.add(n)
                            changed = True
                ready = sorted((k for k, v in self.state.items() if v == "ready"), key=lambda k: -bl[k])
                if deadline and time.time() > deadline and not draining:
                    log("time limit reached: no new steps")
                    draining = True
                if a.yield_every and self.slot.held and time.time() - self.slot.since > a.yield_every:
                    draining = True
                if not draining:
                    for k in ready[: max(0, a.jobs - len(self.running))]:
                        self.slot.take()
                        self.launch(*k)
                if not self.running:
                    self.slot.give()
                    if draining and deadline and time.time() > deadline:
                        break
                    if draining:  # yield the slot to the peer, then go on
                        draining = False
                        log("yielding the slot for %d s" % a.yield_pause)
                        time.sleep(a.yield_pause)
                        continue
                    if not ready:
                        break
                    continue
                pid, status, ru = os.wait4(-1, 0)
                if pid in self.running:
                    self.finish(pid, status, ru)
        finally:
            if a.progress_seconds:
                signal.setitimer(signal.ITIMER_REAL, 0)
            self.kill_all()
            self.slot.give()
        complete = all(self.state.get((n, s)) == "ok" for n in names for s in self.steps_of(n))
        link_status = self.link() if a.link and complete and not self.problems else None
        return self.report(link_status)

    def link(self):
        """link --unproved every object, in the order of steps.sh's "$2"/*.object glob."""
        top = [n for n in self.targets if self.crates[n].root.endswith("/main.rt")]
        if not top:
            return None
        name = top[0]
        objs = sorted((n for n in self.names), key=lambda n: n + ".object")
        if any((n, "object") not in self.out_hash for n in objs):
            self.problems.append((name, "link", "link requires every object step"))
            return None
        link_inputs = [VERSION, self.tool_hash, name, self.args.compile_target, LIBRARY_CRATES,
                       [(n, self.keys[n], self.out_hash[(n, "object")]) for n in objs]]
        h = hashlib.sha256(json.dumps(link_inputs).encode()).hexdigest()[:20]
        out = os.path.join(self.store.path, "link", h, name)
        stamp = out + ".sha256"
        if os.path.isfile(out) and not os.path.islink(out) and os.path.isfile(stamp):
            with open(stamp, "rb") as f:
                expected = f.read(66).strip()
            if os.access(out, os.X_OK) and sha256_file(out).encode() == expected:
                log("link %s: verified cached %s" % (name, out))
                return out
            log("link %s: checksum mismatch, relinking" % name)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        scratch = tempfile.mkdtemp(prefix="link.", dir=os.path.dirname(out))
        tmp = os.path.join(scratch, name)
        cmd = [self.stage1, "link", "--library-crates", LIBRARY_CRATES, "--crate-name", name, "--output", tmp,
               "--unproved"] + (["--target", self.args.compile_target] if self.args.compile_target else []) + \
            [self.store.output(n, self.keys[n], "object") for n in objs]
        self.slot.take()
        try:
            start = time.time()
            with open(out + ".log", "wb") as logf:
                p = subprocess.Popen(cmd, cwd=os.path.dirname(out), stdout=logf, stderr=subprocess.STDOUT)
                _, status, ru = os.wait4(p.pid, 0)
            with open(out + ".log", "rb") as logf:
                text = logf.read().decode("utf-8", "replace")
        finally:
            self.slot.give()
        code = os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (status >> 8)
        rss = ru.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
        self.store.event(event="end", crate=name, step="link", key=h, status=code, wall=round(time.time() - start, 2),
                         user=round(ru.ru_utime, 2), sys=round(ru.ru_stime, 2), maxrss=rss)
        log("link %s: exit %d, %.1f s, RSS %s" % (name, code, time.time() - start, human(rss)))
        if code != 0 or not os.path.isfile(tmp) or not os.path.getsize(tmp):
            self.problems.append((name, "link", text[-2000:] or "linker did not produce a file"))
            shutil.rmtree(scratch)
            return None
        os.chmod(tmp, 0o755)
        with open(tmp + ".sha256", "w") as f:
            f.write(sha256_file(tmp) + "\n")
        os.replace(tmp, out)
        os.replace(tmp + ".sha256", stamp)
        shutil.rmtree(scratch)
        return out

    def report(self, linked):
        names = sorted(self.names, key=lambda n: self.crates[n].index)
        ran = set(self.ran)
        rows = []
        for n in names:
            own = self.steps_of(n)
            states = [self.state.get((n, s), "wait") for s in own]
            if all(s == "ok" for s in states):
                verdict = "ok"
            elif "fail" in states:
                verdict = "FAIL " + ",".join(s for s, st in zip(own, states) if st == "fail")
            elif "blocked" in states:
                verdict = "blocked"
            else:
                verdict = "not run (" + ",".join(states) + ")"
            how = "built" if any((n, s) in ran for s in own) else "cached"
            rows.append({"crate": n, "level": self.crates[n].level, "key": self.keys.get(n), "verdict": verdict,
                         "how": how if verdict != "blocked" else "-", "ran": [s for s in own if (n, s) in ran]})
        summary = {"stage1": self.stage1, "stage1_sha256": self.tool_hash, "crates": rows,
                   "problems": [{"crate": c, "step": s, "text": t} for c, s, t in self.problems],
                   "linked": linked, "keys": {n: self.keys.get(n) for n in names},
                   "adopted": [{"crate": n, "from": k, "steps": st} for n, k, st in self.adopted]}
        manifest = os.path.join(self.store.path, "last-build.json")
        with open(manifest + ".tmp", "w") as f:
            json.dump(summary, f, indent=1)
        os.replace(manifest + ".tmp", manifest)
        for r in rows:
            how = "adopted" if r["how"] == "cached" and any(x[0] == r["crate"] for x in self.adopted) else r["how"]
            print("%-20s L%-2d %-8s %-7s %s" % (r["crate"], r["level"], (r["key"] or "-")[:8], how, r["verdict"]))
        for c, s, t in self.problems:
            print("PROBLEM %s %s: %s" % (c, s, t.strip().splitlines()[-1] if t.strip() else ""))
        ok = sum(r["verdict"] == "ok" for r in rows)
        print("ok %d / %d; ran %d steps; adopted %d crates from selfbuild-2; linked: %s" % (
            ok, len(rows), len(self.ran), len(self.adopted), linked))
        return 0 if ok == len(rows) and not self.problems else 1


# ---------------------------------------------------------------------------------------------------
# plan: the critical path and list scheduling, from measured times.

def simulate(tasks, deps_of, prio, procs):
    """List scheduling: tasks {id: duration}; deps_of {id: [ids]}. Returns makespan."""
    t, running, done, started = 0.0, [], set(), set()
    pending = set(tasks)
    while pending or running:
        ready = [k for k in pending if all(d in done for d in deps_of[k])]
        ready.sort(key=lambda k: -prio[k])
        while ready and len(running) < procs:
            k = ready.pop(0)
            pending.discard(k)
            running.append((t + tasks[k], k))
        running.sort()
        end, k = running.pop(0)
        t = end
        done.add(k)
    return t


def cmd_plan(args):
    store = Store(args.store)
    with open(os.path.join(store.path, "last-build.json")) as f:
        last = json.load(f)
    hist = {}
    for e in store.events():
        if e.get("event") == "end" and e.get("status") == 0 and e["step"] in STEPS:
            hist[(e["crate"], e["step"], e["key"])] = e
            hist[(e["crate"], e["step"], "*")] = e
    crates = load_graph(args)
    names = [r["crate"] for r in last["crates"]]
    keys = last["keys"]

    def cost(e):
        return e["wall"] if args.metric == "wall" else e["user"] + e["sys"]
    tasks, deps_of, missing, rows = {}, {}, [], []
    for n in names:
        row = [n]
        for s in STEPS:
            e = hist.get((n, s, keys[n])) or (hist.get((n, s, "*")) if args.any_key else None)
            if e is None:
                missing.append("%s.%s" % (n, s))
                row.append(None)
                continue
            tasks[(n, s)] = cost(e)
            row.append(e)
        rows.append(row)
    if args.table:
        print("%-18s %s" % ("crate", "  ".join("%-30s" % s for s in STEPS)))
        for row in rows:
            cells = []
            for e in row[1:]:
                cells.append("%-30s" % ("-" if e is None else "%7.1f s wall %7.1f s cpu %5.0f MB" % (
                    e["wall"], e["user"] + e["sys"], e["maxrss"] / 1e6)))
            print("%-18s %s" % (row[0], "  ".join(cells)))
    for (n, s) in tasks:
        deps_of[(n, s)] = [(d, g) for d in crates[n].deps for g in GATE if (d, g) in tasks]
    kids_of = {k: [] for k in tasks}
    for j, ds in deps_of.items():
        for d in ds:
            kids_of[d].append(j)
    order = sorted(tasks, key=lambda k: crates[k[0]].index)
    down = {}
    for k in reversed(order):
        down[k] = tasks[k] + max((down[j] for j in kids_of[k]), default=0)
    start = max(down, key=lambda k: down[k]) if down else None
    chain, k = [], start
    while k:
        chain.append(k)
        k = max(kids_of[k], key=lambda j: down[j]) if kids_of[k] else None
    total = sum(tasks.values())
    res = {"metric": args.metric, "steps_measured": len(tasks), "steps_missing": missing, "work_s": round(total, 1),
           "critical_path_s": round(down[start], 1) if start else 0,
           "critical_chain": ["%s.%s %.0f s" % (n, s, tasks[(n, s)]) for n, s in chain],
           "makespan_s": {}}
    for p in args.procs:
        res["makespan_s"][str(p)] = round(simulate(tasks, deps_of, down, p), 1)
    if args.stage0_seconds:
        res["stage0_s"] = args.stage0_seconds
        res["speedup_vs_stage0"] = {p: round(args.stage0_seconds / v, 2) for p, v in res["makespan_s"].items() if v}
    print(json.dumps(res, indent=1))
    return 0


# ---------------------------------------------------------------------------------------------------
# predict: what a change makes rerun, planned before any hashing, from the region model.

def region_model(args):
    """graph/regions.py (graph.json and the work tree it was made from) as a module."""
    gdir = os.path.abspath(args.graph_dir or os.path.join(args.rattle, "tools/arm64-port/graph"))
    if not os.path.exists(os.path.join(gdir, "graph.json")):
        sys.exit("error: no graph.json in %s (give --graph-dir)" % gdir)
    sys.dont_write_bytecode = True
    sys.path.insert(0, gdir)
    import regions
    return regions


def predict_rebuild(args, regions=None):
    """The crates and steps the --override changes make rerun, by regions.invalidated (crate level,
    early cutoff where a crate's interfaces stay the same), before any file is hashed. Returns
    (names in the build, {crate: invalidated's entry}, changed paths, notes)."""
    regions = regions or region_model(args)
    plain = argparse.Namespace(**dict(vars(args), override=None))
    base, touched = load_graph(plain), load_graph(args)
    names = closure(touched, args.target) if args.target else set(touched)
    claims, texts, changed, notes = [], {}, [], []
    for spec in args.override or []:
        n = spec.split("=", 1)[0]
        old_dir, new_dir = os.path.dirname(base[n].root), os.path.dirname(touched[n].root)
        rels = set()
        for d in (old_dir, new_dir):
            for dirpath, _, files in os.walk(d):
                rels |= {os.path.relpath(os.path.join(dirpath, f), d) for f in files}
        for rel in sorted(rels):
            old_p, new_p = os.path.join(old_dir, rel), os.path.join(new_dir, rel)
            old = open(old_p, errors="replace").read() if os.path.isfile(old_p) else None
            new = open(new_p, errors="replace").read() if os.path.isfile(new_p) else None
            if old == new:
                continue
            path = os.path.relpath(old_p, args.rattle)  # graph.json's paths are relative to rattle/
            changed.append(path)
            claims += regions.derive_file(path, old, new)
            if new is not None:
                texts[path] = new
    # regions reads the files a change did not touch from its own work tree (regions.REPO); say where
    # that differs from the tree built here
    if os.path.realpath(regions.REPO) != os.path.realpath(args.rattle):
        differ = [n for n in sorted(names) if os.path.isdir(os.path.join(regions.REPO, os.path.relpath(
            os.path.dirname(base[n].root), args.rattle))) and folder_hash(os.path.dirname(base[n].root))[0] !=
            folder_hash(os.path.join(regions.REPO, os.path.relpath(os.path.dirname(base[n].root), args.rattle)))[0]]
        notes.append("region model's tree %s; built tree %s; crates whose source differs there: %s" % (
            regions.REPO, args.rattle, " ".join(differ) or "none"))
    inv = regions.invalidated(regions.load(), claims, texts)
    pred = {}
    for cid, e in inv["crates"].items():
        _, pkg, name = cid.split(":", 2)
        if name in names and name in base:
            pkg_here = os.path.relpath(os.path.dirname(os.path.dirname(base[name].root)), args.rattle)
            if pkg_here not in (pkg, "build/" + pkg):
                notes.append("%s: the region model's package %s is not ours (%s)" % (name, pkg, pkg_here))
                continue
            pred[name] = e
    if inv["outside"]:
        notes.append("changes in no crate: %s" % " ".join(inv["outside"]))
    return names, pred, changed, notes


def cmd_predict(args):
    """The prediction against what the keys rebuild and, with --store and --stage1, against what the
    outputs show: a crate needs rerunning (exact early cutoff) if its own source changed or a
    dependency that reruns got an interface or codegen-interface output with other bytes."""
    if not args.override:
        sys.exit("error: predict needs --override NAME=ROOT (the change)")
    names, pred, changed, notes = predict_rebuild(args)
    plain = argparse.Namespace(**dict(vars(args), override=None))
    base, touched = load_graph(plain), load_graph(args)
    tool_hash = sha256_file(args.stage1) if args.stage1 else "-"
    store = Store(args.store) if args.store and args.stage1 else None
    ignored = parse_ignored(args.ignore_dep)
    ob, srcs_b = own_keys(base, names, tool_hash, args)
    ot, srcs_t = own_keys(touched, names, tool_hash, args)
    if store:  # the keys as the build computes them, from the outputs in the store
        sb = store_keys(base, names, ob, legacy_keys(base, names, tool_hash, args, srcs_b) if args.adopt else {},
                        store, ignored)
        st = store_keys(touched, names, ot, legacy_keys(touched, names, tool_hash, args, srcs_t) if args.adopt else {},
                        store, ignored)
    own = {o.split("=", 1)[0] for o in args.override}
    need, need_out, rows, rekeyed = set(), {}, [], set()
    for c in sorted((touched[n] for n in names), key=lambda c: c.index):
        if store:  # a key that cannot be computed (a dependency not in the store) counts as new
            keyed = st[c.name][0] is None or st[c.name][0] != sb[c.name][0]
        else:  # no outputs to look at: a dependency whose source changed may change anything above it
            keyed = ob[c.name] != ot[c.name] or any(d in rekeyed for d in c.deps)
        if keyed:
            rekeyed.add(c.name)
        out_changed = None  # GATE outputs with other bytes under the new key (None: not both in the store)
        if store and keyed:
            mb, mt = sb[c.name][1], st[c.name][1]
            if mb and mt and all(mb["steps"].get(g, {}).get("status") == 0 and
                                 mt["steps"].get(g, {}).get("status") == 0 for g in GATE):
                out_changed = [g for g in GATE if mb["steps"][g]["sha256"] != mt["steps"][g]["sha256"]]
        if c.name in own or any(d in need and need_out[d] for d in c.deps):
            need.add(c.name)
        # does a dependent see other bytes? unknown (not both keys in the store) counts as yes
        need_out[c.name] = bool(out_changed) if out_changed is not None else keyed
        p = pred.get(c.name)
        if p or keyed:
            rows.append({"crate": c.name, "predicted": (p or {}).get("rerun", []),
                         "predicted_interface_changed": bool(p and p["interface_changed"]),
                         "predicted_codegen_interface_changed": bool(p and p["codegen_interface_changed"]),
                         "why": (p or {}).get("why", []), "key_rebuilds": keyed,
                         "outputs_changed": out_changed, "needed": c.name in need if store else None})
    predicted = [r["crate"] for r in rows if r["predicted"]]
    keyed = [r["crate"] for r in rows if r["key_rebuilds"]]
    print("changed files: %s" % " ".join(changed))
    for n in notes:
        print("note: %s" % n)
    print("%-18s %-10s %-22s %-8s %-30s %s" % ("crate", "predicted", "predicted iface/cg", "keys", "outputs changed", "needed"))
    for r in rows:
        oc = "-" if r["outputs_changed"] is None else (",".join(r["outputs_changed"]) or "none")
        print("%-18s %-10s %-22s %-8s %-30s %s" % (
            r["crate"], "rerun" if r["predicted"] else "-",
            "%s/%s" % ("yes" if r["predicted_interface_changed"] else "no",
                       "yes" if r["predicted_codegen_interface_changed"] else "no"),
            "rebuild" if r["key_rebuilds"] else "-", oc, "-" if r["needed"] is None else ("yes" if r["needed"] else "no")))
    res = {"predicted": predicted, "key_rebuilds": keyed}
    if store:
        res["needed"] = [r["crate"] for r in rows if r["needed"]]
        res["predicted_but_not_needed"] = sorted(set(predicted) - set(res["needed"]))
        res["needed_but_not_predicted"] = sorted(set(res["needed"]) - set(predicted))
        res["keys_rebuild_not_needed"] = sorted(set(keyed) - set(res["needed"]))
    print(json.dumps(res))
    return 1 if store and res["needed_but_not_predicted"] else 0


def cmd_graph(args):
    crates = load_graph(args)
    rows = sorted(crates.values(), key=lambda c: c.index)
    if args.check:
        other = {n: (r, set(d)) for n, r, d in graph_from_file(args.check)}
        bad = 0
        for c in rows:
            if c.name not in other:
                print("only here: %s" % c.name); bad += 1
            elif set(c.deps) != other[c.name][1]:
                print("deps differ: %s: here %s, there %s" % (c.name, sorted(c.deps), sorted(other[c.name][1]))); bad += 1
        for n in other:
            if n not in crates:
                print("only there: %s" % n); bad += 1
        print("%d crates here, %d there, %d differences" % (len(rows), len(other), bad))
        return 1 if bad else 0
    if args.levels_json:
        levels = {}
        for c in rows:
            levels.setdefault(c.level, []).append(c.name)
        print(json.dumps([levels[l] for l in sorted(levels)]))
        return 0
    for c in rows:
        print("%-20s L%-2d %s  <- %s" % (c.name, c.level, os.path.relpath(c.root, args.rattle), " ".join(c.deps)))
    return 0


def cmd_verify(args):
    store = Store(args.store)
    with open(os.path.join(store.path, "last-build.json")) as f:
        last = json.load(f)
    keys, bad, checked, absent = last["keys"], 0, 0, 0
    crates = load_graph(args)
    for r in last["crates"]:
        n = r["crate"]
        if not keys.get(n):
            continue  # blocked: never keyed
        meta = store.meta(n, keys[n]) or {"steps": {}}
        if "own" in meta:  # selfbuild-3: the key must hash what the steps read
            ki = meta.get("key_inputs", {})
            if crate_key(meta["own"], ki) != keys[n]:
                print("BAD %s: key %s is not the hash of its recorded inputs" % (n, keys[n])); bad += 1
            for step, rec in meta["steps"].items():
                for d, files in (rec.get("inputs") or {}).items() if rec.get("status") == 0 else ():
                    for g, h in files.items():
                        if ki.get(d, {}).get(g) != h:
                            print("BAD %s: its key leaves out %s.%s, which %s.%s read" % (n, d, g, n, step)); bad += 1
        for step, rec in meta["steps"].items():
            if rec.get("status") != 0:
                continue
            out = store.output(n, keys[n], step)
            if not os.path.exists(out):
                if step in GATE:
                    print("BAD %s.%s: output missing" % (n, step)); bad += 1
                else:
                    absent += 1  # an object that this store does not hold (a CI level job's)
                continue
            if sha256_file(out) != rec.get("sha256"):
                print("BAD %s.%s: output changed" % (n, step)); bad += 1
            for d in crates[n].deps:
                dm = store.meta(d, keys[d]) or {"steps": {}}
                for g in GATE:
                    checked += 1
                    have = dm["steps"].get(g, {}).get("sha256")
                    was = rec.get("inputs", {}).get(d, {}).get(g)
                    if have != was:
                        print("BAD %s.%s was built against %s.%s %s, which is now %s" % (
                            n, step, d, g, (was or "absent")[:12], (have or "absent")[:12]))
                        bad += 1
    print("verify: %d dependency inputs checked, %d bad%s" % (checked, bad, ", %d objects not here" % absent if absent else ""))
    return 1 if bad else 0


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("build", "graph", "plan", "verify", "predict"))
    ap.add_argument("--rattle", default=os.path.normpath(os.path.join(here, "../../..")),
                    help="the rattle/ folder whose crates are built (default: the one this script is in)")
    ap.add_argument("--top", default="compiler/cli/bootstrap", help="the crate whose closure is the graph")
    ap.add_argument("--crates", help="read the graph from a .crates file (name root deps...) instead")
    ap.add_argument("--override", action="append", metavar="NAME=ROOT", help="build NAME from another root file")
    ap.add_argument("--stage1", help="the stage-1 compiler that runs the steps")
    ap.add_argument("--store", help="the folder of keyed outputs and logs")
    ap.add_argument("--target", action="append", help="build only these crates and what they need")
    ap.add_argument("--steps", default=",".join(STEPS), help="the steps to run per crate")
    ap.add_argument("--step-option", action="append", help="another option for every step (part of the key)")
    ap.add_argument("--compile-target", metavar="NAME",
                    help="stage 1's --target for every step and link, included in the cache keys")
    ap.add_argument("--relative-sources", action="store_true",
                    help="spell crate roots relative to --rattle for reproducible source locations")
    ap.add_argument("--jobs", type=int, default=2, help="compiler processes at once (default 2)")
    ap.add_argument("--slot", help="a lock folder held (mkdir) only while our processes run")
    ap.add_argument("--slot-poll", type=float, default=10, help="seconds between tries to take the slot")
    ap.add_argument("--yield-every", type=int, default=0, help="seconds: then drain, release the slot, pause")
    ap.add_argument("--yield-pause", type=int, default=30)
    ap.add_argument("--progress-seconds", type=int, default=0,
                    help="periodically report completed steps on Linux, 0 disables")
    ap.add_argument("--max-hours", type=float, default=0, help="start no step after this long")
    ap.add_argument("--link", action="store_true", help="link the binary crate when every object is built")
    ap.add_argument("--ignore-dep", action="append", metavar="CRATE:DEP[:STEP]",
                    help="leave DEP's interface and codegen-interface hashes (or only STEP's) out of CRATE's key: "
                    "a deliberately wrong cutoff, for the negative control")
    ap.add_argument("--no-adopt", dest="adopt", action="store_false",
                    help="do not take over a selfbuild-2 store's entries (same sources, built against the same files)")
    ap.add_argument("--rebuild-stale", action="store_true", help="rebuild a crate the built-against check rejects")
    ap.add_argument("--retry-failed", action="store_true", help="rerun steps whose failure is cached")
    ap.add_argument("--objects-only-for-targets", action="store_true",
                    help="crates below the targets need only their interfaces (a CI job per level)")
    ap.add_argument("--deps-cached-only", action="store_true",
                    help="fail, rather than build, a crate below the targets that the store lacks")
    ap.add_argument("--dry-run", action="store_true", help="print the keys, run nothing")
    ap.add_argument("--check", help="graph: compare with this .crates file")
    ap.add_argument("--levels-json", action="store_true", help="graph: print the crates by DAG level, as JSON")
    ap.add_argument("--procs", type=int, nargs="+", default=[1, 2, 4], help="plan: processes to simulate")
    ap.add_argument("--metric", choices=("wall", "cpu"), default="wall", help="plan: wall time or user+sys CPU time")
    ap.add_argument("--any-key", action="store_true", help="plan: a crate's last measured time under any key")
    ap.add_argument("--table", action="store_true", help="plan: also print every step's time and RSS")
    ap.add_argument("--stage0-seconds", type=float, help="plan: stage0's wall time, to compare")
    ap.add_argument("--graph-dir", help="predict: the folder of graph.json and regions.py "
                    "(default: RATTLE/tools/arm64-port/graph)")
    args = ap.parse_args()
    if args.jobs < 1 or args.progress_seconds < 0:
        ap.error("jobs must be positive and progress-seconds must be nonnegative")
    args.rattle = os.path.abspath(args.rattle)
    if args.relative_sources:
        args.adopt = False  # legacy keys represent absolute source paths
    if args.compile_target:  # as a step option, so it is in the key of every crate
        args.step_option = (args.step_option or []) + ["--target", args.compile_target]
    if args.command == "build":
        if not args.stage1 or not args.store:
            ap.error("build needs --stage1 and --store")
        try:
            if os.getpriority(os.PRIO_PROCESS, 0) < 10:
                os.setpriority(os.PRIO_PROCESS, 0, 10)
        except (AttributeError, OSError):
            pass
        return Build(args).run()
    if args.command in ("plan", "verify") and not args.store:
        ap.error("%s needs --store" % args.command)
    return {"graph": cmd_graph, "plan": cmd_plan, "verify": cmd_verify, "predict": cmd_predict}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
