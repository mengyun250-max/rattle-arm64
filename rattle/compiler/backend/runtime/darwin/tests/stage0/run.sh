#!/opt/homebrew/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# run.sh MODE OUT: checks the runtime's macos_arm64 module through stage0's reference front end, with
# BACKEND=backend-a64, on a core base WORK (BASE, by default scratch/P0/base-core). It copies what it
# checks into OUT/tree first, so that edits made meanwhile don't mix in.
#
#   words     src/macos_arm64/{encode,words,routines,start,spawn}.rt under the stand-in root of
#             words/rtmac, and words/app, which prints every routine's words. The program runs here;
#             compare_words.py checks its words against the twins in ../twins.S (test_threads --dump).
#   front     the real src/macos_arm64.rt and its children under front/runtime, a stand-in of the
#             crate root with the real selection of Starter::MacosArm64, on the real A64 assembler
#             (arm64/assembler and arm64/encode) and the stand-ins of front/{std,limits,base,object}.
#             front/app needs every function, so a refusal is an error and not a skipped item.
#   negative  front, with one type error put into the copy of macos_arm64.rt: it must fail.
#
# It takes no lock: the caller holds a build-lock slot. JOBS defaults to 1. ANTT_CACHE_DIR defaults
# to OUT/cache, an APFS clone of P1.10's backend-a64 cache (stage0's step modules are all Build.*).
set -uo pipefail
[ $# = 2 ] || { echo "usage: run.sh words|front|negative OUT" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../../../../.." && pwd)
src=$repo/compiler/backend/runtime/src
mode=$1
mkdir -p "$2" && out=$(cd "$2" && pwd)
base=${BASE:-/Volumes/StorSSD/rattle/scratch/P0/base-core}
export JOBS=${JOBS:-1} BACKEND=backend-a64 SKIP_BACKEND_PROOF=1
if [ -z "${ANTT_CACHE_DIR:-}" ]; then
  [ -d "$out/cache" ] || cp -cR /Volumes/StorSSD/rattle/scratch/w2-P1.10/cache-a64 "$out/cache"
  export ANTT_CACHE_DIR=$out/cache
fi

tree=$out/tree
rm -rf "$tree" "$out/work" "$out/program" "$out/program.sums.new"
mkdir -p "$tree"
children=(encode words routines start spawn)
case $mode in
  words)
    cp -R "$here/words/rtmac" "$here/words/app" "$tree/"
    mkdir -p "$tree/rtmac/macos_arm64"
    for f in "${children[@]}"; do cp "$src/macos_arm64/$f.rt" "$tree/rtmac/macos_arm64/"; done
    printf 'core %s\nrtmac %s\nos %s rtmac\n' "$repo/library/core/src/lib.rt" "$tree/rtmac/lib.rt" \
      "$tree/app/main.rt" > "$tree/crates"
    ;;
  front | negative)
    cp -R "$here/front/std" "$here/front/limits" "$here/front/base" "$here/front/object" \
      "$here/front/runtime" "$here/front/app" "$tree/"
    mkdir -p "$tree/arm64"
    cp -R "$repo/compiler/backend/arm64/encode/src" "$tree/arm64/encode"
    cp -R "$repo/compiler/backend/arm64/assembler/src" "$tree/arm64/assembler"
    cp "$src/macos_arm64.rt" "$tree/runtime/"
    mkdir -p "$tree/runtime/macos_arm64"
    for f in "${children[@]}"; do cp "$src/macos_arm64/$f.rt" "$tree/runtime/macos_arm64/"; done
    if [ "$mode" = negative ]; then
      # A u32 where spawn::spawn takes a u64.
      perl -pi -e 's/&spawn::spawn\(reserve\), entry/&spawn::spawn(reserve as u32), entry/' \
        "$tree/runtime/macos_arm64.rt"
      grep -q 'spawn::spawn(reserve as u32)' "$tree/runtime/macos_arm64.rt" || exit 3
    fi
    {
      echo "core $repo/library/core/src/lib.rt"
      echo "arm64_encode $tree/arm64/encode/lib.rt"
      echo "std $tree/std/lib.rt"
      echo "limits $tree/limits/lib.rt std"
      echo "base $tree/base/lib.rt std"
      echo "object $tree/object/lib.rt base std"
      echo "assembler $tree/arm64/assembler/lib.rt arm64_encode limits object std"
      echo "runtime $tree/runtime/lib.rt assembler base limits object std"
      echo "app $tree/app/main.rt runtime base object std"
    } > "$tree/crates"
    ;;
  *) echo "run.sh: no mode $mode" >&2; exit 2 ;;
esac
(cd "$tree" && find . -name '*.rt' -print0 | sort -z | xargs -0 shasum -a 256) > "$out/tree.sums"

start=$(date +%s)
WORK=$out/work /opt/homebrew/opt/coreutils/libexec/gnubin/timeout 5400 /usr/bin/time -l \
  nice -n 10 bash "$repo/bootstrap/stage0-cache.sh" "$base" "$tree/crates" "$out/program" \
  > "$out/stage0.out" 2> "$out/stage0.err"
status=$?
echo "$mode: stage0 status $status in $(($(date +%s) - start)) s"
grep -E 'maximum resident' "$out/stage0.err" | sed 's/^ */peak rss: /'
grep -E '^skipped ' "$out/stage0.err" | grep -iE 'macos|rtmac|runtime' | head -20
if [ "$mode" = negative ]; then
  grep -v '^skipped ' "$out/stage0.err" | grep -iE 'error|mismatch|expected' | head -5
  [ $status != 0 ] && { echo "negative: refused, as it must be"; exit 0; }
  echo "negative: FAIL, the type error was accepted"
  exit 1
fi
if [ $status != 0 ]; then
  grep -v '^skipped ' "$out/stage0.err" | tail -15
  exit 1
fi
file "$out/program"
codesign -v "$out/program" && echo "codesign ok"
if [ "$mode" = words ]; then
  "$out/program" > "$out/rattle.dump"
  code=$?
  echo "words: the program exited $code (42: every routine whole)"
  bash "$here/../run_threads.sh" "$out/c" > "$out/c.log" 2>&1
  echo "C tests: $(tail -1 "$out/c.log")"
  "$out/c/test_threads" --dump > "$out/twins.dump"
  python3 -I "$here/../compare_words.py" "$out/rattle.dump" "$out/twins.dump"
  compared=$?
  [ $code = 42 ] && [ $compared = 0 ] || exit 1
fi
exit 0
