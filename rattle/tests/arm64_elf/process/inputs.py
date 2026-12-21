# SPDX-License-Identifier: Apache-2.0
"""Launch profiles for the ticket fixture. Never execute a mutated or long image."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from certificate import replay
from invocation import load
from machine import check_tree, expect_mismatch

profile = root / "chain" / "invocation.json"


def native_ticket(out):
    import resource

    command = json.loads(profile.read_text(encoding="utf-8"))
    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
    soft = command["stack_limit_bytes"]
    if hard != resource.RLIM_INFINITY and soft > hard:
        raise SystemExit("native profile requires a hard stack limit of at least 16 MiB")
    resource.setrlimit(resource.RLIMIT_STACK, (soft, hard))
    env = dict(item.split("=", 1) for item in command["envp"])
    os.execve(out / "chain", command["argv"], env)


def rejected_fields(out):
    path = out / "invalid.json"
    for fields in (
        '{"argv":["x"],"envp":[],"envp":[]}',
        '{"argv":["x"],"envp":[],"extra":1}',
        '{"argv":[],"envp":[]}',
        '{"argv":["x"],"envp":["x\\u0000y"]}',
        '{"argv":["x"],"envp":["RATTLE_STACK_BYTES=0"]}',
        '{"argv":["x"],"envp":["RATTLE_STACK_BYTES=1099511627777"]}',
        '{"argv":["x"],"envp":[],"stack_limit_bytes":true}',
        '{"argv":["x"],"envp":[],"stack_limit_bytes":18446744073709551616}',
        json.dumps({"argv": ["x" * 4096], "envp": []}),
    ):
        path.write_text(fields, encoding="utf-8")
        try:
            load(path, "")
        except ValueError:
            continue
        raise ValueError("accepted a malformed or out-of-scope profile")


def ticket(out):
    data = json.loads((out / "chain.json").read_text(encoding="utf-8"))["arm64"]
    if "Allows" not in data["behavior"] or "A64Behavior.Trace.Segment" not in data["memory"]:
        raise ValueError("missing process coverage in the machine report")
    saved = data["invocation"]
    if (saved["argc"], saved["envc"], saved["argument_bytes"], saved["stack_limit_bytes"],
            saved["usable_stack_bytes"], saved["stack_mmap_bytes"]) != (
            4, 2, 129, 16777216, 4194304, 4313088):
        raise ValueError("wrong Linux input dimensions")
    if (data["stack_bytes"], data["caller_bytes"], data["frame_bytes"]) != (384, 112, 496):
        raise ValueError("unexpected caller or chain size")
    # Test an actual startup at the cutoff (round 481 up to 496), then
    # one alignment unit too short. Neither changes the checked file.
    for size in (481, 480):
        name = out / f"stack-{size}.json"
        name.write_text(json.dumps({"argv": ["/app"], "envp": [], "stack_limit_bytes": size}),
                        encoding="utf-8")
        report = out / f"stack-{size}-proof.json"
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            try:
                replay(out / "chain", out / "chain.mir", out / "chain.certificate.antt",
                       work, report, False, check_tree, expect_mismatch, mode="chain",
                       invocation=name)
            except ValueError as exc:
                if size != 480 or "rejected:user" not in str(exc):
                    raise
                if set(expect_mismatch(work / "src", "A64Candidate")) != {"execution"}:
                    raise ValueError("expected failure at the extra route alone") from exc
                if report.exists():
                    raise ValueError("unexpected report for a rejected stack")
                print("Insufficient stack refused at the extra launch only")
                continue
            if size != 481 or json.loads(report.read_text())["arm64"]["invocation"]["usable_stack_bytes"] != 496:
                raise ValueError("incorrect stack cutoff")


if __name__ == "__main__":
    output = Path(sys.argv[1])
    if sys.argv[2:] == ["native"]:
        native_ticket(output)
    rejected_fields(output)
    ticket(output)
