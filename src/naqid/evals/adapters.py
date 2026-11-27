"""Reviewer adapters: the only door between the eval harness and a reviewer.

The harness hands an adapter the case *inputs* (requirement and diff) and gets
findings back. It never passes expected outputs. Any reviewer that can be
wrapped in this interface can be benchmarked, not only naqid.
"""
from __future__ import annotations

import json
import shlex
import subprocess
import time
from typing import Any, Dict, List, Optional

from ..config import Config
from ..llm.base import ChatClient
from ..reviewer import Reviewer
from ..schema import Finding


class ReviewerAdapter:
    name = "reviewer"

    def review(self, requirement: str, diff: str) -> Dict[str, Any]:
        """Return {"findings": [Finding], "rejected": [...], "stats": {...}}."""
        raise NotImplementedError

    def describe(self) -> Dict[str, Any]:
        return {"reviewer": self.name}


class NaqidAdapter(ReviewerAdapter):
    def __init__(self, client: ChatClient, cfg: Config, rules: str = ""):
        self.reviewer = Reviewer(client, cfg)
        self.cfg = cfg
        self.rules = rules
        self.name = client.name

    def review(self, requirement: str, diff: str) -> Dict[str, Any]:
        result = self.reviewer.review(diff, requirement=requirement, rules=self.rules)
        return {"findings": result.findings, "rejected": result.rejected, "stats": result.stats.to_dict()}

    def describe(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"reviewer": "naqid", "prompt_version": self.reviewer_prompt_version()}
        d.update(self.cfg.to_public_dict())
        d["model"] = self.name
        return d

    @staticmethod
    def reviewer_prompt_version() -> str:
        from ..prompts import PROMPT_VERSION
        return PROMPT_VERSION


class CommandAdapter(ReviewerAdapter):
    """Benchmark any external reviewer.

    The command receives ``{"requirement": ..., "diff": ...}`` as JSON on stdin
    and must print ``{"findings": [{"file", "line", "title", ...}]}`` on stdout.
    """

    def __init__(self, command: str, timeout: int = 900):
        self.command = command
        self.timeout = timeout
        self.name = "cmd:" + command

    def review(self, requirement: str, diff: str) -> Dict[str, Any]:
        started = time.time()
        proc = subprocess.run(shlex.split(self.command), input=json.dumps({"requirement": requirement, "diff": diff}).encode("utf-8"),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=self.timeout)
        if proc.returncode != 0:
            raise RuntimeError("reviewer command failed (%d): %s" % (proc.returncode, proc.stderr.decode("utf-8", "replace")[:300]))
        data = json.loads(proc.stdout.decode("utf-8"))
        raw = data.get("findings", []) if isinstance(data, dict) else data
        findings = [f for f in (Finding.from_model(r) for r in raw) if f is not None]
        return {"findings": findings, "rejected": [], "stats": {"latency_s": round(time.time() - started, 3), "llm_calls": 0}}

    def describe(self) -> Dict[str, Any]:
        return {"reviewer": "external", "command": self.command}
