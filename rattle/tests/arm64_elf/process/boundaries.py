# SPDX-License-Identifier: Apache-2.0
"""Test bare mappings, arithmetic limits, and certificate/input binding."""
import json
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from certificate import checksum, decode_mir, replay
from machine import check_tree, expect_mismatch


def check(root, name, binary, mir, *, mismatch=None, certificate=None):
    # Only the unmodified outputs of the driver are ever executed.
    image, verdict = root / name, root / (name + ".mir")
    image.write_bytes(binary)
    verdict.write_bytes(mir)
    proof = root / (name + ".json")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        try:
            replay(image, verdict, certificate, work, proof, False, check_tree, expect_mismatch,
                   structural=True)
        except ValueError as exc:
            if mismatch == "transcript" and "certificate does not match" in str(exc):
                print("Different certificate refused before elaboration")
                return
            if mismatch != "route" or "rejected:user" not in str(exc):
                raise
            if set(expect_mismatch(work / "src", "A64Candidate")) != {"route", "open_route"}:
                raise ValueError("expected both reference and general path safety checks to reject") from exc
            print(f"{name} rejected at route")
            return
    if mismatch is not None:
        raise ValueError(f"accepted {name} despite expected failure at {mismatch}")
    result = json.loads(proof.read_text(encoding="utf-8"))
    assert result["arm64"]["construction"] == "process"


def boundaries(out):
    binary = (out / "plus").read_bytes()
    mir = (out / "plus.mir").read_bytes()
    before = struct.pack("<I", 0xd28000a0)  # MOVZ X0, #5
    operand = b"\x01\x06\x03" + struct.pack("<Q", 5)
    if mir[:-8].count(operand) != 1 or binary.count(before) != 1:
        raise ValueError("expected the literal argument to plus(5) exactly once")
    # Modify the same operand in both inputs. MAX - 2 + 2 fits, the
    # next two inputs overflow. This tests the MIR/ELF theorem only.
    for n in (2, 1, 0):
        after = struct.pack("<I", 0x92800000 + (n << 5))  # MOVN X0, #n
        data = mir[:-8].replace(operand, operand[:3] + struct.pack("<Q", 2**64 - 1 - n))
        data += checksum(data)
        check(out, f"max-minus-{n}", binary.replace(before, after), data,
              mismatch=None if n == 2 else "route")
    check(out, "different", binary, mir, mismatch="transcript",
          certificate=out / "debit.certificate.antt")


def bare(out):
    binary = bytearray((out / "debit").read_bytes())
    end = struct.unpack_from("<Q", binary, 248)[0] + struct.unpack_from("<Q", binary, 264)[0]
    binary[40:48] = bytes(8)
    binary[58:64] = bytes(6)
    mir = (out / "debit.mir").read_bytes()
    prefix = b"arm64_debit::"
    edited = mir[:-8].replace(prefix, b"!" * len(prefix))
    edited += checksum(edited)
    if edited == mir or decode_mir(edited) != decode_mir(mir):
        raise ValueError("expected only diagnostic names to change")
    check(out, "bare", binary[:end], edited)


if __name__ == "__main__":
    output = Path(sys.argv[1])
    boundaries(output)
    bare(output)
