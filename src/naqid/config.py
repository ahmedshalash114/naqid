"""Configuration: defaults < .naqid.toml < environment < command-line flags."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, fields
from typing import Any, Dict, List, Optional

from .diff import DEFAULT_IGNORE

CONFIG_NAMES = (".naqid.toml", "naqid.toml")

DEFAULT_SENSITIVE = [
    "*auth*", "*login*", "*password*", "*secret*", "*token*", "*crypto*", "*payment*",
    "*billing*", "*invoice*", "*migration*", "*.sql", "*security*", "*permission*",
    "Dockerfile", "*.tf", ".github/workflows/*",
]


@dataclass
class Config:
    model: str = ""                 # "provider/model", e.g. "ollama/qwen2.5-coder:7b"
    base_url: str = ""              # override the provider endpoint
    api_key_env: str = ""           # name of the env var holding the API key
    temperature: float = 0.0
    context_tokens: int = 8192      # context window to plan for (and to request from Ollama)
    max_output_tokens: int = 2000
    reasoning: str = "auto"         # auto | on | off  (thinking mode, where the model has one)
    timeout: int = 600
    verify: bool = False            # second skeptic pass per finding
    require_evidence: bool = False  # drop findings whose quote is not in the diff
    max_findings: int = 10
    min_severity: str = "low"
    mode: str = "shadow"            # shadow = never post to the PR | comment = post review comments
    ignore: List[str] = field(default_factory=lambda: list(DEFAULT_IGNORE))
    rules: List[str] = field(default_factory=lambda: [".naqid/rules", "REVIEW.md"])
    sensitive_paths: List[str] = field(default_factory=lambda: list(DEFAULT_SENSITIVE))
    large_change_lines: int = 400
    cassette: str = ""              # path of a record/replay file
    llm_mode: str = "live"          # live | record | replay | export

    def to_public_dict(self) -> Dict[str, Any]:
        keys = ("model", "temperature", "context_tokens", "max_output_tokens", "reasoning",
                "verify", "require_evidence", "max_findings", "min_severity")
        return {k: getattr(self, k) for k in keys}


# --- a minimal TOML reader, used only where tomllib/tomli are unavailable ---------

_KEY_RE = re.compile(r"^([A-Za-z0-9_\-\.]+)\s*=\s*(.*)$")


def _strip_comment(line: str) -> str:
    out, in_str, quote = [], False, ""
    for ch in line:
        if in_str:
            out.append(ch)
            if ch == quote:
                in_str = False
        elif ch in "\"'":
            in_str, quote = True, ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out).strip()


def _toml_value(raw: str) -> Any:
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        parts, buf, in_str, quote = [], [], False, ""
        for ch in inner:
            if in_str:
                buf.append(ch)
                if ch == quote:
                    in_str = False
            elif ch in "\"'":
                in_str, quote = True, ch
                buf.append(ch)
            elif ch == ",":
                parts.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
        parts.append("".join(buf))
        return [_toml_value(p) for p in parts if p.strip()]
    if raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
        return json.loads(raw)
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1]
    if raw in ("true", "false"):
        return raw == "true"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        raise ValueError("unsupported TOML value: %r" % raw)


def parse_toml_minimal(text: str) -> Dict[str, Any]:
    """Parse the TOML subset naqid's own files use: tables, strings, numbers,
    booleans and (possibly multi-line) arrays of scalars."""
    root: Dict[str, Any] = {}
    cur = root
    pending_key, pending = None, ""
    for raw_line in text.splitlines():
        line = _strip_comment(raw_line)
        if not line:
            continue
        if pending_key is not None:
            pending += " " + line
            if pending.count("[") == pending.count("]"):
                cur[pending_key] = _toml_value(pending)
                pending_key, pending = None, ""
            continue
        if line.startswith("[") and line.endswith("]") and "=" not in line:
            cur = root
            for part in line.strip("[]").strip().split("."):
                cur = cur.setdefault(part.strip(), {})
            continue
        m = _KEY_RE.match(line)
        if not m:
            raise ValueError("cannot parse TOML line: %r" % raw_line)
        key, value = m.group(1), m.group(2)
        if value.startswith("[") and value.count("[") != value.count("]"):
            pending_key, pending = key, value
            continue
        cur[key] = _toml_value(value)
    return root


def load_toml(path: str) -> Dict[str, Any]:
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        import tomllib  # Python 3.11+
        return tomllib.loads(data.decode("utf-8"))
    except ImportError:
        pass
    try:
        import tomli  # type: ignore
        return tomli.loads(data.decode("utf-8"))
    except ImportError:
        return parse_toml_minimal(data.decode("utf-8"))


def find_config(start: str = ".") -> Optional[str]:
    cur = os.path.abspath(start)
    while True:
        for name in CONFIG_NAMES:
            cand = os.path.join(cur, name)
            if os.path.isfile(cand):
                return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def load_config(path: Optional[str] = None, overrides: Optional[Dict[str, Any]] = None,
                start: str = ".") -> Config:
    cfg = Config()
    known = {f.name: f for f in fields(Config)}
    path = path or find_config(start)
    if path:
        data = load_toml(path)
        flat = dict(data)
        for section in ("review", "model", "risk", "llm"):  # allow light grouping
            if isinstance(flat.get(section), dict):
                flat.update(flat.pop(section))
        for key, value in flat.items():
            if key in known:
                setattr(cfg, key, value)
    env_map = {"NAQID_MODEL": "model", "NAQID_BASE_URL": "base_url", "NAQID_API_KEY_ENV": "api_key_env"}
    for env, key in env_map.items():
        if os.environ.get(env):
            setattr(cfg, key, os.environ[env])
    for key, value in (overrides or {}).items():
        if value is not None and key in known:
            setattr(cfg, key, value)
    return cfg


def load_rules(paths: List[str], root: str = ".") -> str:
    """Concatenate project review rules (markdown files or a directory of them)."""
    chunks: List[str] = []
    for p in paths:
        full = p if os.path.isabs(p) else os.path.join(root, p)
        if os.path.isdir(full):
            for name in sorted(os.listdir(full)):
                if name.lower().endswith((".md", ".txt")):
                    with open(os.path.join(full, name), "r", encoding="utf-8") as fh:
                        chunks.append(fh.read().strip())
        elif os.path.isfile(full):
            with open(full, "r", encoding="utf-8") as fh:
                chunks.append(fh.read().strip())
    return "\n\n".join(c for c in chunks if c)
