#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise real Rattle linker records and independently decode the ELF words."""
import argparse
import struct
import subprocess
import tempfile


def link(exe, words, patches, expected):
    # Positions count instruction words. Seek over the zero-filled spans so
    # --wide never needs a 128 MiB bytes object.
    with tempfile.TemporaryFile() as req, tempfile.TemporaryFile() as elf:
        req.write(struct.pack("<8s4Q", b"RA64ELF\x02", 4 * words, 0, 0, len(patches)))
        next_pc = 0
        for pc, dest, bits, template in patches:
            req.write(struct.pack("<4Q", pc, bits, dest, 0))
            req.seek(4 * (pc - next_pc), 1)
            req.write(struct.pack("<I", template))
            next_pc = pc + 1
        req.truncate(req.tell() + 4 * (words - next_pc))
        req.seek(0)
        result = subprocess.run([exe], stdin=req, stdout=elf, timeout=90)
        assert result.returncode == expected, (patches, result.returncode)
        if expected:
            return
        elf.seek(0)
        header = elf.read(320)
        assert header.startswith(b"\x7fELF\x02\x01") and header[18:20] == b"\xb7\0"
        entry = struct.unpack_from("<Q", header, 24)[0]
        for pc, dest, bits, template in patches:
            elf.seek(320 + 4 * pc)
            word, = struct.unpack("<I", elf.read(4))
            shift = 0 if bits == 26 else 5
            mask = (1 << bits) - 1
            assert word & ~(mask << shift) == template
            field = (word >> shift) & mask
            signed = field if field < (1 << (bits - 1)) else field - (1 << bits)
            assert entry + pc * 4 + signed * 4 == entry + dest * 4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("linker", help="executable built from bootstrap/elf.rt")
    parser.add_argument("--wide", action="store_true", help="include a 128 MiB ELF")
    args = parser.parse_args()
    for bits, op, other in [(19, 0x5400000E, 0xB400001F), (26, 0x14000000, 0x94000000)]:
        h = 1 << (bits - 1)
        if bits == 19 or args.wide:
            link(args.linker, h + 1, [(0, h - 1, bits, op), (h, 0, bits, other)], 0)
        link(args.linker, 2, [(0, 0, bits, other), (1, 0, bits, op)], 0)
        link(args.linker, h + 1, [(0, h, bits, op)], 8)
        if bits == 19:
            link(args.linker, h + 2, [(h + 1, 0, bits, op)], 8)
    for bits, template in [(19, 0x54000010), (19, 0xB4000020), (26, 0x14000001)]:
        link(args.linker, 1, [(0, 0, bits, template)], 8)
    print("Rattle linker signed branch ranges, templates and ELF destinations OK")


if __name__ == "__main__":
    main()
