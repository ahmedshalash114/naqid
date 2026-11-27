"""Native Ollama client.

Uses /api/chat rather than the OpenAI-compatible endpoint for two reasons:
structured output through a JSON schema grammar, and an explicit context
window. Ollama's default window is small and it truncates longer prompts
silently, which for a code reviewer means reviewing half a diff without
knowing it. naqid always sends num_ctx.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .base import ChatClient, LLMError, LLMResponse, Message, http_json

EMBEDDING_FAMILIES = ("bert", "nomic-bert", "embed")


class OllamaClient(ChatClient):
    provider = "ollama"

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._send_think = self.reasoning in ("on", "off")
        self._use_schema = True

    def build_request(self, messages: List[Message], schema: Optional[Dict[str, Any]]
                      ) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
        body: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": self.temperature,
                "num_ctx": self.context_tokens,
                "num_predict": self.max_output_tokens,
            },
        }
        if schema is not None:
            body["format"] = schema if self._use_schema else "json"
        if self._send_think:
            body["think"] = self.reasoning == "on"
        headers = {"Authorization": "Bearer " + self.api_key} if self.api_key else {}
        return self.base_url + "/api/chat", headers, body

    def adapt(self, error: LLMError) -> bool:
        msg = (error.body or str(error)).lower()
        if self._send_think and "think" in msg:
            self._send_think = False
            return True
        if self._use_schema and ("format" in msg or "schema" in msg):
            self._use_schema = False
            return True
        return False

    def parse_response(self, data: Dict[str, Any]) -> LLMResponse:
        if data.get("error"):
            raise LLMError("ollama: %s" % data["error"])
        msg = data.get("message") or {}
        return LLMResponse(
            text=msg.get("content") or "",
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0),
        )


def list_models(base_url: str, timeout: int = 5) -> List[Dict[str, Any]]:
    data = http_json(base_url.rstrip("/") + "/api/tags", None, {}, timeout=timeout, retries=0)
    return list(data.get("models") or [])


def pick_chat_model(models: List[Dict[str, Any]]) -> Optional[str]:
    """Choose a sensible default: skip embedding models, prefer code models, then size."""
    chat = []
    for m in models:
        details = m.get("details") or {}
        family = str(details.get("family") or "").lower()
        name = str(m.get("name") or "")
        if any(e in family for e in EMBEDDING_FAMILIES) or "embed" in name.lower():
            continue
        chat.append(m)
    if not chat:
        return None
    chat.sort(key=lambda m: (("code" in str(m.get("name")).lower()), int(m.get("size") or 0)), reverse=True)
    return str(chat[0].get("name"))
