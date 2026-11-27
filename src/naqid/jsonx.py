"""Tolerant JSON extraction for model output.

Local models wrap JSON in prose, code fences or <think> blocks, leave trailing
commas, or get cut off by the token limit. This recovers what is recoverable
and raises ValueError for the rest, so the caller can count a parse failure
instead of crashing or guessing.
"""
from __future__ import annotations

import json
import re
from typing import Any

_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _balanced(text: str, start: int) -> str:
    """Return the JSON value starting at text[start], closing it if truncated."""
    stack = []
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
            if not stack:
                return text[start:i + 1]
    # Truncated output: close the open string and every open container.
    tail = text[start:].rstrip()
    if in_str:
        tail += '"'
    tail = re.sub(r"[,:]\s*$", "", tail)
    return tail + "".join(reversed(stack))


def extract_json(text: str) -> Any:
    if text is None:
        raise ValueError("empty model output")
    cleaned = _THINK_RE.sub("", text).strip()
    if not cleaned:
        raise ValueError("empty model output")
    candidates = [cleaned]
    candidates += [m.strip() for m in _FENCE_RE.findall(cleaned)]
    for opener in ("{", "["):
        pos = cleaned.find(opener)
        if pos >= 0:
            candidates.append(_balanced(cleaned, pos))
    for cand in candidates:
        for attempt in (cand, _TRAILING_COMMA_RE.sub(r"\1", cand)):
            try:
                return json.loads(attempt)
            except (ValueError, TypeError):
                continue
    raise ValueError("no JSON value found in model output")
