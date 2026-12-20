#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Keep only the resolved core index. All parsing steps stay in WORK."""
from pathlib import Path
import argparse
import json
import os

backend = Path(__file__).resolve().parents[1]
reference = backend.parents[2] / "reference"


def project(path):
    """Use relative paths and exactly the reference front end's source mounts."""
    obj = json.loads((reference / "antt-project.json").read_text())
    obj["name"] = "Build"
    obj["mounts"]["RattleReference"] = "."
    obj["mounts"] = {
        name: os.path.relpath(reference / src, path)
        for name, src in obj["mounts"].items()
    }
    return (json.dumps(obj, indent=2) + "\n").encode()


def export(work, target):
    stage = work / "src/Crate_core.antt"
    head, sep, term = stage.read_text().partition("abbrev pub value : Named\nvalue = ")
    if not sep or not term.startswith("record {failures = []; count = 0;"):
        raise SystemExit("expected a resolved first crate with no failures")
    # Preserve aliases used by the upstream value printer. The compact
    # form does not import RattleMini, stage0 or a machine model.
    head = head.split("from RattleStage0 use", 1)[0].replace(
        "from RattleMini.Source use Source\n", "")
    src = target / "src"
    src.mkdir(parents=True, exist_ok=True)
    (target / "antt-project.json").write_bytes(project(target))
    (src / "Lib.antt").write_text("pub mod Every\n")
    with (src / "Every.antt").open("w") as f:
        f.write("-- Copyright 2026 Anthropic PBC\n-- SPDX-License-Identifier: Apache-2.0\n")
        f.write("-- Generated from library/core with RattleStage0. Single-crate form of items_of.\n")
        f.write(head)
        f.write("""from RattleReference.Names.Items use Item
from RattleReference.Prelude use get_or
from RattleReference.Prelude.Failures use Failure
from RattleReference.Tries use Trie, at

record Named : Type 0 where
  failures : List Failure
  count : ℕ
  own : Unit {0} → Trie Item
  indexes : Unit {0} → Items

abbrev resolved : Named
resolved = """)
        f.write(term)
        f.write("""
abbrev pub value : Items
value = record (resolved.indexes tt) {
  earlier = λ id. get_or (at (resolved.own tt) id) 0 no_item;
}
""")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    export(args.work, args.target)
