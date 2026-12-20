#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
base=$(dirname "$(dirname "$(readlink -f "$0")")")
export RATTLE_A64_QUERY="$base/bin/rattle-antt-query"
exec "$base/libexec/rattle-native" "$base" "$@"
