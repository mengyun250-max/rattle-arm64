#!/opt/homebrew/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Front-end check of the assembler crate and app/main.rt through stage0 (x86 output, not runnable on the
# Mac), on P0's core base, with the stand-ins here for std, object and limits. Holds the build lock, and
# writes under $OUT (by default the P3.4ac scratch folder): s0.out, s0.err, s0.timeline and s0.work.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
P=${OUT:-/Volumes/StorSSD/rattle/scratch/w2-P3.4ac/s0} lock=/Volumes/StorSSD/rattle/.buildlock
mkdir -p "$P"
until mkdir "$lock" 2>/dev/null; do sleep 20; done
trap 'rmdir "$lock"' EXIT
echo "lock taken $(date '+%F %T')" > "$P/s0.timeline"
cd "$here/../../../../../.."
export JOBS=4 SKIP_BACKEND_PROOF=1 ANTT_CACHE_DIR=/Volumes/StorSSD/rattle/antt-cache
rm -rf "$P/s0.work" "$P/s0.elf.sums.new"
s=$(date +%s)
WORK=$P/s0.work /opt/homebrew/opt/coreutils/libexec/gnubin/timeout 5400 /usr/bin/time -l \
  bootstrap/stage0-cache.sh /Volumes/StorSSD/rattle/scratch/P0/base-core \
  "$here/crates" "$P/s0.elf" > "$P/s0.out" 2> "$P/s0.err"
st=$?
echo "status $st wall $(( $(date +%s) - s )) s, ended $(date '+%F %T')" >> "$P/s0.timeline"
exit $st
