"""Human-readable eval reports, run comparison and quality gates."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple


def pct(r: Optional[Dict[str, Any]]) -> str:
    if not r or r.get("value") is None:
        return "n/a"
    return "%.0f%%" % (100 * r["value"])


def pct_ci(r: Optional[Dict[str, Any]]) -> str:
    if not r or r.get("value") is None:
        return "n/a"
    lo, hi = r["ci95"]
    return "%.0f%% (%d/%d, 95%% CI %.0f–%.0f%%)" % (100 * r["value"], r["k"], r["n"], 100 * lo, 100 * hi)


def headline(summary: Dict[str, Any]) -> List[Tuple[str, str]]:
    o = summary["overall"]
    rows = [
        ("Precision", pct_ci(o["precision"])),
        ("Recall", pct_ci(o["recall"])),
        ("F1", "n/a" if o["f1"] is None else "%.2f" % o["f1"]),
        ("High-severity recall", pct_ci(summary["recall_by_severity"].get("high"))),
        ("False positives per case", str(summary["false_positives_per_case"])),
        ("Clean changes with a false alarm", pct_ci(summary["clean_cases"]["false_alarm_rate"])),
        ("Severity agreement (exact)", pct(summary["severity_agreement"]["exact"])),
        ("Latency per case", "p50 %.1fs · p90 %.1fs" % (summary["latency_s"]["p50"], summary["latency_s"]["p90"])),
        ("Tokens (prompt + completion)", "%d + %d" % (summary["tokens"]["prompt"], summary["tokens"]["completion"])),
        ("Unparseable model replies", str(summary["parse_failures"])),
    ]
    return rows


def to_markdown(report: Dict[str, Any]) -> str:
    meta, s = report["meta"], report["summary"]
    rev = meta["reviewer"]
    out = ["# Eval report: %s" % (meta.get("label") or rev.get("model") or rev.get("reviewer")), ""]
    out += ["| | |", "|---|---|"]
    info = [("Reviewer", str(rev.get("model") or rev.get("command") or rev.get("reviewer"))),
            ("Splits", ", ".join(meta["splits"])),
            ("Cases", "%d scored, %d error, %d pending" % (s["scored"], s["errors"], s["pending"])),
            ("Created (UTC)", meta["created"]),
            ("naqid", "%s · prompt %s" % (meta["naqid_version"], rev.get("prompt_version", "n/a"))),
            ("Settings", ", ".join("%s=%s" % (k, rev[k]) for k in ("verify", "require_evidence", "reasoning",
                                                                  "temperature", "context_tokens") if k in rev)),
            ("Dataset hash", ", ".join("%s:%s" % kv for kv in sorted(meta.get("dataset_hash", {}).items()))),
            ("Matching", "±%d lines%s" % (meta["tolerance_lines"], " + LLM judge" if meta.get("judge") else ""))]
    out += ["| %s | %s |" % kv for kv in info] + [""]
    out += ["## Headline", "", "| Metric | Value |", "|---|---|"]
    out += ["| %s | %s |" % kv for kv in headline(s)] + [""]
    if s["scored"] < 100:
        out += ["> %d cases is a small sample. Read the intervals, not just the point values, and do not "
                "call one run better than another when their intervals overlap." % s["scored"], ""]

    if s.get("without_verify"):
        nv = s["without_verify"]
        out += ["## Did the verification pass earn its cost?", "",
                "| | Precision | Recall | FP |", "|---|---|---|---|",
                "| With verification (this run) | %s | %s | %d |" % (pct(s["overall"]["precision"]),
                                                                   pct(s["overall"]["recall"]), s["overall"]["fp"]),
                "| Same run, verification ignored | %s | %s | %d |" % (pct(nv["precision"]), pct(nv["recall"]), nv["fp"]), ""]
    if s.get("filter_audit"):
        out += ["## What the filters dropped", "", "| Filter | Dropped | Were real defects | Were false alarms |",
                "|---|---|---|---|"]
        for stage, a in sorted(s["filter_audit"].items()):
            out.append("| %s | %d | %d | %d |" % (stage, a["dropped"], a["dropped_true"], a["dropped_false"]))
        out.append("")

    out += ["## Recall by severity", "", "| Severity | Recall |", "|---|---|"]
    for sev in ("high", "medium", "low"):
        if sev in s["recall_by_severity"]:
            out.append("| %s | %s |" % (sev, pct_ci(s["recall_by_severity"][sev])))
    out += ["", "## By language", "", "| Language | Cases | TP | FP | FN | Precision | Recall |", "|---|---|---|---|---|---|---|"]
    for lang, d in s["by_language"].items():
        out.append("| %s | %d | %d | %d | %d | %s | %s |" % (lang, d["cases"], d["tp"], d["fp"], d["fn"],
                                                            pct(d["precision"]), pct(d["recall"])))
    out += ["", "## Recall by category", "", "| Category | Recall |", "|---|---|"]
    for cat, r in s["recall_by_category"].items():
        out.append("| %s | %s |" % (cat, pct_ci(r)))

    out += ["", "## Cases", "", "| Case | Lang | Expected | TP | FP | FN | Status |", "|---|---|---|---|---|---|---|"]
    for c in report["cases"]:
        exp = sum(1 for e in c.get("expected", []) if not e.get("optional"))
        out.append("| %s | %s | %s | %d | %d | %d | %s |" % (
            c["id"], c["language"], "clean" if c.get("clean") else exp, c["tp"], c["fp"], c["fn"], c["status"]))

    misses = [(c["id"], e) for c in report["cases"] for e in c.get("expected", [])
              if not e["matched"] and not e.get("optional")]
    if misses:
        out += ["", "## Missed defects", ""]
        out += ["- `%s` · %s · %s" % (cid, e["severity"], e["note"]) for cid, e in misses]
    fps = [(c["id"], p) for c in report["cases"] for p in c.get("predicted", []) if p["outcome"] == "fp"]
    if fps:
        out += ["", "## False positives", ""]
        out += ["- `%s` · `%s:%s` · %s" % (cid, p["file"], p["line"], p["title"]) for cid, p in fps]
    nm = [(c["id"], m) for c in report["cases"] for m in c.get("near_misses", [])]
    if nm:
        out += ["", "## Near misses (right place, different claim): review these by hand", ""]
        out += ["- `%s` · expected: %s · got: %s" % (cid, m["expected"], m["predicted"]) for cid, m in nm]
    return "\n".join(out) + "\n"


def compare(a: Dict[str, Any], b: Dict[str, Any]) -> str:
    """Side-by-side of two reports plus a per-case win/loss count."""
    sa, sb = a["summary"], b["summary"]
    name_a = a["meta"].get("label") or a["meta"]["reviewer"].get("model") or "A"
    name_b = b["meta"].get("label") or b["meta"]["reviewer"].get("model") or "B"
    out = ["# %s vs %s" % (name_a, name_b), ""]
    if a["meta"].get("dataset_hash") != b["meta"].get("dataset_hash"):
        out += ["> WARNING: the two runs used different dataset contents. The comparison is not like-for-like.", ""]
    out += ["| Metric | %s | %s |" % (name_a, name_b), "|---|---|---|"]
    ha, hb = dict(headline(sa)), dict(headline(sb))
    for key in ha:
        out.append("| %s | %s | %s |" % (key, ha[key], hb.get(key, "n/a")))
    ca = {c["id"]: c for c in a["cases"] if c["status"] == "ok"}
    cb = {c["id"]: c for c in b["cases"] if c["status"] == "ok"}
    shared = sorted(set(ca) & set(cb))
    def quality(c: Dict[str, Any]) -> int:
        return c["tp"] - c["fp"] - c["fn"]
    better = [i for i in shared if quality(cb[i]) > quality(ca[i])]
    worse = [i for i in shared if quality(cb[i]) < quality(ca[i])]
    out += ["", "Across %d shared cases, **%s** did better on %d, worse on %d, the same on %d." % (
        len(shared), name_b, len(better), len(worse), len(shared) - len(better) - len(worse)), ""]
    if better:
        out.append("Better on: " + ", ".join("`%s`" % i for i in better))
    if worse:
        out.append("Worse on: " + ", ".join("`%s`" % i for i in worse))
    pa, pb = sa["overall"]["precision"], sb["overall"]["precision"]
    ra, rb = sa["overall"]["recall"], sb["overall"]["recall"]
    def overlap(x: Dict[str, Any], y: Dict[str, Any]) -> bool:
        if not x.get("ci95") or not y.get("ci95"):
            return True
        return x["ci95"][0] <= y["ci95"][1] and y["ci95"][0] <= x["ci95"][1]
    if overlap(pa, pb) and overlap(ra, rb):
        out += ["", "The 95% intervals overlap on both precision and recall: this dataset cannot yet tell "
                    "these two apart. Add cases before declaring a winner."]
    return "\n".join(out) + "\n"


def check_gates(summary: Dict[str, Any], min_precision: Optional[float] = None, min_recall: Optional[float] = None,
                max_false_alarm: Optional[float] = None) -> List[str]:
    """Return the list of failed gates (empty = pass)."""
    failed: List[str] = []
    p = summary["overall"]["precision"]["value"]
    r = summary["overall"]["recall"]["value"]
    fa = summary["clean_cases"]["false_alarm_rate"]["value"]
    if min_precision is not None and (p is None or p < min_precision):
        failed.append("precision %s is below the gate %.2f" % (p, min_precision))
    if min_recall is not None and (r is None or r < min_recall):
        failed.append("recall %s is below the gate %.2f" % (r, min_recall))
    if max_false_alarm is not None and fa is not None and fa > max_false_alarm:
        failed.append("clean-change false alarm rate %s is above the gate %.2f" % (fa, max_false_alarm))
    if summary["errors"] or summary["pending"]:
        failed.append("%d case(s) errored and %d are pending" % (summary["errors"], summary["pending"]))
    return failed
