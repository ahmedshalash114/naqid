# Changelog

## 0.1.0 (2026-11-27)

First public version.

- Review pipeline: diff parsing with real line numbers, chunking, schema-constrained
  review call, mechanical grounding, optional verification pass, dedup and ranking.
- Providers: native Ollama and Anthropic clients, and one adaptive client for every
  OpenAI-compatible endpoint.
- Outputs: terminal, Markdown, JSON, SARIF, GitHub annotations, and a COMMENT-only
  pull request review. Shadow mode by default.
- Evals: 50-case seed dataset in 10 languages with a frozen held-out split, a rubric,
  a deterministic matcher with an optional LLM judge, sliced metrics with confidence
  intervals, run comparison and CI gates.
- Record and replay of model calls, with the baseline run committed.
- Baseline measured on `qwen3.5:4b` through Ollama.
