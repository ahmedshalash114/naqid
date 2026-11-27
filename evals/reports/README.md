# Reports

Each report is a pair: `<name>.json` (everything, machine-readable) and
`<name>.md` (the same, for people). A report records the model, the settings,
the prompt version and a hash of the dataset it ran on, so two reports can be
compared only when they are comparable.

| Report | What it is |
|---|---|
| `v0.1.0-qwen3.5-4b-dev` | Default settings, dev split (35 cases) |
| `v0.1.0-qwen3.5-4b-test` | Default settings, held-out test split (15 cases) |
| `v0.1.0-qwen3.5-4b-verify-all` | The verification-pass experiment on all 50 cases |

## How the baseline was produced

- Model: `qwen3.5:4b` (4.2B parameters, Q4_K_M) served by Ollama 0.32.15 on an
  Apple Silicon MacBook Pro.
- Settings: `reasoning=off`, `temperature=0`, `context_tokens=8192`,
  `max_output_tokens=2000`. Everything else default.
- Run on 2026-11-27 against the dataset hashes recorded in each report.

The prompt was not tuned against either split before this run. Two dev-split
labels were tightened after reading the dev report (see the main README); the
test split's labels were tightened in the same pass, before the model had been
run on it, and then frozen.

## Cassettes

`cassettes/qwen3.5-4b.jsonl` holds the 78 model replies behind these reports
(50 review calls, 28 verification calls), keyed by a hash of the full request.
Replaying it reproduces the reports exactly, with no model:

```bash
naqid eval run --split dev --model ollama/qwen3.5:4b --reasoning off \
  --cassette evals/reports/cassettes/qwen3.5-4b.jsonl --llm-mode replay
```

Add `--verify --split all` for the verification experiment. The unit tests and
CI do this on every change, so a prompt edit that is not accompanied by a new
recorded run fails the build.

Two things to know about the recorded text:

1. Replies are stored as the model's JSON re-serialised without insignificant
   whitespace. Keys, values and their order are unchanged. Each one was checked
   against a SHA-256 of the original taken where the model ran.
2. In the 28 verification replies, the `verdict` is exact and the free-text
   `reason` is cut to its first 200 characters (marked `[...]`) to keep the
   file small. Scoring uses only the verdict.

Latency figures are wall-clock time per request on that laptop and include
prompt evaluation.

## Adding your own

```bash
naqid eval run --model <provider/model> --label "<what changed>" \
  --cassette evals/reports/cassettes/<name>.jsonl --llm-mode record
```

Do not commit cassettes or reports produced from private code: they quote it.
