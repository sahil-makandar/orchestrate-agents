"""Fixed dev/holdout split: each sample group is split separately with seed 2026, 30% held out.

The ids are written once to split.json. Holdout cases are scored only with --final.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

SEED = 2026
PATH = Path(__file__).with_name("split.json")
GROUPS = {
    "templated": [f"case_{n:02d}" for n in range(2, 32)],
    "bespoke": ["case_01", "case_32", "case_33", "case_34", "case_35", "case_636", "case_637"],
}


def build() -> dict:
    split = {"seed": SEED, "dev": [], "holdout": []}
    for name in sorted(GROUPS):
        ids = list(GROUPS[name])
        held = set(random.Random(SEED).sample(ids, round(len(ids) * 0.3)))
        split["dev"] += [i for i in ids if i not in held]
        split["holdout"] += [i for i in ids if i in held]
    return split


def load() -> dict:
    if not PATH.exists():
        PATH.write_text(json.dumps(build(), indent=1) + "\n", encoding="utf-8", newline="\n")
    return json.loads(PATH.read_text(encoding="utf-8"))
