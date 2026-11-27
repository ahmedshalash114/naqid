"""Unified diff parsing, line numbering and chunking.

The reviewer never sees a raw diff. It sees an *annotated* diff where every
line of the new file carries its real line number, because small models are
bad at counting from a hunk header and good at copying a number they can see.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")
GIT_HEADER_RE = re.compile(r"^diff --git (?:a/)?(.+?) (?:b/)?(.+)$")

DEFAULT_IGNORE = [
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
    "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock", "*.min.js", "*.min.css",
    "*.map", "*.snap", "*.svg", "*.png", "*.jpg", "*.jpeg", "*.gif", "*.ico", "*.pdf",
    "*.woff", "*.woff2", "dist/*", "build/*", "vendor/*", "node_modules/*",
    "*.generated.*", "*.pb.go", "*_pb2.py",
]

LANGUAGES = {
    ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".py": "python", ".js": "javascript",
    ".jsx": "javascript", ".mjs": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".go": "go", ".rs": "rust", ".rb": "ruby", ".php": "php", ".cs": "csharp",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp", ".swift": "swift",
    ".scala": "scala", ".sql": "sql", ".sh": "shell", ".yml": "yaml", ".yaml": "yaml",
    ".json": "json", ".toml": "toml", ".xml": "xml", ".html": "html", ".css": "css",
    ".md": "markdown", ".tf": "terraform", ".dart": "dart", ".vue": "vue",
}


@dataclass
class DiffLine:
    kind: str  # "+", "-" or " "
    text: str
    old_no: Optional[int]
    new_no: Optional[int]


@dataclass
class Hunk:
    old_start: int
    new_start: int
    section: str = ""
    lines: List[DiffLine] = field(default_factory=list)

    def header(self) -> str:
        old_n = sum(1 for l in self.lines if l.kind != "+")
        new_n = sum(1 for l in self.lines if l.kind != "-")
        tail = (" " + self.section) if self.section else ""
        return "@@ -%d,%d +%d,%d @@%s" % (self.old_start, old_n, self.new_start, new_n, tail)


@dataclass
class FileDiff:
    old_path: Optional[str]
    new_path: Optional[str]
    hunks: List[Hunk] = field(default_factory=list)
    binary: bool = False
    status: str = "modified"  # added | deleted | renamed | modified

    @property
    def path(self) -> str:
        return self.new_path or self.old_path or "<unknown>"

    @property
    def language(self) -> str:
        return language_of(self.path)

    def new_lines(self) -> Dict[int, str]:
        """Every line visible on the new side (added + context), by line number."""
        return {l.new_no: l.text for h in self.hunks for l in h.lines if l.new_no is not None}

    def added_lines(self) -> Dict[int, str]:
        return {l.new_no: l.text for h in self.hunks for l in h.lines if l.kind == "+"}

    def removed_lines(self) -> List[Tuple[int, str]]:
        """Removed lines as (anchor line on the new side, text)."""
        out: List[Tuple[int, str]] = []
        for h in self.hunks:
            cursor = h.new_start
            for l in h.lines:
                if l.new_no is not None:
                    cursor = l.new_no + 1
                else:
                    out.append((cursor, l.text))
        return out

    def changed_line_count(self) -> int:
        return sum(1 for h in self.hunks for l in h.lines if l.kind != " ")


def language_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    if name == "dockerfile" or name.startswith("dockerfile."):
        return "docker"
    dot = name.rfind(".")
    return LANGUAGES.get(name[dot:], "other") if dot >= 0 else "other"


def _strip_prefix(path: str) -> Optional[str]:
    path = path.strip()
    if "\t" in path:  # "--- a/file\t2026-01-01 ..." timestamps
        path = path.split("\t", 1)[0]
    if path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path


def parse_diff(text: str) -> List[FileDiff]:
    """Parse a unified diff (git or plain) into files and hunks.

    Hunk bodies are delimited by the counts in the hunk header, so a removed SQL
    comment (which renders as a line starting with ``---``) is never mistaken
    for a file header.
    """
    files: List[FileDiff] = []
    cur: Optional[FileDiff] = None
    lines = text.replace("\r\n", "\n").split("\n")
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        m = GIT_HEADER_RE.match(line)
        if m:
            cur = FileDiff(old_path=m.group(1), new_path=m.group(2))
            files.append(cur)
            i += 1
            continue
        if line.startswith("--- ") and i + 1 < n and lines[i + 1].startswith("+++ "):
            old_p, new_p = _strip_prefix(line[4:]), _strip_prefix(lines[i + 1][4:])
            if cur is None or cur.hunks:
                cur = FileDiff(old_path=old_p, new_path=new_p)
                files.append(cur)
            else:
                cur.old_path, cur.new_path = old_p, new_p
            if old_p is None:
                cur.status = "added"
            elif new_p is None:
                cur.status = "deleted"
            i += 2
            continue
        if cur is not None and not cur.hunks:
            if line.startswith("new file mode"):
                cur.status = "added"
            elif line.startswith("deleted file mode"):
                cur.status = "deleted"
            elif line.startswith("rename from "):
                cur.status, cur.old_path = "renamed", line[len("rename from "):]
            elif line.startswith("rename to "):
                cur.status, cur.new_path = "renamed", line[len("rename to "):]
            elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
                cur.binary = True
        hm = HUNK_RE.match(line)
        if hm and cur is not None:
            old_start, new_start = int(hm.group(1)), int(hm.group(3))
            old_left = int(hm.group(2)) if hm.group(2) is not None else 1
            new_left = int(hm.group(4)) if hm.group(4) is not None else 1
            hunk = Hunk(old_start=old_start, new_start=new_start, section=hm.group(5).strip())
            old_no, new_no = old_start, new_start
            i += 1
            while i < n and (old_left > 0 or new_left > 0):
                body = lines[i]
                if body.startswith("\\"):  # "\ No newline at end of file"
                    i += 1
                    continue
                kind = body[:1] if body[:1] in ("+", "-", " ") else " "
                content = body[1:] if body[:1] in ("+", "-", " ") else body
                if kind == "+":
                    hunk.lines.append(DiffLine("+", content, None, new_no))
                    new_no += 1
                    new_left -= 1
                elif kind == "-":
                    hunk.lines.append(DiffLine("-", content, old_no, None))
                    old_no += 1
                    old_left -= 1
                else:
                    hunk.lines.append(DiffLine(" ", content, old_no, new_no))
                    old_no += 1
                    new_no += 1
                    old_left -= 1
                    new_left -= 1
                i += 1
            cur.hunks.append(hunk)
            continue
        i += 1
    return files


def is_ignored(path: str, patterns: Sequence[str]) -> bool:
    base = path.rsplit("/", 1)[-1]
    for pat in patterns:
        if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(base, pat) or fnmatch.fnmatch(path, "*/" + pat):
            return True
    return False


def annotate_hunk(hunk: Hunk) -> str:
    out = [hunk.header()]
    for l in hunk.lines:
        if l.kind == "-":
            out.append("      - " + l.text)
        else:
            out.append("%5d %s %s" % (l.new_no, "+" if l.kind == "+" else " ", l.text))
    return "\n".join(out)


def annotate_file(f: FileDiff) -> str:
    head = "### File: %s (%s)" % (f.path, f.status)
    if f.status == "renamed" and f.old_path and f.old_path != f.new_path:
        head += " from %s" % f.old_path
    return "\n".join([head] + [annotate_hunk(h) for h in f.hunks])


def _split_hunk(h: Hunk, max_lines: int) -> List[Hunk]:
    parts: List[Hunk] = []
    for start in range(0, len(h.lines), max_lines):
        chunk = h.lines[start:start + max_lines]
        first_old = next((l.old_no for l in chunk if l.old_no is not None), h.old_start)
        first_new = next((l.new_no for l in chunk if l.new_no is not None), h.new_start)
        parts.append(Hunk(first_old, first_new, h.section, chunk))
    return parts


def chunk_files(files: Sequence[FileDiff], max_chars: int) -> List[List[FileDiff]]:
    """Pack files into chunks that fit a character budget.

    A file larger than the budget is split by hunk; a hunk larger than the
    budget is split by line window. Nothing is silently dropped.
    """
    pieces: List[FileDiff] = []
    for f in files:
        if len(annotate_file(f)) <= max_chars:
            pieces.append(f)
            continue
        for h in f.hunks:
            subs = [h]
            if len(annotate_hunk(h)) > max_chars:
                avg = max(20, len(annotate_hunk(h)) // max(1, len(h.lines)))
                subs = _split_hunk(h, max(10, max_chars // avg - 2))
            for s in subs:
                pieces.append(FileDiff(f.old_path, f.new_path, [s], f.binary, f.status))
    chunks: List[List[FileDiff]] = []
    cur: List[FileDiff] = []
    used = 0
    for p in pieces:
        size = len(annotate_file(p)) + 2
        if cur and used + size > max_chars:
            chunks.append(cur)
            cur, used = [], 0
        cur.append(p)
        used += size
    if cur:
        chunks.append(cur)
    return chunks


def reviewable(files: Sequence[FileDiff], ignore: Sequence[str]) -> Tuple[List[FileDiff], List[Tuple[str, str]]]:
    """Split files into those worth reviewing and those skipped, with a reason."""
    keep: List[FileDiff] = []
    skipped: List[Tuple[str, str]] = []
    for f in files:
        if f.binary:
            skipped.append((f.path, "binary"))
        elif is_ignored(f.path, ignore):
            skipped.append((f.path, "ignored by pattern"))
        elif not f.hunks:
            skipped.append((f.path, "no content change"))
        else:
            keep.append(f)
    return keep, skipped
