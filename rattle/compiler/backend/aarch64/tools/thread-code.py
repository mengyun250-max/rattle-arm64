#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check or regenerate the two inlined Linux thread fragments."""
from argparse import ArgumentParser
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]


def assemble(cc):
    """Read position-independent, relocation-free sections of ELF64."""
    with tempfile.TemporaryDirectory() as work:
        obj = Path(work) / 'thread.o'
        subprocess.run([*shlex.split(cc), '-g0', '-c', root / 'runtime/threads.S', '-o', obj], check=True)
        data = obj.read_bytes()
    if data[:6] != b'\x7fELF\x02\x01' or data[16:20] != b'\x01\0\xb7\0':
        raise SystemExit('expected an AArch64 ELF64 relocatable object')
    start, = struct.unpack_from('<Q', data, 40)
    step, count, strings = struct.unpack_from('<HHH', data, 58)
    headers = [struct.unpack_from('<IIQQQQIIQQ', data, start + i * step) for i in range(count)]

    def contents(h):
        return data[h[4]:h[4] + h[5]]

    table = contents(headers[strings])
    parts = {}
    for i, header in enumerate(headers):
        name = table[header[0]:].split(b'\0')[0].decode()
        if name in ('.text.initial_tls', '.text.spawn', '.text.after_fork'):
            if any(h[1] in (4, 9) and h[7] == i for h in headers):
                raise SystemExit(f'{name} contains unresolved relocations')
            if not header[5] or header[5] % 4:
                raise SystemExit(f'invalid size for {name}')
            parts[name[6:]] = [v[0] for v in struct.iter_unpack('<I', contents(header))]
    if set(parts) != {'spawn', 'initial_tls', 'after_fork'}:
        raise SystemExit('missing code sections')
    return parts


def update(path, code, check):
    text = path.read_text()
    before, begin, rest = text.partition('// BEGIN generated from runtime/threads.S\n')
    _, end, after = rest.partition('// END generated from runtime/threads.S\n')
    if not begin or not end:
        raise SystemExit(f'missing markers in {path}')
    result = before + begin + code + end + after
    if text != result:
        if check:
            raise SystemExit(f'stale thread code in {path}')
        path.write_text(result)


parser = ArgumentParser(description=__doc__)
parser.add_argument('--cc', default='cc', help='C compiler targeting AArch64 Linux')
parser.add_argument('--write', action='store_true')
args = parser.parse_args()
rs = []
rt = []
for name, words in sorted(assemble(args.cc).items()):
    rs.append(f'pub fn {name}(a: &mut Assembler) {{')
    rt.append(f'fn {name}(p: *mut u8) {{')
    for word in words:
        rs.append(f'    a.emit(0x{word:08x});')
        rt.append(f'    emit(p, 0x{word:08x});')
    rs.extend(['}', ''])
    rt.extend(['}', ''])
    print(name, len(words), 'instructions')
update(root / 'src/threads.rs', '\n'.join(rs), not args.write)
update(root / 'bootstrap/seed.rt', '\n'.join(rt), not args.write)
