"""Deterministic matching of predicted findings against expected findings.

A prediction matches an expected finding when it is

1. in the same file,
2. at the same place: within ``tolerance`` lines of the expected anchor, or
   quoting the anchor text as evidence, and
3. about the same thing: at least one of the expected finding's keyword
   patterns appears in the prediction's text. (An optional LLM judge can rescue
   a prediction that is at the right place but words the defect differently.
   The judge never changes the gold data and every decision it makes is logged.)

Each expected finding can be matched once. A second prediction for the same
defect is a duplicate: it earns nothing and costs nothing. Everything else a
reviewer says is a false positive.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..diff import FileDiff
from ..grounding import resolve_file
from ..schema import SEVERITY_RANK, Finding
from .dataset import Expected, anchor_lines

Judge = Callable[[Expected, Finding], Tuple[bool, str]]
_WS = re.compile(r"\s+")


@dataclass
class CaseScore:
    tp: List[Tuple[int, int]] = field(default_factory=list)       # (expected idx, predicted idx)
    fp: List[int] = field(default_factory=list)                    # predicted idx
    fn: List[int] = field(default_factory=list)                    # expected idx
    duplicates: List[int] = field(default_factory=list)            # predicted idx
    optional_hits: List[int] = field(default_factory=list)         # predicted idx
    near_misses: List[Tuple[int, int]] = field(default_factory=list)  # right place, different claim
    judge_log: List[Dict[str, Any]] = field(default_factory=list)
    severity_exact: int = 0
    severity_within_one: int = 0


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip()


def location_distance(exp: Expected, pred: Finding, files: Sequence[FileDiff], tolerance: int) -> Optional[int]:
    """Line distance if the prediction is at the expected place, else None."""
    ef, pf = resolve_file(exp.file, files), resolve_file(pred.file, files)
    if ef is None or pf is None or ef.path != pf.path:
        return None
    lines = anchor_lines(exp, files)
    best = min([abs(pred.line - l) for l in lines]) if lines else None
    if best is not None and best <= tolerance:
        return best
    evidence = _norm(pred.evidence)
    if any(_norm(a) in evidence for a in exp.anchors):
        return tolerance
    return None


def semantic_match(exp: Expected, pred: Finding) -> bool:
    if not exp.keywords:
        return True
    text = pred.text()
    return any(re.search(k, text, re.I) for k in exp.keywords)


def match_case(expected: Sequence[Expected], predicted: Sequence[Finding], files: Sequence[FileDiff],
               tolerance: int = 3, judge: Optional[Judge] = None) -> CaseScore:
    score = CaseScore()
    # candidate pairs: (distance, expected idx, predicted idx)
    pairs: List[Tuple[int, int, int]] = []
    located: List[Tuple[int, int]] = []
    for ei, exp in enumerate(expected):
        for pi, pred in enumerate(predicted):
            dist = location_distance(exp, pred, files, tolerance)
            if dist is None:
                continue
            located.append((ei, pi))
            ok = semantic_match(exp, pred)
            if not ok and judge is not None:
                ok, reason = judge(exp, pred)
                score.judge_log.append({"expected": exp.note, "predicted": pred.title, "same": ok, "reason": reason})
            if ok:
                pairs.append((dist, ei, pi))
    matched_e: Dict[int, int] = {}
    matched_p: Dict[int, int] = {}
    for dist, ei, pi in sorted(pairs):
        if ei in matched_e or pi in matched_p:
            continue
        matched_e[ei], matched_p[pi] = pi, ei
    for ei, pi in sorted(matched_e.items()):
        exp, pred = expected[ei], predicted[pi]
        if exp.optional:
            score.optional_hits.append(pi)
            continue
        score.tp.append((ei, pi))
        gap = abs(SEVERITY_RANK.get(exp.severity, 2) - SEVERITY_RANK.get(pred.severity, 2))
        score.severity_exact += int(gap == 0)
        score.severity_within_one += int(gap <= 1)
    pair_set = {(ei, pi) for _d, ei, pi in pairs}
    for pi in range(len(predicted)):
        if pi in matched_p:
            continue
        if any((ei, pi) in pair_set for ei in matched_e):
            score.duplicates.append(pi)  # same defect reported twice counts once
        else:
            score.fp.append(pi)
    for ei, exp in enumerate(expected):
        if ei not in matched_e and not exp.optional:
            score.fn.append(ei)
            for (lei, lpi) in located:
                if lei == ei and lpi in score.fp:
                    score.near_misses.append((ei, lpi))
    return score
