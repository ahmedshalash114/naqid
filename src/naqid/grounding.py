"""Mechanical grounding: a finding must point at code that is really in the diff.

This is the cheapest hallucination filter there is and it needs no model.
A finding survives only if its file is part of the change and either its quoted
evidence appears in that file's hunks or its line number is visible in them.
When the quote is found, the line number is corrected to where the quote
actually is, which repairs the off-by-a-few line numbers small models produce.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Tuple

from .diff import FileDiff
from .schema import Finding

_WS_RE = re.compile(r"\s+")
_LEAD_RE = re.compile(r"^\s*\d*\s*[+\-]?\s*")
MIN_EVIDENCE_CHARS = 6


def _norm(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _norm_evidence_lines(evidence: str) -> List[str]:
    out = []
    for raw in evidence.replace("\\n", "\n").split("\n"):
        line = _norm(raw.strip().strip("`"))
        if len(line) >= MIN_EVIDENCE_CHARS:
            out.append(line)
        else:
            stripped = _norm(_LEAD_RE.sub("", raw))
            if len(stripped) >= MIN_EVIDENCE_CHARS:
                out.append(stripped)
    return out


def resolve_file(name: str, files: Sequence[FileDiff]) -> Optional[FileDiff]:
    name = name.strip().strip("`").lstrip("./")
    if name.startswith(("a/", "b/")):
        name = name[2:]
    for f in files:
        if f.path == name:
            return f
    cands = [f for f in files if f.path.endswith("/" + name) or name.endswith("/" + f.path)]
    if not cands:
        base = name.rsplit("/", 1)[-1]
        cands = [f for f in files if f.path.rsplit("/", 1)[-1] == base]
    uniq = {id(f): f for f in cands}
    return next(iter(uniq.values())) if len(uniq) == 1 else None


def _find_evidence(evidence: str, f: FileDiff, stated_line: int) -> Optional[int]:
    wanted = _norm_evidence_lines(evidence)
    if not wanted:
        return None
    added = f.added_lines()
    hits: List[Tuple[int, int, int]] = []  # (priority, distance, line)
    pools = [(0, added.items()), (1, f.new_lines().items()), (2, f.removed_lines())]
    for prio, pool in pools:
        for no, text in pool:
            t = _norm(text)
            if len(t) < MIN_EVIDENCE_CHARS:
                continue
            for w in wanted:
                if w in t or t in w:
                    hits.append((prio, abs(no - stated_line) if stated_line else 0, no))
                    break
        if hits:
            break
    if not hits:
        return None
    return min(hits)[2]


def ground(findings: Sequence[Finding], files: Sequence[FileDiff],
           require_evidence: bool = False) -> Tuple[List[Finding], List[Dict[str, object]]]:
    kept: List[Finding] = []
    rejected: List[Dict[str, object]] = []
    for fd in findings:
        f = resolve_file(fd.file, files)
        if f is None:
            rejected.append({"finding": fd.to_dict(), "stage": "grounding", "reason": "file is not part of the diff"})
            continue
        fd.file = f.path
        line = _find_evidence(fd.evidence, f, fd.line)
        visible = f.new_lines()
        if line is not None:
            fd.line, fd.grounding = line, "evidence"
        elif fd.line in visible and not require_evidence:
            fd.grounding = "line"
            fd.evidence = visible[fd.line].strip()
        else:
            rejected.append({"finding": fd.to_dict(), "stage": "grounding",
                             "reason": "quoted evidence and line number are not in the diff"})
            continue
        kept.append(fd)
    return kept, rejected
