"""The review pipeline.

    diff -> filter -> chunk -> review -> ground -> (verify) -> dedup -> rank

Only two of those steps call a model. Everything else is deterministic, which
is what makes the pipeline testable and the evals meaningful.
"""
from __future__ import annotations

import fnmatch
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import prompts
from .config import Config
from .diff import FileDiff, annotate_file, annotate_hunk, chunk_files, parse_diff, reviewable
from .grounding import ground
from .jsonx import extract_json
from .llm.base import ChatClient, LLMResponse, PendingLLMRequest
from .schema import (REVIEW_SCHEMA, SEVERITY_RANK, VERDICT_SCHEMA, Finding, ReviewResult,
                     ReviewStats, normalize_severity)

CHARS_PER_TOKEN = 3  # conservative for code
_WORD_RE = re.compile(r"[a-z0-9_]+")


def _tokens(text: str) -> set:
    return set(_WORD_RE.findall(text.lower()))


def _similar(a: Finding, b: Finding) -> bool:
    if a.file != b.file or abs(a.line - b.line) > 2:
        return False
    if a.category == b.category:
        return True
    ta, tb = _tokens(a.title), _tokens(b.title)
    return bool(ta and tb) and len(ta & tb) / float(len(ta | tb)) >= 0.4


def assess_risk(files: Sequence[FileDiff], findings: Sequence[Finding], cfg: Config) -> Dict[str, Any]:
    """Tell the human reviewer where to spend attention. Never a merge decision."""
    reasons: List[str] = []
    sensitive = sorted({f.path for f in files
                        if any(fnmatch.fnmatch(f.path.lower(), p.lower())
                               or fnmatch.fnmatch(f.path.rsplit("/", 1)[-1].lower(), p.lower())
                               for p in cfg.sensitive_paths)})
    changed = sum(f.changed_line_count() for f in files)
    level = "low"
    if any(f.severity == "medium" for f in findings):
        level = "medium"
        reasons.append("medium-severity finding")
    if changed > cfg.large_change_lines:
        level = "medium"
        reasons.append("large change (%d changed lines)" % changed)
    if sensitive:
        level = "high"
        reasons.append("touches sensitive paths: " + ", ".join(sensitive[:5]))
    if any(f.severity == "high" for f in findings):
        level = "high"
        reasons.append("high-severity finding")
    return {"level": level, "reasons": reasons, "changed_lines": changed}


