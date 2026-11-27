<div align="center">

# naqid · ناقد

**The AI code reviewer that comes with its own report card.**

Runs on the model you choose, local or hosted. Ships with the evals that tell you whether it is good enough for *your* code before it comments on a single pull request.

[![ci](https://github.com/ahmedshalash114/naqid/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedshalash114/naqid/actions/workflows/ci.yml)
![license](https://img.shields.io/badge/license-Apache--2.0-blue)
![python](https://img.shields.io/badge/python-3.9%2B-blue)
![dependencies](https://img.shields.io/badge/runtime%20dependencies-0-brightgreen)

</div>

*naqid* (ناقد) is Arabic for "critic": someone whose job is to judge a work fairly and say exactly what is wrong with it.

```console
$ naqid review --diff evals/dataset/fixtures/java-rounding-001.diff \
    --requirement "Round the invoice total to 2 decimal places using HALF_UP." \
    --model ollama/qwen3.5:4b --reasoning off

1. [HIGH] Incorrect rounding mode used
   src/main/java/com/acme/billing/InvoiceCalculator.java:50  (business_correctness)
   > return value.setScale(2, RoundingMode.HALF_EVEN);
   Why:    The requirement specifies using HALF_UP rounding, but the code uses HALF_EVEN (banker's rounding). This causes different results for values exactly halfway between two decimal places.
   Impact: Invoice totals will be calculated incorrectly for amounts ending in .005 or .015, leading to financial discrepancies that contradict the business requirement.
   Fix:    Change `RoundingMode.HALF_EVEN` to `RoundingMode.HALF_UP`.

Attention level for the human reviewer: HIGH  (touches sensitive paths: src/main/java/com/acme/billing/InvoiceCalculator.java; high-severity finding)
ollama/qwen3.5:4b · 1 file(s) · 1 model call(s) · 11.2s · 721+210 tokens
naqid is advisory. A human reviewer owns the merge decision.
```

That is real output from a 4-billion-parameter model running on a laptop, with no code leaving the machine. On a clean refactor the same model says `No findings.` and stops, which matters just as much.

## Why another AI reviewer

Most AI reviewers ask you to trust them. You install the app, comments start appearing, and whether they are right is a matter of opinion. When the model, the prompt or the price changes, you find out from your developers' mood.

naqid is built the other way round:

| | What it means |
|---|---|
| **Eval-first** | A labelled dataset, a rubric and a scoring harness live in this repository. Every model and every prompt change is measured on the same cases, with confidence intervals, before it goes near a pull request. |
| **Any model** | Ollama, LM Studio, llama.cpp and vLLM locally; OpenAI, Anthropic, Gemini, OpenRouter, Groq, Mistral, DeepSeek, Together and xAI hosted; anything OpenAI-compatible with one flag. Switch with `--model`. |
| **Private by default** | With a local model, the diff never leaves your machine. No telemetry, no account, no server. |
| **Silence is a feature** | The reviewer is told that an empty list is a correct answer, and false alarms on clean changes are a headline metric. |
| **Grounded** | Every finding must quote the code it complains about. The quote is checked against the diff mechanically; findings about code that is not there are dropped without asking a model. |
| **Advisory, always** | naqid cannot approve, block or merge. It reports findings and an attention level; a person decides. |
| **Zero dependencies** | Pure standard-library Python 3.9+. It installs anywhere and has nothing to audit but itself. |
| **Reproducible** | Model calls can be recorded and replayed. Every number below can be re-derived from a file in this repo, without a GPU, in under a second. |

## Quickstart

```bash
# 1. Install (no dependencies)
pipx install git+https://github.com/ahmedshalash114/naqid
#    or: uv tool install git+https://github.com/ahmedshalash114/naqid

# 2. Have a model. For a local one:
ollama pull qwen2.5-coder:7b

# 3. Check the setup. naqid finds your local Ollama model by itself.
naqid doctor

# 4. Review your branch against main
naqid review
```

More ways to point it at code:

```bash
naqid review --staged                               # what you are about to commit
naqid review --base develop --head my-feature       # any two refs
git diff HEAD~3 | naqid review                      # any diff on stdin
naqid review --pr https://github.com/owner/repo/pull/123
naqid review --requirement @ticket.md               # tell it what the change is supposed to do
naqid review --format sarif -o review.sarif         # also: text, md, json, github
naqid review --fail-on high                         # exit 1 for CI, only if you want a gate
```

Telling naqid the requirement is the single biggest quality lever. "Wrong" needs a definition of "right".

## Use any model

```bash
naqid review --model ollama/qwen2.5-coder:7b
naqid review --model lmstudio/<loaded-model>
naqid review --model openai/<model>                 # OPENAI_API_KEY
naqid review --model anthropic/<model>              # ANTHROPIC_API_KEY
naqid review --model gemini/<model>                 # GEMINI_API_KEY
naqid review --model openrouter/<vendor>/<model>    # OPENROUTER_API_KEY
naqid review --model compatible/<model> --base-url http://gpu-box:8000/v1
```

| Provider | Protocol | Status |
|---|---|---|
| `ollama` | Native `/api/chat` with schema-constrained output and an explicit context window | Run end to end on a real model (the baseline below) |
| `lmstudio`, `llamacpp`, `vllm`, `compatible` | OpenAI-compatible | Request and response handling covered by tests against a fake server; not yet run against live servers |
| `openai`, `gemini`, `openrouter`, `groq`, `together`, `deepseek`, `mistral`, `xai` | OpenAI-compatible | Same |
| `anthropic` | Native Messages API, structured output via a forced tool call | Same |

OpenAI-compatible servers disagree about structured output, token-limit parameters and temperature. Rather than keep a table of model names that goes stale, naqid starts with the richest request and steps down whenever a server rejects a parameter. If a provider misbehaves, please open an issue with the error text.

Two details matter for small local models. Ollama's default context window is small and it truncates longer prompts silently, so naqid always sets the window explicitly and splits large diffs to fit it. And every line of the diff is shown to the model with its real line number, because small models copy a number far more reliably than they count from a hunk header.

## How it works

```mermaid
flowchart LR
    A[diff] --> B[filter<br/>lockfiles, binaries, generated]
    B --> C[chunk to fit<br/>the context window]
    C --> D{{review<br/>model call}}
    D --> E[ground<br/>is the quoted code<br/>really in the diff?]
    E --> F{{verify<br/>optional skeptic pass}}
    F --> G[dedup, rank, cap]
    G --> H[findings +<br/>attention level]
```

Only the two hexagons call a model. Everything else is deterministic, which is what makes the pipeline testable.

- **Review.** One call per chunk, with the requirement, your project rules and the numbered diff. The output is schema-constrained JSON where the provider supports it and repaired where it does not.
- **Ground.** A finding survives only if its file is in the diff and its quoted evidence (or, failing that, its line) is really there. When the quote is found, the line number is corrected to where the quote actually is.
- **Verify** (off by default). A second call per finding that tries to refute it. Whether this helps depends on the model, so naqid measures it instead of assuming. See the result below.
- **Attention level.** Sensitive paths, change size and finding severity produce a low/medium/high signal for the human reviewer. It is a pointer, never a verdict.

## Evals: the part that makes it trustworthy

```
evals/
├── rubric/         what counts as a valid finding, and how severe
├── dataset/        dev.jsonl (35 cases, for tuning) · test.jsonl (15, frozen) · fixtures/
└── reports/        versioned results + the recorded model calls behind them
```

The seed dataset has 50 cases in 10 languages: 38 changes with a planted defect (39 expected findings) and 12 clean changes that a trigger-happy reviewer will wrongly comment on. Cases follow the [Dokimos](https://github.com/dokimos-dev/dokimos) JSONL shape (`inputs` / `expectedOutputs` / `metadata`), so a Java/JUnit runner can load the same files. Only `inputs` ever reaches a prompt; a test enforces it.

```bash
naqid eval validate                                    # dataset sound? held-out split still frozen?
naqid eval run --model ollama/qwen2.5-coder:7b         # dev split
naqid eval run --split test --model <model>            # held-out split, once you stop tuning
naqid eval compare evals/reports/a.json evals/reports/b.json
naqid eval run --split test --model <model> --min-precision 0.8 --max-false-alarm 0.1   # CI gate
naqid eval run --reviewer-cmd "python other_reviewer.py"   # score any other tool on the same cases
```

### Baseline: a 4B local model

`qwen3.5:4b` (Q4_K_M) through Ollama 0.32 on an Apple Silicon MacBook Pro, thinking off, temperature 0, prompt version `62cd45f8a7`, default settings.

| | Dev (35 cases) | Test, held out (15 cases) |
|---|---|---|
| Precision | 86% (19/22, 95% CI 67–95%) | 100% (6/6, 95% CI 61–100%) |
| Recall | 68% (19/28, 95% CI 49–82%) | 55% (6/11, 95% CI 28–79%) |
| High-severity recall | 60% (9/15) | 67% (4/6) |
| Clean changes with a false alarm | 0 of 8 | 0 of 4 |
| Latency per case (p50 / p90) | 6.8s / 8.0s | 2.7s / 9.3s |
| Unparseable replies | 0 | 0 |

Full reports: [dev](evals/reports/v0.1.0-qwen3.5-4b-dev.md), [test](evals/reports/v0.1.0-qwen3.5-4b-test.md). Reproduce them without a model:

```bash
naqid eval run --split test --model ollama/qwen3.5:4b --reasoning off \
  --cassette evals/reports/cassettes/qwen3.5-4b.jsonl --llm-mode replay
```

**How to read this honestly:**

- The intervals are wide because the dataset is small. This baseline says "a 4B model is quiet on clean changes and catches roughly half to two thirds of obvious single-hunk defects". It does not support ranking two similar models; `eval compare` will tell you when the intervals overlap.
- The seed cases are small, synthetic, single-purpose diffs with the requirement spelled out. Real pull requests are harder. Expect lower numbers on your own code, and measure them.
- It missed things a reviewer must not miss: an `UPDATE` with no `WHERE`, a committed API key, an action marked `[AllowAnonymous]`. A 4B model is a first-pass filter, not a security review.
- One of the six test-split true positives is a scoring artefact. On `go-defer-in-loop-034` the model argued itself out of the finding inside its own explanation ("I think this change is sound"), emitted it anyway, and the keyword matcher credited it. Counted by hand the test split is 5/5 precision and 5/11 (45%) recall. The published number is left as the frozen scorer computed it, because adjusting a held-out score after seeing it is how benchmarks stop meaning anything. The fix (dropping self-retracting findings) is on the roadmap and will be measured on dev first.
- Reading the dev report by hand also caught two findings the first version of the labels over-credited: right line, wrong reason. The labels were tightened before the test split was run. Deterministic matching is transparent and cheap, and it still needs a person to read the near-miss list.

### Does a second "skeptic" pass help? Measured, not assumed

A common trick is to have the model double-check each finding. On this model it does more harm than good:

| All 50 cases | Precision | Recall | False positives |
|---|---|---|---|
| Review only (default) | 89% (25/28) | 64% (25/39) | 3 |
| Review + verification pass | 95% (20/21) | 51% (20/39) | 1 |

The verifier removed 2 false alarms and threw away 5 findings the scorer had counted as real. Four of those were genuinely real, among them a correct XSS finding it talked itself out of ("display names are typically sanitized"); the fifth was the self-retracting finding described above. So `verify` is off by default, and the [report](evals/reports/v0.1.0-qwen3.5-4b-verify-all.md) is there for anyone who wants to check. A stronger model may well reverse this result. Run `naqid eval run --verify --model <yours>` and the report prints this same table for it.

## In CI

```yaml
# .github/workflows/naqid.yml
on: pull_request
permissions: { contents: read, pull-requests: write }
jobs:
  review:
    runs-on: ubuntu-latest          # or [self-hosted, ollama] to keep code on your machines
    steps:
      - uses: ahmedshalash114/naqid@main
        with:
          model: openai/<model>     # or ollama/<model> on a self-hosted runner
          mode: shadow              # shadow = job summary only · comment = one COMMENT review
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

Start in **shadow mode**. Reviews go to the job summary and nothing is posted on the pull request. When your own numbers say the reviewer has earned it, switch to `comment`. There is no mode that approves or merges. The full pilot plan, including how to tell whether review is even your bottleneck, is in [docs/rollout.md](docs/rollout.md). A complete workflow with both hosted and self-hosted options is in [examples/github-workflow.yml](examples/github-workflow.yml).

## Teach it your codebase

`naqid init` creates `.naqid.toml` and a sample rule in `.naqid/rules/`. Every `.md` file in that folder is given to the reviewer. Rules are plain Markdown and work best when each one is measurable: one sentence, one correct example, one incorrect example.

```markdown
## Money is never a float
Amounts use a decimal type and are rounded HALF_UP to 2 places at the boundary.
Correct:    total.setScale(2, RoundingMode.HALF_UP)
Incorrect:  double total = price * quantity;
```

Then prove the rule helps: add two or three cases that exercise it to `evals/dataset/dev.jsonl` and compare reports with and without `--rules`.

<details>
<summary><b>Configuration reference</b></summary>

All keys are optional. Precedence: defaults, then `.naqid.toml`, then environment (`NAQID_MODEL`, `NAQID_BASE_URL`), then flags.

| Key | Default | Meaning |
|---|---|---|
| `model` | best local Ollama chat model | `provider/model` |
| `base_url` | provider default | Override the endpoint |
| `api_key_env` | provider default | Name of the env var holding the key |
| `context_tokens` | `8192` | Context window to plan for; also sent to Ollama as `num_ctx` |
| `max_output_tokens` | `2000` | |
| `temperature` | `0.0` | |
| `reasoning` | `auto` | `on` / `off` for models with a thinking mode |
| `verify` | `false` | Skeptic pass per finding |
| `require_evidence` | `false` | Drop findings whose quoted code is not in the diff, even if the line number is |
| `max_findings` | `10` | |
| `min_severity` | `low` | |
| `mode` | `shadow` | `shadow` or `comment` |
| `ignore` | lockfiles, minified, vendored, images | Glob patterns never sent to the model |
| `rules` | `[".naqid/rules", "REVIEW.md"]` | Project rule files or directories |
| `sensitive_paths` | auth, billing, migrations, CI, ... | Raise the attention level |
| `cassette`, `llm_mode` | | Record / replay / export model calls |

</details>

## Where naqid fits, and where it does not

A managed reviewer such as [Claude Code Review](https://code.claude.com/docs/en/code-review) or CodeRabbit is the right choice when you want a frontier model that reads the code around a change, with nothing to operate, and your code is allowed to leave your network. Such a reviewer can catch cross-file bugs that naqid cannot see today.

naqid is for the cases those do not cover:

- **Your code may not leave the building.** Run a local model. Nothing else is involved.
- **You want to choose the model**, mix providers, or switch next quarter without changing tools.
- **You need evidence, not a demo.** A reviewer's quality on your codebase is an empirical question. naqid gives you the dataset format, the scorer and the reports to answer it, for naqid or for any other tool via `--reviewer-cmd`.
- **You want to read every line of what runs in your pipeline.** It is under 3,000 lines of dependency-free Python.

What v0.1 does not do yet: it reads the diff, not the surrounding repository; it has no GitLab or Bitbucket integration; hosted providers are tested against fakes rather than live APIs; the seed dataset is small and has not had an independent second human review. See the roadmap.

## Roadmap

- **Repository context.** Pull in the definitions and callers a diff touches, with local embeddings, so cross-file defects become visible. Measured against diff-only on the same dataset.
- **Self-consistency.** Run the review several times and keep what recurs. A cheap precision lever for small models.
- **Drop self-retracting findings**, the failure this baseline exposed.
- **Mine your history.** `naqid dataset mine` to turn merged fix commits and resolved review threads into candidate cases for a person to label.
- **Feedback loop.** A thumbs-down on a naqid comment becomes a candidate eval case.
- **Flow metrics.** `naqid flow` to measure queue age, review latency and rework from your Git host, so you know whether review is your constraint before you optimise it.
- **Public leaderboard** of models on the dataset, built from submitted reports and cassettes.
- **More hosts and formats**: GitLab, Bitbucket, Azure DevOps; a Dokimos/JUnit runner for the same dataset.
- **A bigger, human-reviewed dataset.** This is where help is most welcome.

## Open source, and built to last

naqid is licensed under [Apache-2.0](LICENSE): use it, change it, ship it inside your product. Contributions are accepted under a [CLA](CLA.md) so the project can stay coherent and sustainable, and the name is covered by a short [trademark policy](TRADEMARKS.md). How the open core and any future paid offering fit together is written down in [docs/sustainability.md](docs/sustainability.md), so nobody is surprised later.

- [Contributing](CONTRIBUTING.md): the most valuable contribution is an eval case naqid gets wrong.
- [Security](SECURITY.md): how to report a vulnerability, and what naqid does with your code.
- [Evals guide](evals/README.md) · [Rollout guide](docs/rollout.md)

## Credits

The process ideas (review as a constraint, shadow rollout, a quality bar independent of the agent) come from Ahmed Shalash's engineering playbook, which applies Eliyahu Goldratt's *The Goal* to software teams. The dataset shape follows [Dokimos](https://github.com/dokimos-dev/dokimos).
