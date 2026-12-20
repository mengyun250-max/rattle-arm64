# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# source bootstrap/mac-env.sh: sets up a shell on macOS for the bootstrap's scripts. They need GNU's sed, grep,
# awk, find, xargs and coreutils, and Bash 4.4 or later, so those come first on the PATH. Homebrew has them:
#
#   brew install bash coreutils findutils gawk gnu-sed grep
#
# macOS's own awk can't parse some of the scripts, as reference/mounts/generate.sh's `print "", $1 == "enum" ? ..`.
#
# It also chooses the antt that was built for this machine, its cache, and how many antt run at once.
# reference/stage0/stage0.sh and bootstrap/assemble.sh source it themselves on macOS. Sourcing it again
# changes nothing. It is plain sh, so zsh and the system's Bash 3.2 can source it too.

if [ "$(uname -s)" = Darwin ]; then
  rattle_brew=${HOMEBREW_PREFIX:-/opt/homebrew}
  rattle_gnu=$rattle_brew/opt/coreutils/libexec/gnubin:$rattle_brew/opt/findutils/libexec/gnubin
  rattle_gnu=$rattle_gnu:$rattle_brew/opt/gawk/libexec/gnubin:$rattle_brew/opt/gnu-sed/libexec/gnubin
  rattle_gnu=$rattle_gnu:$rattle_brew/opt/grep/libexec/gnubin:$rattle_brew/bin
  case ":$PATH:" in
    ":$rattle_gnu:"*) ;;
    *) PATH=$rattle_gnu:$PATH ;;
  esac
  export PATH

  # The repository's folder, from this file's: $BASH_SOURCE in Bash, and the sourced file's path in zsh.
  if [ -n "${BASH_SOURCE:-}" ]; then rattle_here=$BASH_SOURCE
  elif [ -n "${ZSH_VERSION:-}" ]; then eval 'rattle_here=${(%):-%x}'
  else rattle_here=$0
  fi
  rattle_repo=$(cd "$(dirname "$rattle_here")/.." && pwd -P)

  export ANTT=${ANTT:-$rattle_repo/build/cargo-mac/release/antt}
  # antt keys its cache by its own build id, so a folder beside the repository serves every checkout of it.
  if [ -z "${ANTT_CACHE_DIR:-}" ] && [ -d "$rattle_repo/../antt-cache" ]; then
    ANTT_CACHE_DIR=$(cd "$rattle_repo/../antt-cache" && pwd -P)
  fi
  [ -z "${ANTT_CACHE_DIR:-}" ] || export ANTT_CACHE_DIR
  # Two antt at once, unless JOBS says otherwise. Each may take up to $JOB_MEMORY GiB, 4 by default.
  export JOBS=${JOBS:-2}
  # The oldest macOS the programs and C pieces are built for. Without it clang and ld take the SDK's
  # version, and a program built on macOS 26 is killed at launch on macOS 15. 13.0 is the oldest the
  # shim compiles for (mkfifoat).
  export MACOSX_DEPLOYMENT_TARGET=${MACOSX_DEPLOYMENT_TARGET:-13.0}
  export RATTLE_MAC_ENV=1

  # `command` passes over an interactive shell's aliases and functions of these names, which scripts don't see.
  rattle_missing=
  rattle_gnu() { command "$1" --version 2> /dev/null | command grep -q "$2" || rattle_missing="$rattle_missing $3"; }
  rattle_gnu sed 'GNU sed' gnu-sed
  rattle_gnu grep 'GNU grep' grep
  rattle_gnu find 'GNU findutils' findutils
  rattle_gnu awk 'GNU Awk' gawk
  rattle_gnu realpath 'GNU coreutils' coreutils
  command bash -c '((BASH_VERSINFO[0] * 100 + BASH_VERSINFO[1] >= 404))' 2> /dev/null || rattle_missing="$rattle_missing bash"
  unset -f rattle_gnu
  unset rattle_brew rattle_gnu rattle_here rattle_repo
  if [ -n "$rattle_missing" ]; then
    echo "error: the bootstrap needs GNU tools first on the PATH; run: brew install$rattle_missing" >&2
    unset rattle_missing
    return 1 2> /dev/null || exit 1
  fi
  unset rattle_missing
  [ -x "$ANTT" ] || echo "warning: $ANTT is not an executable; build antt, or set ANTT" >&2
fi