class Reviewer:
    def __init__(self, client: ChatClient, cfg: Optional[Config] = None):
        self.client = client
        self.cfg = cfg or Config()

    # -- model calls -------------------------------------------------------------

    def _call(self, messages: List[Dict[str, str]], schema: Dict[str, Any], stats: ReviewStats) -> Any:
        """Call the model and parse JSON. One repair turn on unparseable output."""
        resp = self.client.chat(messages, schema)
        self._account(resp, stats)
        try:
            return extract_json(resp.text)
        except ValueError:
            repair = messages + [
                {"role": "assistant", "content": resp.text[:4000]},
                {"role": "user", "content": "That was not valid JSON. Reply again with only the JSON object."},
            ]
            resp = self.client.chat(repair, schema)
            self._account(resp, stats)
            try:
                return extract_json(resp.text)
            except ValueError:
                stats.parse_failures += 1
                return None

    @staticmethod
    def _account(resp: LLMResponse, stats: ReviewStats) -> None:
        stats.llm_calls += 1
        stats.prompt_tokens += resp.prompt_tokens
        stats.completion_tokens += resp.completion_tokens
        stats.latency_s += resp.latency_s

    def _budget_chars(self, requirement: str, rules: str, context: str) -> int:
        overhead = len(prompts.REVIEW_SYSTEM) + len(prompts.REVIEW_USER) + len(requirement) + len(rules) + len(context)
        tokens = self.cfg.context_tokens - self.cfg.max_output_tokens - overhead // CHARS_PER_TOKEN - 200
        return max(2000, tokens * CHARS_PER_TOKEN)

    def _review_messages(self, chunk: Sequence[FileDiff], requirement: str, rules: str, context: str
                         ) -> List[Dict[str, str]]:
        rules_block = "\nProject review rules (follow them; they override general taste):\n%s\n" % rules if rules else ""
        context_block = "\nAdditional context:\n%s\n" % context if context else ""
        user = prompts.REVIEW_USER.format(
            requirement=requirement.strip() or "(none given; judge the change on its own correctness)",
            rules_block=rules_block, context_block=context_block,
            diff="\n\n".join(annotate_file(f) for f in chunk))
        return [{"role": "system", "content": prompts.REVIEW_SYSTEM}, {"role": "user", "content": user}]

    def _verify_messages(self, fd: Finding, f: FileDiff, requirement: str) -> List[Dict[str, str]]:
        text = annotate_file(f)
        if len(text) > 6000:  # keep only the hunk the finding points at
            hunks = [h for h in f.hunks if any(l.new_no == fd.line for l in h.lines)] or f.hunks[:1]
            text = "### File: %s (%s)\n%s" % (f.path, f.status, "\n".join(annotate_hunk(h) for h in hunks))
        user = prompts.VERIFY_USER.format(
            requirement=requirement.strip() or "(none given)", diff=text, file=fd.file, line=fd.line,
            evidence=fd.evidence or "(not quoted)", title=fd.title,
            description=fd.description or "(none)", impact=fd.impact or "(none)")
        return [{"role": "system", "content": prompts.VERIFY_SYSTEM}, {"role": "user", "content": user}]

    # -- pipeline ----------------------------------------------------------------

    def review(self, diff_text: str, requirement: str = "", rules: str = "", context: str = "") -> ReviewResult:
        cfg = self.cfg
        result = ReviewResult(model=self.client.name, prompt_version=prompts.PROMPT_VERSION)
        stats = result.stats
        files, skipped = reviewable(parse_diff(diff_text), cfg.ignore)
        result.skipped_files = [{"file": p, "reason": r} for p, r in skipped]
        stats.files_reviewed = len(files)
        if not files:
            result.risk = assess_risk(files, [], cfg)
            return result

        chunks = chunk_files(files, self._budget_chars(requirement, rules, context))
        stats.chunks = len(chunks)
        candidates: List[Finding] = []
        summaries: List[str] = []
        pending = False
        for chunk in chunks:
            try:
                obj = self._call(self._review_messages(chunk, requirement, rules, context), REVIEW_SCHEMA, stats)
            except PendingLLMRequest:
                pending = True
                continue
            raw_list: Any = []
            if isinstance(obj, dict):
                raw_list = obj.get("findings") or []
                if obj.get("summary"):
                    summaries.append(str(obj["summary"]).strip())
            elif isinstance(obj, list):
                raw_list = obj
            for raw in raw_list if isinstance(raw_list, list) else []:
                fd = Finding.from_model(raw)
                if fd is not None:
                    candidates.append(fd)
                else:
                    result.rejected.append({"finding": raw, "stage": "parse", "reason": "missing file or description"})
        if pending:
            raise PendingLLMRequest("review requests exported")
        stats.candidates = len(candidates)
        result.summary = " ".join(summaries)

        kept, rejected = ground(candidates, files, cfg.require_evidence)
        result.rejected.extend(rejected)

        if cfg.verify and kept:
            kept = self._verify(kept, files, requirement, result)

        kept.sort(key=lambda f: (-SEVERITY_RANK[f.severity], f.file, f.line))
        unique: List[Finding] = []
        for fd in kept:
            if any(_similar(fd, u) for u in unique):
                result.rejected.append({"finding": fd.to_dict(), "stage": "dedup", "reason": "duplicate of a kept finding"})
            else:
                unique.append(fd)

        floor = SEVERITY_RANK[normalize_severity(cfg.min_severity)]
        final = [f for f in unique if SEVERITY_RANK[f.severity] >= floor]
        for fd in final[cfg.max_findings:]:
            result.rejected.append({"finding": fd.to_dict(), "stage": "cap", "reason": "over max_findings"})
        result.findings = final[:cfg.max_findings]
        result.risk = assess_risk(files, result.findings, cfg)
        return result

    def _verify(self, findings: List[Finding], files: Sequence[FileDiff], requirement: str,
                result: ReviewResult) -> List[Finding]:
        by_path = {f.path: f for f in files}
        merged: Dict[str, FileDiff] = {}
        for f in files:  # a file split across chunks is verified as a whole
            if f.path in merged:
                merged[f.path].hunks.extend(f.hunks)
            else:
                merged[f.path] = FileDiff(f.old_path, f.new_path, list(f.hunks), f.binary, f.status)
        kept: List[Finding] = []
        pending = False
        for fd in findings:
            f = merged.get(fd.file) or by_path[fd.file]
            try:
                obj = self._call(self._verify_messages(fd, f, requirement), VERDICT_SCHEMA, result.stats)
            except PendingLLMRequest:
                pending = True
                continue
            verdict = str(obj.get("verdict", "")).lower() if isinstance(obj, dict) else ""
            fd.verify_reason = str(obj.get("reason", "")) if isinstance(obj, dict) else ""
            if verdict == "rejected":
                fd.verified = False
                result.rejected.append({"finding": fd.to_dict(), "stage": "verify", "reason": fd.verify_reason})
            else:  # confirmed, or unreadable verdict: fail open, never hide a finding on a parse error
                fd.verified = True if verdict == "confirmed" else None
                kept.append(fd)
        if pending:
            raise PendingLLMRequest("verify requests exported")
        return kept
