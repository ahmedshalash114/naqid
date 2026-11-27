"""Model resolution: turn "provider/model" plus config into a ready client."""
from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

from .anthropic import AnthropicClient
from .base import ChatClient, LLMError, LLMResponse, PendingLLMRequest
from .cassette import CassetteClient
from .ollama import OllamaClient, list_models, pick_chat_model
from .openai_compat import OpenAICompatClient

# provider -> (default base URL, env var with the API key, wire protocol)
PROVIDERS: Dict[str, Tuple[str, str, str]] = {
    # local runtimes
    "ollama": ("http://localhost:11434", "OLLAMA_API_KEY", "ollama"),
    "lmstudio": ("http://localhost:1234/v1", "", "openai"),
    "llamacpp": ("http://localhost:8080/v1", "", "openai"),
    "vllm": ("http://localhost:8000/v1", "", "openai"),
    # hosted APIs
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "openai"),
    "anthropic": ("https://api.anthropic.com", "ANTHROPIC_API_KEY", "anthropic"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "openai"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "openai"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY", "openai"),
    "together": ("https://api.together.xyz/v1", "TOGETHER_API_KEY", "openai"),
    "deepseek": ("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", "openai"),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", "openai"),
    "xai": ("https://api.x.ai/v1", "XAI_API_KEY", "openai"),
    # anything else that speaks the OpenAI protocol: set base_url yourself
    "compatible": ("", "", "openai"),
}

__all__ = ["ChatClient", "LLMError", "LLMResponse", "PendingLLMRequest", "PROVIDERS",
           "make_client", "split_model", "detect_local_model"]


def split_model(spec: str) -> Tuple[str, str]:
    if "/" not in spec:
        raise LLMError("model must look like provider/model, e.g. ollama/qwen2.5-coder:7b (got %r)" % spec)
    provider, model = spec.split("/", 1)
    provider = provider.lower()
    if provider not in PROVIDERS:
        raise LLMError("unknown provider %r. Known: %s. For any other OpenAI-compatible server use "
                       "compatible/<model> with --base-url." % (provider, ", ".join(sorted(PROVIDERS))))
    return provider, model


def ollama_base(cfg_base: str = "") -> str:
    base = cfg_base or os.environ.get("OLLAMA_HOST") or PROVIDERS["ollama"][0]
    if not base.startswith("http"):
        base = "http://" + base
    return base.rstrip("/")


def detect_local_model(base_url: str = "") -> Optional[str]:
    """If Ollama is running locally, return 'ollama/<best chat model>'."""
    try:
        name = pick_chat_model(list_models(ollama_base(base_url), timeout=3))
    except LLMError:
        return None
    return "ollama/" + name if name else None


def make_client(cfg: Any) -> ChatClient:
    """Build a client from a Config. Wraps it in a cassette when one is configured."""
    spec = cfg.model or detect_local_model(cfg.base_url) or ""
    if not spec:
        raise LLMError("no model configured. Pass --model provider/model, set NAQID_MODEL, or start "
                       "Ollama with a chat model pulled. Run `naqid doctor` for details.")
    provider, model = split_model(spec)
    default_base, key_env, protocol = PROVIDERS[provider]
    key_env = cfg.api_key_env or key_env
    api_key = os.environ.get(key_env, "") if key_env else ""
    base = ollama_base(cfg.base_url) if provider == "ollama" else (cfg.base_url or default_base)
    if not base:
        raise LLMError("provider %r needs --base-url" % provider)
    common = dict(model=model, base_url=base, api_key=api_key, temperature=cfg.temperature,
                  max_output_tokens=cfg.max_output_tokens, context_tokens=cfg.context_tokens,
                  reasoning=cfg.reasoning, timeout=cfg.timeout)
    offline = bool(cfg.cassette) and cfg.llm_mode in ("replay", "export")
    if protocol in ("anthropic", "openai") and key_env and not api_key and not offline \
            and provider not in ("lmstudio", "llamacpp", "vllm", "compatible"):
        raise LLMError("%s needs an API key in the %s environment variable" % (provider, key_env))
    client: ChatClient
    if protocol == "ollama":
        client = OllamaClient(**common)
    elif protocol == "anthropic":
        client = AnthropicClient(**common)
    else:
        client = OpenAICompatClient(provider=provider, **common)
    if cfg.cassette:
        mode = cfg.llm_mode if cfg.llm_mode in ("record", "replay", "export") else "record"
        client = CassetteClient(client, cfg.cassette, mode)
    return client
