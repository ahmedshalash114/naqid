"""Record and replay model calls.

A cassette is a JSONL file of (request key -> response). It gives three things:

* reproducibility: a published eval report can be re-scored from its cassette
  with no model and no GPU;
* cheap iteration: change the matcher or the metrics and re-run in a second;
* an offline bridge: ``export`` mode writes the requests that still need an
  answer to ``<cassette>.pending.jsonl`` so they can be run on a machine that
  has the model but not the code, then imported back.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Optional

from .base import ChatClient, LLMResponse, Message, PendingLLMRequest

MODES = ("record", "replay", "export")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def request_key(client: ChatClient, messages: List[Message], schema: Optional[Dict[str, Any]]) -> str:
    payload = {"client": client.describe(), "messages": messages, "schema": schema}
    return _sha(json.dumps(payload, sort_keys=True, ensure_ascii=False))


class Cassette:
    def __init__(self, path: str):
        self.path = path
        self.entries: Dict[str, Dict[str, Any]] = {}
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        row = json.loads(line)
                        self.entries[row["key"]] = row["response"]

    def get(self, key: str) -> Optional[LLMResponse]:
        row = self.entries.get(key)
        if row is None:
            return None
        return LLMResponse(text=row.get("text", ""), prompt_tokens=int(row.get("prompt_tokens") or 0),
                           completion_tokens=int(row.get("completion_tokens") or 0),
                           latency_s=float(row.get("latency_s") or 0.0), cached=True)

    def put(self, key: str, resp: LLMResponse) -> None:
        row = {"text": resp.text, "prompt_tokens": resp.prompt_tokens,
               "completion_tokens": resp.completion_tokens, "latency_s": round(resp.latency_s, 3)}
        self.entries[key] = row
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"key": key, "response": row}, ensure_ascii=False) + "\n")

    def save_sorted(self) -> None:
        """Rewrite the file with one entry per key, sorted, for stable diffs."""
        with open(self.path, "w", encoding="utf-8") as fh:
            for key in sorted(self.entries):
                fh.write(json.dumps({"key": key, "response": self.entries[key]}, ensure_ascii=False) + "\n")


class CassetteClient(ChatClient):
    """Wraps a real client. Same interface, answers from the cassette when it can."""

    def __init__(self, inner: ChatClient, path: str, mode: str = "record"):
        if mode not in MODES:
            raise ValueError("cassette mode must be one of %s" % ", ".join(MODES))
        self.inner = inner
        self.cassette = Cassette(path)
        self.mode = mode
        self.pending_path = path + ".pending.jsonl"
        self._pending_keys = set()
        self.provider, self.model = inner.provider, inner.model

    @property
    def name(self) -> str:
        return self.inner.name

    def describe(self) -> Dict[str, Any]:
        return self.inner.describe()

    def chat(self, messages: List[Message], schema: Optional[Dict[str, Any]] = None) -> LLMResponse:
        key = request_key(self.inner, messages, schema)
        hit = self.cassette.get(key)
        if hit is not None:
            return hit
        if self.mode == "replay":
            raise PendingLLMRequest("no recorded response for request %s (cassette %s)" % (key[:12], self.cassette.path))
        if self.mode == "export":
            if key not in self._pending_keys:
                self._pending_keys.add(key)
                url, _headers, body = self.inner.build_request(messages, schema)
                row = {"key": key, "url": url, "body": body}
                with open(self.pending_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            raise PendingLLMRequest("request %s exported to %s" % (key[:12], self.pending_path))
        resp = self.inner.chat(messages, schema)
        self.cassette.put(key, resp)
        return resp


def import_responses(cassette_path: str, responses_path: str, client: ChatClient) -> int:
    """Add externally-run responses to a cassette.

    Each line is {"key": ..., "raw": <provider reply JSON>, "latency_s": ...} or an
    already-normalised {"key": ..., "text": ..., "prompt_tokens": ..., ...}.
    """
    cas = Cassette(cassette_path)
    count = 0
    with open(responses_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if "raw" in row:
                resp = client.parse_response(row["raw"])
                resp.latency_s = float(row.get("latency_s") or 0.0)
            else:
                resp = LLMResponse(text=row.get("text", ""), prompt_tokens=int(row.get("prompt_tokens") or 0),
                                   completion_tokens=int(row.get("completion_tokens") or 0),
                                   latency_s=float(row.get("latency_s") or 0.0))
            cas.put(row["key"], resp)
            count += 1
    cas.save_sorted()
    return count
