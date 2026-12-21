# SPDX-License-Identifier: Apache-2.0
"""A matched but unsafe pair of MIR and ARM64 expressions for charged."""
import json
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from certificate import checksum, decode_mir
from machine import expect_mismatch, verify_integer


def test(output):
    with (output / "forward-total.json").open(encoding="utf-8") as report:
        info = json.load(report)["instance"]
    caller = info["caller"]
    elf = bytearray((output / "debit").read_bytes())
    mir = (output / "debit.mir").read_bytes()
    _, _, crates = decode_mir(mir)
    body, = [body for rows, _ in crates for ident, body in rows if ident == caller["id"]]

    # Replace balance - remaining by width - remaining in BOTH inputs.
    # For (10, 0, 1) that would be 1 - 10, an invalid strict subtraction.
    # Both copies are temporary proof inputs. Never execute the changed ELF.
    load = info["call"]["address"] + 8
    if (len(body) != 76 or body[69:73] != bytes([0, 0, 0, 4]) or mir[:-8].count(body) != 1
            or struct.unpack_from("<I", elf, load)[0] != 0xf85e83a6):
        raise ValueError("cannot identify the two operands of the checked charge computation")
    struct.pack_into("<I", elf, load, 0xf85d83a6)  # LDUR X6, slot 2
    changed = mir[:-8].replace(body, body[:70] + bytes([2]) + body[71:])
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        image, verdict = root / "changed", root / "changed.mir"
        image.write_bytes(elf)
        verdict.write_bytes(changed + checksum(changed))
        options = dict(elf_path=image, mir_path=verdict, report=None, negative=False,
                       symbol=info["symbol"], function_id=info["id"], caller_id=caller["id"])
        conditional, total = root / "conditional", root / "total"
        conditional.mkdir()
        total.mkdir()
        verify_integer("forward", work=conditional, **options)
        try:
            verify_integer("forward-total", work=total, **options)
        except ValueError as exc:
            if "rejected:user" not in str(exc):
                raise
            if expect_mismatch(total / "src", "A64Candidate") != ["initialized"]:
                raise ValueError("matched mutation must fail only at the totality obligation") from exc
        else:
            raise ValueError("an unrelated argument incorrectly bounded the reply")
    print("Matched width - remaining accepted conditionally, rejected at initialized")


if __name__ == "__main__":
    test(Path(sys.argv[1]))
