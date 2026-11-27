"""Provider-neutral chat interface and a small HTTP helper (stdlib only)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

Message = Dict[str, str]


class LLMError(Exception):
    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class PendingLLMRequest(Exception):
    """Raised in export mode when a request has no recorded response yet."""


@dataclass
class LLMResponse:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    cached: bool = False


def http_json(url: str, body: Optional[Dict[str, Any]], headers: Dict[str, str],
              timeout: int = 600, retries: int = 2, method: Optional[str] = None) -> Any:
    """POST (or GET when body is None) JSON and return the decoded JSON reply.

    Retries rate limits, server errors and connection failures with backoff.
    Client errors (4xx) are raised at once so callers can adapt the request.
    """
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "naqid"}
    hdrs.update(headers)
    last: Optional[Exception] = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method or ("POST" if data else "GET"))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code in (408, 409, 429) or e.code >= 500:
                last = LLMError("HTTP %d from %s: %s" % (e.code, url, text[:300]), e.code, text)
            else:
                raise LLMError("HTTP %d from %s: %s" % (e.code, url, text[:500]), e.code, text)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = LLMError("cannot reach %s: %s" % (url, e))
        except ValueError as e:
            raise LLMError("non-JSON reply from %s: %s" % (url, e))
        if attempt < retries:
            time.sleep(1.5 * (3 ** attempt))
    assert last is not None
    raise last


class ChatClient:
    """Base class. A provider implements build_request and parse_response."""

    provider = "base"

    def __init__(self, model: str, base_url: str = "", api_key: str = "", temperature: float = 0.0,
                 max_output_tokens: int = 2000, context_tokens: int = 8192, reasoning: str = "auto",
                 timeout: int = 600):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self.context_tokens = context_tokens
        self.reasoning = reasoning
        self.timeout = timeout

    @property
    def name(self) -> str:
        return "%s/%s" % (self.provider, self.model)

    def describe(self) -> Dict[str, Any]:
        """Everything that changes the model's answer. Used as the cassette key."""
        return {"provider": self.provider, "model": self.model, "temperature": self.temperature,
                "max_output_tokens": self.max_output_tokens, "context_tokens": self.context_tokens,
                "reasoning": self.reasoning}

    def build_request(self, messages: List[Message], schema: Optional[Dict[str, Any]]
                      ) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
        raise NotImplementedError

    def parse_response(self, data: Dict[str, Any]) -> LLMResponse:
        raise NotImplementedError

    def adapt(self, error: LLMError) -> bool:
        """Change the request shape after a 4xx. Return True to retry."""
        return False

    def chat(self, messages: List[Message], schema: Optional[Dict[str, Any]] = None) -> LLMResponse:
        for _ in range(6):
            url, headers, body = self.build_request(messages, schema)
            started = time.time()
            try:
                data = http_json(url, body, headers, timeout=self.timeout)
            except LLMError as e:
                if 400 <= e.status < 500 and e.status not in (401, 403, 404) and self.adapt(e):
                    continue
                raise
            resp = self.parse_response(data)
            resp.latency_s = time.time() - started
            return resp
        raise LLMError("gave up adapting the request for %s" % self.name)
