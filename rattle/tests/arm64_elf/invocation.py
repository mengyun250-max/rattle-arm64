# SPDX-License-Identifier: Apache-2.0
"""Additional startup proof. Only decimal bytes from the JSON enter AnTT."""
import hashlib
import json
import struct
from pathlib import Path

from certificate import list_of


IMPORTS = ("use A64Initial.Boot as Boot\nuse A64Initial.StackPlan as Stack\n"
           "from A64Initial.Vectors use Command, needed\n")
REQUIRED = {"command", "sizes", "arrival", "actual_requests", "contents", "startup_audit",
            "execution", "invocation", "inputs_agree", "loaded_run", "profile_behavior"}


def strings(items):
    if not isinstance(items, list) or any(not isinstance(s, str) or "\0" in s for s in items):
        raise ValueError("each invocation vector must be a list of NUL-free strings")
    return [s.encode("utf-8") for s in items]


def fields(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("duplicate field in invocation")
    return result


def vector(items):
    return list_of(list_of(map(str, item)) for item in items)


def stack(env, soft):
    # Diagnostics only. Recompute all three numbers in AnTT, compare
    # the fifth SVC with the proof-side request and recheck execution.
    if type(soft) is not int or not 0 <= soft < 1 << 64:
        raise ValueError("stack_limit_bytes must be an unsigned 64-bit integer")
    fallback = soft if 0 < soft <= 1 << 40 else 1 << 23
    n = fallback
    for entry in env:
        if entry.startswith(b"RATTLE_STACK_BYTES="):
            n = 0
            for x in entry[len(b"RATTLE_STACK_BYTES="):]:
                n = n * 10 + x - 48
                if not 48 <= x <= 57 or n > 1 << 40:
                    n = 0
                    break
    usable = (n + 15) & ~15
    allocation = usable + 0x1d000
    if not n or 0x30000000 + allocation > 0x7fffc000:
        raise ValueError("unsuccessful or overlapping stack configuration")
    return n, usable, allocation, usable != ((fallback + 15) & ~15)


def load(path, grammar):
    data = path.read_bytes()
    value = json.loads(data.decode("utf-8"), object_pairs_hook=fields)
    if (not isinstance(value, dict) or not {"argv", "envp"} <= value.keys()
            or value.keys() - {"argv", "envp", "stack_limit_bytes"}):
        raise ValueError("invocation requires argv, envp and optional stack_limit_bytes")
    args, env = strings(value["argv"]), strings(value["envp"])
    count = len(args) + len(env)
    needed = 8 * (count + 2) + sum(len(s) + 1 for s in args + env) + 1
    if not args or 8 * (count + 3) > 4096 or needed > 4096:
        raise ValueError("invocation requires argv[0] and room for both lists in the modeled pages")
    soft = value.get("stack_limit_bytes", 1 << 23)
    requested, usable, allocation, override = stack(env, soft)
    template = Path(__file__).with_name("Invocation.antt.in").read_text(encoding="utf-8")
    suffix = template.replace("@argv@", vector(args)).replace("@envp@", vector(env))
    for key, field in (("needed", needed), ("soft", soft), ("requested", requested),
                       ("usable", usable), ("allocation", allocation)):
        suffix = suffix.replace(f"@{key}@", str(field))
    summary = {"input_sha256": hashlib.sha256(data).hexdigest(), "argc": len(args),
               "envc": len(env), "argument_bytes": needed,
               "stack_limit_bytes": soft, "requested_stack_bytes": requested,
               "usable_stack_bytes": usable, "stack_mmap_bytes": allocation,
               "environment_resized_stack": override,
               "scope": "A64Initial.Linux.Run with the same exit byte as the reference launch"}
    return suffix.replace("@grammar@", grammar), summary


def constant_argc(elf):
    # MOVZ X0, #1 agrees with LDR X0, [SP] for /app. Additional
    # arguments expose a different pointer table and string copy.
    entry, = struct.unpack_from("<Q", elf, 24)
    if struct.unpack_from("<I", elf, entry)[0] != 0xf94003e0:
        raise ValueError("unexpected Linux entry for argc mutation")
    changed = bytearray(elf)
    struct.pack_into("<I", changed, entry, 0xd2800020)
    return changed


def ignore_stack_env(elf):
    # CMP W0, #256 is never equal after LDRB. This leaves /app with
    # its empty environment unchanged, and ignores a real override.
    entry, = struct.unpack_from("<Q", elf, 24)
    pattern = struct.pack("<II", 0x394001e0, 0x7101481f)
    offset = elf.find(pattern, entry, entry + 0x384)
    if offset < 0 or offset % 4:
        raise ValueError("unexpected Linux stack key for mutation")
    changed = bytearray(elf)
    struct.pack_into("<I", changed, offset + 4, 0x7104001f)
    return changed


def clear_bound(elf):
    # Store XZR instead of X8 for the end of the byte strings. Argument
    # parsing, copying and main's observable exit are otherwise unchanged.
    entry, = struct.unpack_from("<Q", elf, 24)
    pattern = struct.pack("<II", 0xf9000928, 0xf9001520)
    offset = elf.find(pattern, entry, entry + 0x430)
    if offset < 0 or offset % 4:
        raise ValueError("unexpected Linux bounds stores for mutation")
    changed = bytearray(elf)
    struct.pack_into("<I", changed, offset, 0xf900093f)
    return changed
