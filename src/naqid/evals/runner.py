"""Run a reviewer over a dataset and score it."""
from __future__ import annotations

import datetime
import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Sequence

from .. import __version__, prompts
from ..jsonx import extract_json
from ..llm.base import ChatClient, PendingLLMRequest
from ..schema import JUDGE_SCHEMA, Finding
from .adapters import ReviewerAdapter
from .dataset import Case, Expected, split_hash
from .matcher import Judge, location_distance, match_case, semantic_match
from .metrics import aggregate, prf


def make_judge(client: ChatClient) -> Judge:
    """An LLM judge for 'same defect, different words'. Use it only after checking
    its decisions against human labels; the report logs every one of them."""
    def judge(exp: Expected, pred: Finding):
        messages = [
            {"role": "system", "content": prompts.JUDGE_SYSTEM},
            {"role": "user", "content": prompts.JUDGE_USER.format(
                note=exp.note, impact=exp.impact or "(not stated)", title=pred.title,
                description=pred.description or "(none)", r_impact=pred.impact or "(none)")},
        ]
        try:
            obj = extract_json(client.chat(messages, JUDGE_SCHEMA).text)
        except ValueError:
            return False, "judge output was not valid JSON"
        return bool(obj.get("same_defect")), str(obj.get("reason", ""))
    return judge


def _as_finding(d: Any) -> Optional[Finding]:
    if not isinstance(d, dict):
        return None
    try:
        return Finding(file=str(d.get("file", "")), line=int(d.get("line") or 0),
                       severity=str(d.get("severity", "medium")), category=str(d.get("category", "")),
                       title=str(d.get("title", "")), description=str(d.get("description", "")),
                       impact=str(d.get("impact", "")), evidence=str(d.get("evidence", "")),
                       suggestion=str(d.get("suggestion", "")))
    except (TypeError, ValueError):
        return None


def score_case(case: Case, output: Dict[str, Any], tolerance: int, judge: Optional[Judge]) -> Dict[str, Any]:
    files = case.files()
    predicted: List[Finding] = list(output.get("findings") or [])
    score = match_case(case.expected, predicted, files, tolerance, judge)
    matched = {ei: pi for ei, pi in score.tp}
    outcome = {pi: "tp" for _ei, pi in score.tp}
    outcome.update({pi: "fp" for pi in score.fp})
    outcome.update({pi: "duplicate" for pi in score.duplicates})
    outcome.update({pi: "optional" for pi in score.optional_hits})

    # Audit the filters: what did grounding and verification throw away, and was it right?
    audit: Dict[str, Dict[str, int]] = {}
    verify_dropped: List[Finding] = []
    for rej in output.get("rejected") or []:
        stage = rej.get("stage")
        if stage not in ("grounding", "verify"):
            continue
        fd = _as_finding(rej.get("finding"))
        a = audit.setdefault(stage, {"dropped": 0, "dropped_true": 0, "dropped_false": 0})
        a["dropped"] += 1
        real = fd is not None and any(
            not e.optional and location_distance(e, fd, files, tolerance) is not None and semantic_match(e, fd)
            for e in case.expected)
        a["dropped_true" if real else "dropped_false"] += 1
        if stage == "verify" and fd is not None:
            verify_dropped.append(fd)
    row: Dict[str, Any] = {
        "tp": len(score.tp), "fp": len(score.fp), "fn": len(score.fn),
        "duplicates": len(score.duplicates),
        "near_misses": [{"expected": case.expected[ei].note, "predicted": predicted[pi].title}
                        for ei, pi in score.near_misses],
        "severity_exact": score.severity_exact, "severity_within_one": score.severity_within_one,
        "severity_n": len(score.tp),
        "expected": [{"file": e.file, "anchor": e.anchor, "note": e.note, "severity": e.severity,
                      "category": e.category, "optional": e.optional, "matched": i in matched}
                     for i, e in enumerate(case.expected)],
        "predicted": [dict(f.to_dict(), outcome=outcome.get(i, "fp")) for i, f in enumerate(predicted)],
        "filter_audit": audit,
        "judge_log": score.judge_log,
    }
    if verify_dropped:
        alt = match_case(case.expected, predicted + verify_dropped, files, tolerance, None)
        row["without_verify"] = {"tp": len(alt.tp), "fp": len(alt.fp), "fn": len(alt.fn)}
    return row


def run_eval(cases: Sequence[Case], adapter: ReviewerAdapter, dataset_root: str = "", label: str = "",
             tolerance: int = 3, judge: Optional[Judge] = None,
             progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    for n, case in enumerate(cases, 1):
        base = {"id": case.id, "split": case.split, "language": case.language, "group": case.group,
                "clean": case.clean, "source": case.metadata.get("source", "")}
        try:
            # Only inputs cross this line. Expected outputs stay with the scorer.
            output = adapter.review(case.requirement, case.diff)
        except PendingLLMRequest:
            rows.append(dict(base, status="pending", tp=0, fp=0, fn=0))
            if progress:
                progress("[%d/%d] %-34s pending (request exported)" % (n, len(cases), case.id))
            continue
        except Exception as e:  # a crash on one case must not hide the other results
            rows.append(dict(base, status="error", error="%s: %s" % (type(e).__name__, e), tp=0, fp=0, fn=0))
            if progress:
                progress("[%d/%d] %-34s ERROR %s" % (n, len(cases), case.id, e))
            continue
        row = dict(base, status="ok")
        row.update(score_case(case, output, tolerance, judge))
        stats = output.get("stats") or {}
        for k in ("latency_s", "prompt_tokens", "completion_tokens", "llm_calls", "parse_failures"):
            row[k] = stats.get(k, 0)
        rows.append(row)
        if progress:
            progress("[%d/%d] %-34s tp=%d fp=%d fn=%d  %.1fs" % (
                n, len(cases), case.id, row["tp"], row["fp"], row["fn"], row.get("latency_s") or 0))
    summary = aggregate(rows)
    scored = [r for r in rows if r["status"] == "ok"]
    if any("without_verify" in r for r in scored):
        nv = [r.get("without_verify") or {"tp": r["tp"], "fp": r["fp"], "fn": r["fn"]} for r in scored]
        summary["without_verify"] = prf(sum(x["tp"] for x in nv), sum(x["fp"] for x in nv), sum(x["fn"] for x in nv))
    splits = sorted({c.split for c in cases})
    meta: Dict[str, Any] = {
        "label": label,
        "created": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "naqid_version": __version__,
        "reviewer": adapter.describe(),
        "splits": splits,
        "tolerance_lines": tolerance,
        "judge": bool(judge),
        "dataset_hash": {s: split_hash(dataset_root, s)[:16] for s in splits} if dataset_root else {},
    }
    return {"meta": meta, "summary": summary, "cases": rows}


def save_report(report: Dict[str, Any], out_dir: str, name: str = "") -> str:
    from .report import to_markdown
    os.makedirs(out_dir, exist_ok=True)
    meta = report["meta"]
    if not name:
        model = str(meta["reviewer"].get("model") or meta["reviewer"].get("reviewer"))
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", "%s-%s-%s" % (meta["created"][:10], meta.get("label") or model,
                                                             "+".join(meta["splits"]))).strip("-")
        name = slug
    base = os.path.join(out_dir, name)
    with open(base + ".json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    with open(base + ".md", "w", encoding="utf-8") as fh:
        fh.write(to_markdown(report))
    return base
