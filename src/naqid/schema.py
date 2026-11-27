"""The finding contract shared by the reviewer, the renderers and the evals."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

SEVERITIES = ("high", "medium", "low")
SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}

CATEGORIES = (
    "business_correctness",
    "security",
    "data_integrity",
    "error_handling",
    "concurrency",
    "api_contract",
    "performance",
    "maintainability",
)

_SEVERITY_ALIASES = {
    "critical": "high", "blocker": "high", "major": "high", "error": "high",
    "moderate": "medium", "warning": "medium", "med": "medium",
    "minor": "low", "info": "low", "nit": "low", "trivial": "low", "suggestion": "low",
}


def normalize_severity(value: Any) -> str:
    v = str(value or "").strip().lower()
    if v in SEVERITY_RANK:
        return v
    return _SEVERITY_ALIASES.get(v, "medium")


def normalize_category(value: Any) -> str:
    v = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if v in CATEGORIES:
        return v
    for c in CATEGORIES:
        if v and (v in c or c in v):
            return c
    if "bug" in v or "logic" in v or "correct" in v:
        return "business_correctness"
    return "maintainability" if v in ("style", "readability", "quality") else "business_correctness"


@dataclass
class Finding:
    file: str
    line: int
    severity: str
    category: str
    title: str
    description: str = ""
    impact: str = ""
    evidence: str = ""
    suggestion: str = ""
    grounding: str = ""  # "evidence" | "line" (set by naqid, never by the model)
    verified: Optional[bool] = None
    verify_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def text(self) -> str:
        return " ".join([self.title, self.description, self.impact, self.suggestion])

    @staticmethod
    def from_model(raw: Dict[str, Any]) -> Optional["Finding"]:
        """Build a finding from loosely-shaped model output. Returns None if unusable."""
        if not isinstance(raw, dict):
            return None
        file = str(raw.get("file") or raw.get("path") or raw.get("filename") or "").strip()
        title = str(raw.get("title") or raw.get("note") or raw.get("summary") or "").strip()
        desc = str(raw.get("explanation") or raw.get("description") or raw.get("problem") or "").strip()
        if not file or not (title or desc):
            return None
        line_raw = raw.get("line", raw.get("line_number", raw.get("start_line", 0)))
        try:
            line = int(str(line_raw).split("-")[0].strip() or 0)
        except (TypeError, ValueError):
            line = 0
        return Finding(
            file=file,
            line=line,
            severity=normalize_severity(raw.get("severity")),
            category=normalize_category(raw.get("category")),
            title=title or desc[:80],
            description=desc,
            impact=str(raw.get("impact") or "").strip(),
            evidence=str(raw.get("evidence") or raw.get("code") or raw.get("quote") or "").strip(),
            suggestion=str(raw.get("suggestion") or raw.get("fix") or "").strip(),
        )


FINDINGS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "line": {"type": "integer"},
                    "evidence": {"type": "string"},
                    "title": {"type": "string"},
                    "explanation": {"type": "string"},
                    "impact": {"type": "string"},
                    "severity": {"type": "string", "enum": list(SEVERITIES)},
                    "category": {"type": "string", "enum": list(CATEGORIES)},
                    "suggestion": {"type": "string"},
                },
                "required": ["file", "line", "evidence", "title", "explanation", "impact", "severity", "category"],
            },
        }
    },
    "required": ["findings"],
}

REVIEW_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "findings": FINDINGS_SCHEMA["properties"]["findings"],
    },
    "required": ["summary", "findings"],
}

VERDICT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "verdict": {"type": "string", "enum": ["confirmed", "rejected"]},
    },
    "required": ["reason", "verdict"],
}

JUDGE_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "same_defect": {"type": "boolean"},
    },
    "required": ["reason", "same_defect"],
}


@dataclass
class ReviewStats:
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    parse_failures: int = 0
    chunks: int = 0
    files_reviewed: int = 0
    candidates: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["latency_s"] = round(self.latency_s, 3)
        return d


@dataclass
class ReviewResult:
    findings: List[Finding] = field(default_factory=list)
    rejected: List[Dict[str, Any]] = field(default_factory=list)
    skipped_files: List[Dict[str, str]] = field(default_factory=list)
    stats: ReviewStats = field(default_factory=ReviewStats)
    model: str = ""
    prompt_version: str = ""
    summary: str = ""
    risk: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary,
            "findings": [f.to_dict() for f in self.findings],
            "rejected": self.rejected,
            "skipped_files": self.skipped_files,
            "stats": self.stats.to_dict(),
            "model": self.model,
            "prompt_version": self.prompt_version,
            "risk": self.risk,
        }
