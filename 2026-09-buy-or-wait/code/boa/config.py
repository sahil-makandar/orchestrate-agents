"""Load config/policy.yaml.

Tries PyYAML first (if installed); otherwise falls back to a small parser
covering exactly the subset of YAML our policy file uses (nested mappings,
scalars, inline flow lists, '#' comments). This keeps the submission
runnable on a bare Python 3 install with no pip install step, while still
using a real YAML parser when one is available.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def _parse_scalar(text: str) -> Any:
    t = text.strip()
    if t == "" or t == "~" or t.lower() == "null":
        return None
    if t.lower() == "true":
        return True
    if t.lower() == "false":
        return False
    if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'")):
        return t[1:-1]
    try:
        return int(t)
    except ValueError:
        pass
    try:
        return float(t)
    except ValueError:
        pass
    return t


def _parse_flow_list(text: str) -> list:
    inner = text.strip()
    assert inner.startswith("[") and inner.endswith("]")
    inner = inner[1:-1].strip()
    if not inner:
        return []
    parts = [p.strip() for p in inner.split(",")]
    return [_parse_scalar(p) for p in parts]


def _strip_comment(line: str) -> str:
    # Our config never needs '#' inside a quoted scalar, so a naive split is safe.
    out = []
    in_quote = None
    for ch in line:
        if in_quote:
            if ch == in_quote:
                in_quote = None
            out.append(ch)
        elif ch in ("'", '"'):
            in_quote = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out)


def _minimal_yaml_load(text: str) -> dict:
    lines = []
    for raw in text.split("\n"):
        line = _strip_comment(raw).rstrip()
        if line.strip() == "":
            continue
        lines.append(line)

    root: dict = {}
    # stack of (indent, container) where container is a dict or list
    stack: list[tuple[int, Any, Any]] = [(-1, root, None)]  # (indent, node, key_in_parent)

    i = 0
    while i < len(lines):
        line = lines[i]
        indent = len(line) - len(line.lstrip(" "))
        content = line.strip()

        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent_indent, parent, _ = stack[-1]

        if content.startswith("- "):
            item_text = content[2:].strip()
            assert isinstance(parent, list)
            parent.append(_parse_scalar(item_text))
            i += 1
            continue

        if ":" not in content:
            i += 1
            continue
        key, _, rest = content.partition(":")
        key = key.strip()
        rest = rest.strip()

        if rest == "":
            # Could be a nested mapping OR a list given as following '- ' lines.
            # Peek ahead to decide.
            next_is_list = (
                i + 1 < len(lines)
                and (len(lines[i + 1]) - len(lines[i + 1].lstrip(" "))) > indent
                and lines[i + 1].strip().startswith("- ")
            )
            new_node: Any = [] if next_is_list else {}
            parent[key] = new_node
            stack.append((indent, new_node, key))
        elif rest.startswith("["):
            parent[key] = _parse_flow_list(rest)
        else:
            parent[key] = _parse_scalar(rest)
        i += 1

    return root


def load_policy(path: str | Path) -> dict:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
        if data is None:
            data = {}
        return data
    except ImportError:
        return _minimal_yaml_load(text)


def default_policy_path() -> Path:
    """config/policy.yaml, resolved relative to this file (not the CWD)."""
    return Path(__file__).resolve().parent.parent / "config" / "policy.yaml"
