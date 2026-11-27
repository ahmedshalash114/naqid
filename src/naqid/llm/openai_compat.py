"""Client for any OpenAI-compatible /chat/completions endpoint.

"Compatible" covers a lot of ground: hosted APIs, LM Studio, llama.cpp, vLLM,
gateways. They disagree on structured output, on the token-limit parameter and
on whether temperature may be set. Rather than keep a table of model names
that goes stale, the client starts with the richest request and steps down
whenever the server rejects a parameter.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .base import ChatClient, LLMError, LLMResponse, Message

JSON_MODES = ("schema", "object", "none")


class OpenAICompatClient(ChatClient):
    provider = "openai"

    def __init__(self, *args: Any, provider: str = "openai", extra_headers: Optional[Dict[str, str]] = None,
                 **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.provider = provider
        self.extra_headers = extra_headers or {}
        self.json_mode = "schema"
        self.token_param = "max_tokens"
        self.send_temperature = True

    def build_request(self, messages: List[Message], schema: Optional[Dict[str, Any]]
                      ) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
        body: Dict[str, Any] = {"model": self.model, "messages": messages}
        body[self.token_param] = self.max_output_tokens
        if self.send_temperature:
            body["temperature"] = self.temperature
        if schema is not None:
            if self.json_mode == "schema":
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "naqid_result", "strict": False, "schema": schema},
                }
            elif self.json_mode == "object":
                body["response_format"] = {"type": "json_object"}
        headers = dict(self.extra_headers)
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        return self.base_url + "/chat/completions", headers, body

    def adapt(self, error: LLMError) -> bool:
        msg = (error.body or str(error)).lower()
        if "max_completion_tokens" in msg and self.token_param == "max_tokens":
            self.token_param = "max_completion_tokens"
            return True
        if "temperature" in msg and self.send_temperature:
            self.send_temperature = False
            return True
        if any(k in msg for k in ("response_format", "json_schema", "json_object", "schema", "grammar")):
            idx = JSON_MODES.index(self.json_mode)
            if idx < len(JSON_MODES) - 1:
                self.json_mode = JSON_MODES[idx + 1]
                return True
        return False

    def parse_response(self, data: Dict[str, Any]) -> LLMResponse:
        if data.get("error"):
            err = data["error"]
            raise LLMError("%s: %s" % (self.provider, err.get("message") if isinstance(err, dict) else err))
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("%s returned no choices" % self.provider)
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):  # some gateways return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        usage = data.get("usage") or {}
        return LLMResponse(
            text=content,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )
