"""Aggregate per-case scores into the numbers a team decides on.

Two rules from the playbook shape this module: an average must not hide a weak
slice (so everything is broken down by severity, language and category), and a
small dataset must not pretend to be precise (so rates carry a 95% interval).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """95% Wilson score interval for a proportion k/n."""
    if n == 0:
        return (0.0, 1.0)
    p = k / float(n)
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * p / 100.0
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (k - lo)


def rate(k: int, n: int) -> Dict[str, Any]:
    lo, hi = wilson(k, n)
    return {"value": round(k / float(n), 4) if n else None, "k": k, "n": n,
            "ci95": [round(lo, 4), round(hi, 4)] if n else None}


def prf(tp: int, fp: int, fn: int) -> Dict[str, Any]:
    p = tp / float(tp + fp) if tp + fp else None
    r = tp / float(tp + fn) if tp + fn else None
    f1 = (2 * p * r / (p + r)) if p and r else (0.0 if (p is not None and r is not None) else None)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": rate(tp, tp + fp), "recall": rate(tp, tp + fn),
            "f1": round(f1, 4) if f1 is not None else None}


def _slice(cases: Sequence[Dict[str, Any]], key: str) -> Dict[str, Dict[str, Any]]:
    buckets: Dict[str, List[int]] = {}
    for c in cases:
        b = buckets.setdefault(str(c.get(key, "other")), [0, 0, 0, 0])
        b[0] += c["tp"]
        b[1] += c["fp"]
        b[2] += c["fn"]
        b[3] += 1
    out = {}
    for name, (tp, fp, fn, n) in sorted(buckets.items()):
        d = prf(tp, fp, fn)
        d["cases"] = n
        out[name] = d
    return out


def aggregate(cases: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """``cases`` are the per-case result dicts produced by the runner."""
    scored = [c for c in cases if c["status"] == "ok"]
    tp = sum(c["tp"] for c in scored)
    fp = sum(c["fp"] for c in scored)
    fn = sum(c["fn"] for c in scored)
    overall = prf(tp, fp, fn)
    clean = [c for c in scored if c["clean"]]
    clean_alarm = sum(1 for c in clean if c["fp"] > 0)

    by_sev: Dict[str, List[int]] = {}
    by_cat: Dict[str, List[int]] = {}
    for c in scored:
        for e in c["expected"]:
            if e.get("optional"):
                continue
            for table, key in ((by_sev, e["severity"]), (by_cat, e["category"])):
                b = table.setdefault(key, [0, 0])
                b[1] += 1
                b[0] += int(e["matched"])
    lat = [c["latency_s"] for c in scored if c.get("latency_s")]
    audit: Dict[str, Dict[str, int]] = {}
    for c in scored:
        for stage, a in (c.get("filter_audit") or {}).items():
            t = audit.setdefault(stage, {"dropped": 0, "dropped_true": 0, "dropped_false": 0})
            for k in t:
                t[k] += a.get(k, 0)
    sev_n = sum(c.get("severity_n", 0) for c in scored)
    return {
        "cases": len(cases),
        "scored": len(scored),
        "errors": sum(1 for c in cases if c["status"] == "error"),
        "pending": sum(1 for c in cases if c["status"] == "pending"),
        "overall": overall,
        "false_positives_per_case": round(fp / float(len(scored)), 3) if scored else None,
        "clean_cases": {"n": len(clean), "with_false_alarm": clean_alarm,
                        "false_alarm_rate": rate(clean_alarm, len(clean))},
        "recall_by_severity": {k: rate(v[0], v[1]) for k, v in sorted(by_sev.items())},
        "recall_by_category": {k: rate(v[0], v[1]) for k, v in sorted(by_cat.items())},
        "by_language": _slice(scored, "language"),
        "severity_agreement": {"exact": rate(sum(c.get("severity_exact", 0) for c in scored), sev_n),
                               "within_one": rate(sum(c.get("severity_within_one", 0) for c in scored), sev_n)},
        "duplicates": sum(c.get("duplicates", 0) for c in scored),
        "near_misses": sum(len(c.get("near_misses") or []) for c in scored),
        "latency_s": {"p50": round(percentile(lat, 50), 2), "p90": round(percentile(lat, 90), 2),
                      "total": round(sum(lat), 1)},
        "tokens": {"prompt": sum(c.get("prompt_tokens", 0) for c in scored),
                   "completion": sum(c.get("completion_tokens", 0) for c in scored)},
        "llm_calls": sum(c.get("llm_calls", 0) for c in scored),
        "parse_failures": sum(c.get("parse_failures", 0) for c in scored),
        "filter_audit": audit,
    }
