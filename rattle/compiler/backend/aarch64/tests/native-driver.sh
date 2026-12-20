#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Linux AArch64. Give the root of an extracted native bundle.
set -euo pipefail
src=$(realpath "${1:?expected bundle directory}")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root="$work/standalone compiler"
mkdir -p "$root"/{bin,libexec}
# Deliberately exclude the Rust driver, staged library worker and index.
ln -s "$src/rattle" "$root/rattle"
for f in bin/{rattle-native,antt,rattle-a64-seed} libexec/rattle-native; do
    cp "$src/$f" "$root/$f"
    chmod 700 "$root/$f"
done
export HOME="$work" PATH=/usr/bin:/bin
unset RATTLE_A64_ROOT RATTLE_A64_SEED RATTLE_A64_QUERY ANTT
driver="$root/bin/rattle-native"
cd "$root/rattle/compiler/backend/aarch64"
"$driver" --version
"$driver" --help | grep -q -- "--modules"
"$driver" --unproved bootstrap/driver.rt -o "$work/driver"
cmp "$work/driver" "$root/libexec/rattle-native"
"$work/driver" "$root" --unproved bootstrap/seed.rt -o "$work/seed"
cmp "$work/seed" "$root/bin/rattle-a64-seed"
echo "Native source driver and backend rebuilt byte for byte"
printf '// Port exercise \344\270\255\346\226\207\t"\\\\\n' > "$work/name with spaces.rt"
cat examples/process.rt >> "$work/name with spaces.rt"
"$driver" --unproved "$work/name with spaces.rt" -o "$work/process"
code=0
"$work/process" || code=$?
test "$code" = 71
echo "Escaped input, file I/O, process creation and exit status passed"
cp -R examples/multi "$work/tree"
mkdir "$work/tree/app/.hidden"
printf 'ignore me' > "$work/tree/app/.hidden/bad.rt"
ln -s .. "$work/tree/app/loop"
args=(--unproved --modules --crate "scale=$work/tree/scale/lib.rt" "$work/tree/app/main.rt")
"$driver" "${args[@]}" -o "$work/perimeter"
code=0
"$work/perimeter" || code=$?
test "$code" = 28
echo "Cross-crate calls and hidden directory handling passed"
cp "$work/process" "$work/backup"
printf 'fn main() -> u8 { ' > "$work/error.rt"
ln "$work/error.rt" "$work/alias.rt"
reject() {
    if "$driver" "$@" 2>"$work/diagnostic"; then
        echo "Unexpected compilation success" >&2
        exit 1
    fi
}
reject "${args[@]}" -o "$work/tree/app/dims.rt"
grep -q 'distinct regular file' "$work/diagnostic"
reject --unproved --crate "scale=$work/tree/scale/lib.rt,missing" examples/process.rt -o "$work/process"
grep -q 'dependency must be declared' "$work/diagnostic"
reject examples/process.rt -o "$work/process"
grep -q 'usage:' "$work/diagnostic"
reject --unproved "$work/error.rt" -o "$work/alias.rt"
grep -q 'distinct regular file' "$work/diagnostic"
reject --unproved "$work/error.rt" -o "$work/process"
grep -q 'reference front end rejected' "$work/diagnostic"
cmp "$work/backup" "$work/process"
if compgen -G "$work/*.rattle-*" >/dev/null; then exit 1; fi
echo "Missing consent, output alias and malformed source rejected cleanly"
