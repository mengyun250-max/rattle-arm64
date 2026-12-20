# SPDX-License-Identifier: Apache-2.0
"""Read the runtime's expectations independently of executable instructions."""
import hashlib
import re
from pathlib import Path

ROOT = Path("compiler/backend/runtime/src")
# A new or unparsed table must not silently reduce the set of obligations.
TABLES = {
    "calls.rt": "9e6a26abbe3239b13183ecf08ce993f5c9b4797645d4adc7b55aa65bcb0ec3fe",
    "arm64_linux/numbers.rt": "bdd24a83271e21c8b5286ef4e03df990d90db99fed163d3ec2a9b784688c2817",
}
COMPAT = 65535


def catalog():
    data = {}
    for name, expected in TABLES.items():
        blob = (ROOT / name).read_bytes()
        if hashlib.sha256(blob).hexdigest() != expected:
            raise ValueError(f"review updated system call metadata before using {name}")
        data[name] = blob.decode("utf-8")
    calls = re.findall(r'^\s*\("([a-zA-Z0-9_]+)", (\d+), (\d+)\),', data["calls.rt"], re.M)
    routes = re.findall(r'^\s*(\d+) => (\d+|COMPAT),', data["arm64_linux/numbers.rt"], re.M)
    numbers = {int(n): COMPAT if raw == "COMPAT" else int(raw) for n, raw in routes}
    if len(routes) != 212 or len(numbers) != 212 or set(numbers) != {int(n) for _, n, _ in calls}:
        raise ValueError("unexpected syscall model numbers")
    entries = {name: (int(n), int(mask), numbers[int(n)]) for name, n, mask in calls}
    if len(calls) != 301 or len(entries) != 301 or sum(n == COMPAT for _, _, n in entries.values()) != 53:
        raise ValueError("unexpected syscall names or route count")
    return entries


def resolve(symbols, selected):
    allowed = catalog()
    names = list(allowed) if not selected else selected
    if len(set(names)) != len(names) or not set(names).issubset(allowed):
        raise ValueError("expected distinct syscall names from calls.rt")
    wanted = set(names)
    adapter = "__a64_compat"
    if any(allowed[name][2] == COMPAT for name in names):
        wanted.add(adapter)
    matched = {}
    for label, address, size in symbols:
        if label not in wanted:
            continue
        if label in matched or address % 4 or size % 4 or not size:
            raise ValueError(f"duplicate or malformed ELF function {label}")
        matched[label] = (address, size)
    missing = sorted(wanted.difference(matched))
    if missing:
        raise ValueError(f"missing {len(missing)} functions including {missing[0]}, "
                         "use an incremental build or select existing wrappers with --call NAME")
    target = matched[adapter][0] if adapter in matched else 0
    sites = []
    for name in names:
        model, mask, number = allowed[name]
        address, span = matched[name]
        if span > 108:  # 6 optional narrows + at most 21 other words
            raise ValueError(f"unexpected syscall function size for {name}")
        sites.append(dict(name=name, offset=address, span=span, model=model, mask=mask, number=number))
    intervals = sorted((a, a + n) for a, n in matched.values())
    if any(x[1] > y[0] for x, y in zip(intervals, intervals[1:])):
        raise ValueError("overlapping syscall functions")
    return target, sites


def requests(target, sites):
    # No text, symbol names or code from the inspected file enters AnTT.
    rows = ["    record {{ offset = {offset:#x}; span = {span}; model = {model}; "
            "mask = {mask}; number = {number} }}".format(**q) for q in sites]
    return "\n".join((
        "-- SPDX-License-Identifier: Apache-2.0",
        "-- Runtime metadata and actual ELF function boundaries.",
        "from Prim.Native.Nat use ℕ",
        "from std.List use List, [], ◌∷◌",
        "from A64Calls.Sites use Site",
        "",
        "abbrev pub target : ℕ",
        f"target = {target:#x}",
        "",
        "abbrev pub sites : List Site",
        "sites = [",
        ",\n".join(rows) + " ]",
        "",
    ))


def mutations(sites):
    """Alter instruction bytes without changing the independent expectations."""
    narrowed = next((q for q in sites if q["mask"] % 64), None)
    if narrowed:
        # MOV Wi,Wi to MOV Xi,Xi, retaining both encoded register numbers.
        yield narrowed["offset"], 1 << 31, "argument width"
    direct = next((q for q in sites if q["number"] != COMPAT), None)
    if direct:
        yield direct["offset"] + direct["span"] - 20, 32, "Linux number"
        yield direct["offset"] + direct["span"] - 8, 1 << 16, "restore source"
    compat = next((q for q in sites if q["number"] == COMPAT), None)
    if compat:
        yield compat["offset"] + compat["span"] - 44, 1, "adapter BL"
        yield compat["offset"] + compat["span"] - 24, 2, "vector restore register"


# Fixed order of the reviewed obligations in A64Adapters.Lib. Rattle's
# runtime emits every one on an incremental link, regardless of its main.
ROUTE_NAMES = (
    "pipe", "eventfd", "inotify_init", "getpgrp", "access", "mkdir", "rename", "link",
    "symlink", "readlink", "mknod", "chmod", "unlink", "rmdir", "chown", "lchown",
    "open", "openat",
)
DISPATCH_NAMES = ROUTE_NAMES + (
    "openat2", "dup2",
    "stat", "lstat", "fstat", "newfstatat",
    "getdents", "utime", "utimes", "futimesat",
    "epoll_create", "epoll_wait", "epoll_ctl_add", "epoll_ctl_del",
    "epoll_ctl_mod", "time", "fcntl_dupfd", "fcntl_getfd",
    "fcntl_setfd", "fcntl_getfl", "fcntl_getlk", "fcntl_setlk",
    "fcntl_setlkw", "fcntl_ofd_getlk", "fcntl_ofd_setlk", "fcntl_ofd_setlkw",
    "fcntl_dupfd_cloexec", "fcntl_setpipe_sz", "fcntl_getpipe_sz", "fcntl_add_seals",
    "fcntl_get_seals", "poll", "select", "epoll_pwait",
    "epoll_pwait2",
)

FCNTL_NAMES = tuple(name for name in DISPATCH_NAMES if name.startswith("fcntl_"))

# Input-dependent calls with linked local returns, or checked requests and
# returns. This group includes the memory-bearing paths, not just NULL.
CONDITIONAL_NAMES = (
    "dup2", "epoll_create", "epoll_ctl_add", "epoll_ctl_del", "epoll_ctl_mod",
    "stat", "lstat", "fstat", "newfstatat", "time",
    "poll", "utime", "utimes", "futimesat", "select",
)


def adapter_slots(sites):
    lines = [
        "-- SPDX-License-Identifier: Apache-2.0",
        "-- Wrapper boundaries and metadata. See A64Adapters for obligations.",
        "from A64Calls.Sites use Site",
    ]
    for index, site in enumerate(sites):
        lines.extend((
            "", f"abbrev pub slot{index} : Site",
            f"slot{index} = " + "record {{ offset = {offset:#x}; span = {span}; model = {model}; "
            "mask = {mask}; number = {number} }}".format(**site),
        ))
    return "\n".join(lines) + "\n"
