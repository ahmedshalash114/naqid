"""Output formats: terminal text, Markdown, JSON, SARIF and GitHub annotations."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from . import __version__
from .schema import CATEGORIES, Finding, ReviewResult

ADVISORY = "naqid is advisory. A human reviewer owns the merge decision."
_ICON = {"high": "🔴", "medium": "🟠", "low": "🟡"}
_ANSI = {"high": "\033[31m", "medium": "\033[33m", "low": "\033[36m", "dim": "\033[2m", "bold": "\033[1m", "off": "\033[0m"}
_SARIF_LEVEL = {"high": "error", "medium": "warning", "low": "note"}


def _stats_line(result: ReviewResult) -> str:
    s = result.stats
    return "%s · %d file(s) · %d model call(s) · %.1fs · %d+%d tokens" % (
        result.model, s.files_reviewed, s.llm_calls, s.latency_s, s.prompt_tokens, s.completion_tokens)


def render_text(result: ReviewResult, color: bool = False) -> str:
    c = _ANSI if color else {k: "" for k in _ANSI}
    out: List[str] = []
    if not result.findings:
        out.append("%sNo findings.%s The change gave naqid nothing that meets the bar for a defect." % (c["bold"], c["off"]))
    for i, f in enumerate(result.findings, 1):
        out.append("%s%d. [%s] %s%s" % (c[f.severity], i, f.severity.upper(), f.title, c["off"]))
        out.append("   %s:%d  (%s)" % (f.file, f.line, f.category))
        if f.evidence:
            out.append("   %s> %s%s" % (c["dim"], f.evidence.splitlines()[0][:160], c["off"]))
        if f.description:
            out.append("   Why:    " + f.description)
        if f.impact:
            out.append("   Impact: " + f.impact)
        if f.suggestion:
            out.append("   Fix:    " + f.suggestion)
        out.append("")
    risk = result.risk or {}
    if risk:
        why = ("  (" + "; ".join(risk.get("reasons") or []) + ")") if risk.get("reasons") else ""
        out.append("Attention level for the human reviewer: %s%s" % (str(risk.get("level", "low")).upper(), why))
    hidden = [r for r in result.rejected if r.get("stage") in ("grounding", "verify")]
    if hidden:
        out.append("%s%d candidate finding(s) dropped by grounding/verification (see --format json).%s"
                   % (c["dim"], len(hidden), c["off"]))
    if result.skipped_files:
        out.append("%sSkipped %d file(s): %s%s" % (c["dim"], len(result.skipped_files),
                                                   ", ".join(s["file"] for s in result.skipped_files[:6]), c["off"]))
    out.append("%s%s%s" % (c["dim"], _stats_line(result), c["off"]))
    out.append("%s%s%s" % (c["dim"], ADVISORY, c["off"]))
    return "\n".join(out)


def finding_markdown(f: Finding) -> str:
    parts = ["%s **%s** · `%s` · %s" % (_ICON[f.severity], f.title, f.category, f.severity)]
    if f.description:
        parts.append(f.description)
    if f.impact:
        parts.append("**Impact:** " + f.impact)
    if f.suggestion:
        parts.append("**Suggested fix:** " + f.suggestion)
    return "\n\n".join(parts)


def render_markdown(result: ReviewResult) -> str:
    out = ["## naqid review", ""]
    if result.summary:
        out += [result.summary, ""]
    if not result.findings:
        out += ["No findings. Nothing in this change met the bar for a defect.", ""]
    else:
        out += ["| # | Severity | Location | Finding |", "|---|---|---|---|"]
        for i, f in enumerate(result.findings, 1):
            out.append("| %d | %s %s | `%s:%d` | %s |" % (i, _ICON[f.severity], f.severity, f.file, f.line,
                                                         f.title.replace("|", "\\|")))
        out.append("")
        for i, f in enumerate(result.findings, 1):
            out += ["### %d. %s" % (i, f.title), "", "`%s:%d` · %s · %s" % (f.file, f.line, f.category, f.severity), ""]
            if f.evidence:
                out += ["```", f.evidence, "```", ""]
            for label, value in (("Why", f.description), ("Impact", f.impact), ("Suggested fix", f.suggestion)):
                if value:
                    out += ["**%s:** %s" % (label, value), ""]
    risk = result.risk or {}
    if risk:
        reasons = "; ".join(risk.get("reasons") or []) or "no risk signals"
        out += ["**Attention level for the human reviewer:** %s (%s)" % (risk.get("level", "low"), reasons), ""]
    out += ["<sub>%s · prompt %s · %s</sub>" % (_stats_line(result), result.prompt_version, ADVISORY)]
    return "\n".join(out)


def render_json(result: ReviewResult) -> str:
    return json.dumps(result.to_dict(), indent=2, ensure_ascii=False)


def render_sarif(result: ReviewResult) -> str:
    rules = [{"id": c, "name": c, "shortDescription": {"text": c.replace("_", " ")}} for c in CATEGORIES]
    results: List[Dict[str, Any]] = []
    for f in result.findings:
        text = f.title
        for extra in (f.description, ("Impact: " + f.impact) if f.impact else "",
                      ("Fix: " + f.suggestion) if f.suggestion else ""):
            if extra:
                text += "\n\n" + extra
        results.append({
            "ruleId": f.category,
            "level": _SARIF_LEVEL[f.severity],
            "message": {"text": text},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": f.file},
                                                "region": {"startLine": max(1, f.line)}}}],
        })
    doc = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": "naqid", "version": __version__,
                                      "informationUri": "https://github.com/ahmedshalash114/naqid", "rules": rules}},
                  "results": results}],
    }
    return json.dumps(doc, indent=2)


def render_github_annotations(result: ReviewResult) -> str:
    """Workflow commands: findings show up inline in the Actions run and PR diff."""
    level = {"high": "error", "medium": "warning", "low": "notice"}
    lines = []
    for f in result.findings:
        msg = (f.title + ". " + f.impact).replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        lines.append("::%s file=%s,line=%d,title=naqid %s::%s" % (level[f.severity], f.file, max(1, f.line), f.category, msg))
    return "\n".join(lines)


RENDERERS = {
    "text": render_text,
    "md": render_markdown,
    "json": render_json,
    "sarif": render_sarif,
    "github": render_github_annotations,
}
