"""Dataset loading and validation.

One case per JSONL line, in the Dokimos shape:

    {"inputs": {...}, "expectedOutputs": {...}, "metadata": {...}}

``inputs`` is everything the reviewer may see. ``expectedOutputs`` is for the
scorer only and never reaches a prompt.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from ..diff import FileDiff, parse_diff
from ..grounding import resolve_file
from ..schema import CATEGORIES, SEVERITIES

SPLITS = ("dev", "test")
LOCK_NAME = "test.lock"


@dataclass
class Expected:
    file: str
    anchor: str
    category: str
    severity: str
    note: str
    impact: str = ""
    keywords: List[str] = field(default_factory=list)
    optional: bool = False
    alt_anchors: List[str] = field(default_factory=list)

    @property
    def anchors(self) -> List[str]:
        return [a for a in [self.anchor] + list(self.alt_anchors) if a]


@dataclass
class Case:
    id: str
    requirement: str
    diff_ref: str
    diff: str
    expected: List[Expected]
    metadata: Dict[str, Any]

    @property
    def split(self) -> str:
        return str(self.metadata.get("split", ""))

    @property
    def language(self) -> str:
        return str(self.metadata.get("language", "other"))

    @property
    def group(self) -> str:
        return str(self.metadata.get("group") or self.id)

    @property
    def clean(self) -> bool:
        return not [e for e in self.expected if not e.optional]

    def files(self) -> List[FileDiff]:
        return parse_diff(self.diff)


def _read_jsonl(path: str) -> List[Dict[str, Any]]:
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError as e:
                raise ValueError("%s line %d is not valid JSON: %s" % (path, n, e))
    return rows


def load_dataset(root: str, split: str = "all") -> List[Case]:
    wanted = SPLITS if split == "all" else (split,)
    cases: List[Case] = []
    for s in wanted:
        path = os.path.join(root, s + ".jsonl")
        if not os.path.isfile(path):
            raise FileNotFoundError("dataset file not found: %s" % path)
        for row in _read_jsonl(path):
            inputs = row.get("inputs") or {}
            meta = dict(row.get("metadata") or {})
            meta.setdefault("split", s)
            ref = inputs.get("diff_ref", "")
            diff = inputs.get("diff", "")
            if ref:
                with open(os.path.join(root, ref), "r", encoding="utf-8") as fh:
                    diff = fh.read()
            expected = [Expected(file=e.get("file", ""), anchor=e.get("anchor", ""),
                                 category=e.get("category", ""), severity=e.get("severity", ""),
                                 note=e.get("note", ""), impact=e.get("impact", ""),
                                 keywords=list(e.get("keywords") or []), optional=bool(e.get("optional", False)),
                                 alt_anchors=list(e.get("alt_anchors") or []))
                        for e in (row.get("expectedOutputs") or {}).get("findings", [])]
            cases.append(Case(id=str(meta.get("id", "")), requirement=inputs.get("requirement", ""),
                              diff_ref=ref, diff=diff, expected=expected, metadata=meta))
    return cases


def _lines_for(anchor: str, f: FileDiff) -> List[int]:
    hits = [no for no, text in sorted(f.added_lines().items()) if anchor in text]
    if not hits:
        hits = [no for no, text in sorted(f.new_lines().items()) if anchor in text]
    if not hits:
        hits = [no for no, text in f.removed_lines() if anchor in text]
    return hits


def anchor_lines(exp: Expected, files: Sequence[FileDiff], primary_only: bool = False) -> List[int]:
    """Line numbers (new side) where the expected finding's anchor text occurs.

    ``anchor`` is the line a careful reviewer would point at. ``alt_anchors``
    are other lines that are equally fair to cite for the same defect, for
    example the statements left unprotected when an annotation is removed.
    """
    f = resolve_file(exp.file, files)
    if f is None:
        return []
    anchors = [exp.anchor] if primary_only else exp.anchors
    return sorted({no for a in anchors if a for no in _lines_for(a, f)})


def validate(cases: Sequence[Case]) -> List[str]:
    """Return a list of problems. Empty means the dataset is sound."""
    problems: List[str] = []
    seen: Dict[str, str] = {}
    groups: Dict[str, str] = {}
    for c in cases:
        where = c.id or "<case without id>"
        if not c.id:
            problems.append("a case has no metadata.id")
        if c.id in seen:
            problems.append("%s: duplicate id" % where)
        seen[c.id] = c.split
        if c.split not in SPLITS:
            problems.append("%s: split must be dev or test" % where)
        if groups.setdefault(c.group, c.split) != c.split:
            problems.append("%s: group %r appears in both splits (leakage)" % (where, c.group))
        if not c.requirement.strip():
            problems.append("%s: empty requirement" % where)
        files = c.files()
        if not files or not any(f.hunks for f in files):
            problems.append("%s: fixture has no parseable diff hunks" % where)
            continue
        for i, e in enumerate(c.expected):
            tag = "%s finding %d" % (where, i + 1)
            if e.severity not in SEVERITIES:
                problems.append("%s: severity %r not in %s" % (tag, e.severity, "/".join(SEVERITIES)))
            if e.category not in CATEGORIES:
                problems.append("%s: unknown category %r" % (tag, e.category))
            if not e.note:
                problems.append("%s: missing note" % tag)
            if resolve_file(e.file, files) is None:
                problems.append("%s: file %r is not in the fixture" % (tag, e.file))
            elif not anchor_lines(e, files, primary_only=True):
                problems.append("%s: anchor %r not found in %s" % (tag, e.anchor, e.file))
            valid = True
            for k in e.keywords:
                try:
                    re.compile(k)
                except re.error as err:
                    valid = False
                    problems.append("%s: keyword %r is not a valid regex (%s)" % (tag, k, err))
            # The gold description must satisfy its own keywords, or the keywords are too narrow.
            if valid and e.keywords and not any(re.search(k, e.note + " " + e.impact, re.I) for k in e.keywords):
                problems.append("%s: none of its keywords match its own note/impact" % tag)
    return problems


def split_hash(root: str, split: str) -> str:
    """Hash of a split's JSONL plus every fixture it references."""
    h = hashlib.sha256()
    path = os.path.join(root, split + ".jsonl")
    with open(path, "rb") as fh:
        h.update(fh.read())
    for row in _read_jsonl(path):
        ref = (row.get("inputs") or {}).get("diff_ref")
        if ref:
            with open(os.path.join(root, ref), "rb") as fh:
                h.update(ref.encode("utf-8") + b"\0" + fh.read())
    return h.hexdigest()


def write_lock(root: str) -> str:
    digest = split_hash(root, "test")
    with open(os.path.join(root, LOCK_NAME), "w", encoding="utf-8") as fh:
        json.dump({"split": "test", "sha256": digest}, fh)
        fh.write("\n")
    return digest


def check_lock(root: str) -> Optional[str]:
    """None if the held-out split matches its lock, else a description of the problem."""
    path = os.path.join(root, LOCK_NAME)
    if not os.path.isfile(path):
        return "no %s: the held-out split is not frozen (run `naqid eval lock`)" % LOCK_NAME
    with open(path, "r", encoding="utf-8") as fh:
        want = json.load(fh).get("sha256")
    got = split_hash(root, "test")
    if want != got:
        return ("the held-out test split changed since it was frozen. If that was deliberate, "
                "re-freeze with `naqid eval lock` and treat older reports as not comparable.")
    return None
