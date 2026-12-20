#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# No build or external source tree is needed for these stdin checks.
set -euo pipefail
parse=$(realpath "${1:?provide path to rattle-parse}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT

printf '%s\n' 'struct T;' 'impl T { fn f() { fn inner() { let n = 1; } } }' > "$work/sample"
timeout 10 "$parse" <"$work/sample" >"$work/result"
grep -Fx "bytes=$(wc -c < "$work/sample") items=4 function_bodies=2" "$work/result"

reject() {
    local code=$1 prefix=$2 input=$3 status=0
    printf '%b' "$input" | timeout 10 "$parse" >"$work/result" 2>"$work/log" || status=$?
    test "$status" = "$code"
    test ! -s "$work/result"
    grep -Fq "$prefix" "$work/log" || { cat "$work/log" >&2;exit 1; }
}
reject 1 'stdin:1:4: Expected(Identifier)' 'fn ('
reject 1 'stdin:2:26: ExpectedExpression' 'struct S;\nimpl S {fn f() { let x = ; }}\n'
reject 1 'stdin:3:16: ExpectedExpression (byte 44)' 'fn outer() {\n   fn local() {\n       let x = ;\n   }\n}\n'
reject 1 'stdin:1:35: ExpectedExpression (byte 34)' 'mod x { trait T { fn a(){ let x = ; } } }'
reject 1 'stdin:1:41: ExpectedExpression (byte 40)' 'impl S {fn f() { let s = "雪"; let x = ; }}'
reject 2 'UTF-8' '\377'
echo 'Parsed a method and its local function, rejected invalid declarations, bodies and UTF-8'
