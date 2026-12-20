#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run from an extracted trusted ARM64 distribution. Optional --cold forces
# on-demand standard-library translation for this one small application.
set -euo pipefail
src=$(realpath "${1:?expected bundle directory}")
mode=${2:---bundled}
[[ $# -le 2 && ($mode == --cold || $mode == --bundled) ]] || exit 2
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
root="$work/native only"
back="rattle/compiler/backend/aarch64"
mkdir -p "$root"/{bin,libexec} "$root/$back" "$root/core-index"
# Exclude both the port's Rust driver and its Python scripts.
for f in bin/{rattle-native,rattle-antt-query,rattle-a64-seed,rattle-a64-std} libexec/rattle-native; do
    install -m 700 "$src/$f" "$root/$f"
done
for f in rattle/{reference,logic,antt} "$back"/{frontend,runtime}; do
    ln -s "$src/$f" "$root/$f"
done
cp -R "$src/core-index"/{src,antt-project.json} "$root/core-index"
table="$root/core-index/stage0.native"
printf 'invalid\n' >"$table"
printf 'saved\n' >"$work/program"
compile() {
    env -i HOME="$work" PATH=/nonexistent LANG=C.UTF-8 \
        "$root/libexec/rattle-native" "$root" --unproved --std \
        "$src/examples/indexed/stdout.rt" -o "$work/program"
}
if compile 2>"$work/log"; then exit 1; fi
grep -q 'invalid library table' "$work/log" || { cat "$work/log" >&2; exit 1; }
test "$(cat "$work/program")" = saved
if [[ $mode == --cold ]]; then
    head -n 2 "$src/core-index/stage0.native" >"$table"
    printf '0\n' >>"$table"
else
    cp "$src/core-index/stage0.native" "$table"
fi
compile 2>"$work/log" || { cat "$work/log" >&2; exit 1; }
cat "$work/log"
if [[ $mode == --cold ]]; then
    grep -Eq 'requested [1-9]' "$work/log"
fi
status=0
"$work/program" >"$work/out" || status=$?
test "$status" = 20
printf 'Rattle std on ARM64\n' | cmp - "$work/out"
if compgen -G "$work/*.rattle-*" >/dev/null; then exit 1; fi
echo "Native std passed ($mode). Invalid table preserved the previous output."
