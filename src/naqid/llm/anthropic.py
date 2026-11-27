"""Native Anthropic Messages API client.

Structured output goes through a forced tool call, which has been part of the
Messages API for a long time and does not depend on model-specific features.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from .base import ChatClient, LLMError, LLMResponse, Message

API_VERSION = "2023-06-01"
TOOL_NAME = "report"


class AnthropicClient(ChatClient):
    provider = "anthropic"

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.send_temperature = True

    def build_request(self, messages: List[Message], schema: Optional[Dict[str, Any]]
                      ) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [m for m in messages if m["role"] != "system"]
        body: Dict[str, Any] = {"model": self.model, "max_tokens": self.max_output_tokens, "messages": turns}
        if system:
            body["system"] = system
        if self.send_temperature:
            body["temperature"] = self.temperature
        if schema is not None:
            body["tools"] = [{"name": TOOL_NAME, "description": "Return the structured result.",
                              "input_schema": schema}]
            body["tool_choice"] = {"type": "tool", "name": TOOL_NAME}
        headers = {"x-api-key": self.api_key, "anthropic-version": API_VERSION}
        return self.base_url + "/v1/messages", headers, body

    def adapt(self, error: LLMError) -> bool:
        msg = (error.body or str(error)).lower()
        if "temperature" in msg and self.send_temperature:
            self.send_temperature = False
            return True
        return False

    def parse_response(self, data: Dict[str, Any]) -> LLMResponse:
        if data.get("type") == "error":
            raise LLMError("anthropic: %s" % (data.get("error") or {}).get("message"))
        text = ""
        for block in data.get("content") or []:
            if block.get("type") == "tool_use":
                text = json.dumps(block.get("input") or {})
                break
            if block.get("type") == "text":
                text += block.get("text") or ""
        usage = data.get("usage") or {}
        return LLMResponse(text=text, prompt_tokens=int(usage.get("input_tokens") or 0),
                           completion_tokens=int(usage.get("output_tokens") or 0))
