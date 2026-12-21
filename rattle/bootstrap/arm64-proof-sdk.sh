#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# From rattle/ after "prepare", install the exact proof sources used by
# the driver. Checked interfaces are optional and compiler-specific.
set -euo pipefail
export LC_ALL=C

# Match the dependency order of the original Bazel proof setup.
libraries() {
    sed -En '/name = "(compiler_logic|stated_logic|logic)"/,/^\)/ s|.*"//(.*)": "(.*)",|\1 \2|p' bazel/BUILD.bazel |
        sed 's|^antt:std|antt/lib|; s|^antt:native|antt/lib/native|; s|^antt:reals|antt/lib/reals|; s|^antt:text|antt/lib/native-text|; s|^antt:|antt/port/|; s|^logic/linux/table|build/call-table|'
    echo 'logic/linux/host RattleLinuxHost'
}
if [[ ${1:-} == --list ]]; then
    libraries
    exit
fi
if (( $# != 1 )); then
    echo "usage: $0 SDK-ROOT" >&2
    exit 2
fi
if [[ ! -s build/compiler/proving/logic-hashes/src/lib.rt || ! -e build/call-table/src/Lib.antt ]]; then
    echo "Run bootstrap/arm64-elf.sh prepare first" >&2
    exit 2
fi
mkdir -p "$1/share"
dest="$(realpath "$1/share")/verify"
if [[ -e $dest || -L $dest ]]; then
    echo "$dest exists; build into an empty SDK directory" >&2
    exit 1
fi
stage=$(mktemp -d "$dest.tmp.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT

# Install files from the manifest only. Follow source links (including
# generated grammar bindings); ship no .oantt caches or host paths.
copy_library() {
    local root=$1 name=$2 dst=$3
    local -a files
    mapfile -t files < <(find -L "$root" -name '*.antt' -printf '%P\n' | sort)
    if (( ! ${#files[@]} )); then
        echo "No AnTT modules for $name in $root" >&2
        return 1
    fi
    mkdir -p "$stage/$dst/$name"
    (cd "$root" && cp --parents -L -- "${files[@]}" "$stage/$dst/$name/")
    bash bazel/hash_library.sh "$name" "$stage/$dst/$name" "${files[@]}"
}
libraries > "$stage/inputs"
while read -r dir name; do
    copy_library "$dir/src" "$name" logic
done < "$stage/inputs" > "$stage/hashes"
read -r -a names < <(sed -n 's/^const LIBRARIES: .* = "\(.*\)";$/\1/p' compiler/cli/rattle/src/arm64/dispatch.rt)
printf '%s\n' "${names[@]}" | cmp - <(cut -d ' ' -f1 "$stage/hashes")
bash bootstrap/arm64-proof-hashes.sh --list > "$stage/extra"
while read -r dir name; do
    copy_library "$dir" "$name" machine
done < "$stage/extra" > "$stage/machine-hashes"
sed '1,/^pub const EXTRA:/d; /^";$/d' compiler/cli/rattle/src/arm64/hashes.rt |
    cmp - "$stage/machine-hashes"
# The compiled-in prefix pins Rattle's original semantics. The remaining
# libraries are passed to "logic" and verified as ordinary dependencies.
sed -n '/^pub const HASHES:/,$ { s/^pub const HASHES: .* = "//; /^";$/d; p; }' \
    build/compiler/proving/logic-hashes/src/lib.rt > "$stage/prefix"
count=$(wc -l < "$stage/prefix")
(( count > 0 ))
head -n "$count" "$stage/hashes" | cmp - "$stage/prefix"
rm "$stage/inputs" "$stage/extra" "$stage/prefix" "$stage/machine-hashes"
chmod -R u=rwX,go=rX "$stage"
mv -T "$stage" "$dest"
echo "ARM64 proof sources installed in $dest"
