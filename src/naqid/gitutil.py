"""Small git helpers for reviewing local work."""
from __future__ import annotations

import subprocess
from typing import List, Optional


class GitError(Exception):
    pass


def _git(args: List[str], cwd: Optional[str] = None) -> str:
    try:
        proc = subprocess.run(["git"] + args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise GitError("git is not installed")
    if proc.returncode != 0:
        raise GitError(proc.stderr.decode("utf-8", "replace").strip() or "git %s failed" % " ".join(args))
    return proc.stdout.decode("utf-8", "replace")


def default_base(cwd: Optional[str] = None) -> str:
    """The branch a pull request would most likely target."""
    for ref in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        try:
            _git(["rev-parse", "--verify", "--quiet", ref], cwd)
            return ref
        except GitError:
            continue
    raise GitError("could not find a base branch; pass --base")


def diff_range(base: Optional[str] = None, head: str = "HEAD", cwd: Optional[str] = None) -> str:
    base = base or default_base(cwd)
    return _git(["diff", "--no-color", "--unified=3", "%s...%s" % (base, head)], cwd)


def diff_staged(cwd: Optional[str] = None) -> str:
    return _git(["diff", "--no-color", "--unified=3", "--staged"], cwd)


def diff_worktree(cwd: Optional[str] = None) -> str:
    return _git(["diff", "--no-color", "--unified=3", "HEAD"], cwd)


def last_commit_message(cwd: Optional[str] = None) -> str:
    try:
        return _git(["log", "-1", "--pretty=%B"], cwd).strip()
    except GitError:
        return ""
