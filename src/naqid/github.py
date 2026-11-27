"""Minimal GitHub integration: read a pull request, post a review.

naqid only ever posts a COMMENT review. It never approves, never requests
changes and never merges: the merge decision stays with a human.
"""
from __future__ import annotations

import os
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from .llm.base import LLMError, http_json
from .render import finding_markdown, render_markdown
from .schema import ReviewResult

PR_URL_RE = re.compile(r"github\.com/([^/\s]+)/([^/\s]+)/pull/(\d+)")


def api_base() -> str:
    return os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")


def parse_pr(ref: str) -> Tuple[str, str, int]:
    m = PR_URL_RE.search(ref)
    if m:
        return m.group(1), m.group(2), int(m.group(3))
    m = re.match(r"^([^/\s]+)/([^/#\s]+)#(\d+)$", ref.strip())
    if m:
        return m.group(1), m.group(2), int(m.group(3))
    raise ValueError("expected a pull request URL or owner/repo#number, got %r" % ref)


def _headers(token: str, accept: str = "application/vnd.github+json") -> Dict[str, str]:
    h = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "naqid"}
    if token:
        h["Authorization"] = "Bearer " + token
    return h


def fetch_pr(owner: str, repo: str, number: int, token: str = "") -> Dict[str, Any]:
    """Return the PR's diff, title, body and head commit."""
    url = "%s/repos/%s/%s/pulls/%d" % (api_base(), owner, repo, number)
    meta = http_json(url, None, _headers(token), timeout=60)
    req = urllib.request.Request(url, headers=_headers(token, "application/vnd.github.v3.diff"))
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            diff = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise LLMError("GitHub returned HTTP %d for the diff of %s/%s#%d" % (e.code, owner, repo, number), e.code)
    return {"diff": diff, "title": meta.get("title") or "", "body": meta.get("body") or "",
            "head_sha": (meta.get("head") or {}).get("sha", "")}


def post_review(owner: str, repo: str, number: int, token: str, result: ReviewResult,
                head_sha: str = "") -> Dict[str, Any]:
    """Post one COMMENT review with inline comments; fall back to a single body."""
    url = "%s/repos/%s/%s/pulls/%d/reviews" % (api_base(), owner, repo, number)
    comments: List[Dict[str, Any]] = [
        {"path": f.file, "line": max(1, f.line), "side": "RIGHT", "body": finding_markdown(f)}
        for f in result.findings
    ]
    body: Dict[str, Any] = {"event": "COMMENT", "body": render_markdown(result), "comments": comments}
    if head_sha:
        body["commit_id"] = head_sha
    try:
        return http_json(url, body, _headers(token), timeout=60, retries=1)
    except LLMError as e:
        if e.status != 422 or not comments:
            raise
        # A line outside the PR's diff makes GitHub reject the whole review:
        # keep the review, drop the inline anchors.
        body.pop("comments")
        return http_json(url, body, _headers(token), timeout=60, retries=1)
