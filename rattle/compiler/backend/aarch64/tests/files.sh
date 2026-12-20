#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Optional application-level check on a Linux AArch64 host.
set -euo pipefail
native=$(realpath "${1:?provide path to bin/rattle-native}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
mkdir "$work/fixtures"
"$native" --unproved --std tests/indexed/files.rt -o "$work/files"
cd "$work/fixtures"
status=0
timeout 10 "$work/files" || status=$?
echo "std::fs create, write, read, metadata, rename and cleanup returned $status"
test "$status" = 0
test ! -e scratch
