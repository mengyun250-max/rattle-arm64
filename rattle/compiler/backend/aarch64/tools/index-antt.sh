#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Settings for each AnTT subprocess, including the ones run by xargs.
set -euo pipefail
args=()
for arg in "$@"; do
    if [[ $arg == 256GiB ]]; then arg=${INDEX_LIMIT:-3800MiB}; fi
    args+=("$arg")
done
exec "$INDEX_ANTT" "${args[@]}" --no-cache --arena-nodes "${INDEX_ARENA:-48000000}"
