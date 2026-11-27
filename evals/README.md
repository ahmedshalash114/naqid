# naqid evals

The quality bar for AI code review, kept separate from the reviewer it measures.

```
evals/
├── rubric/
│   ├── review_rules.md     what counts as a valid finding
│   └── severity.toml       impact levels
├── dataset/
│   ├── dev.jsonl           35 cases for tuning
│   ├── test.jsonl          15 held-out cases, frozen by test.lock
│   ├── test.lock           hash of the held-out split
│   └── fixtures/           one unified diff per case
└── reports/                versioned results, plus cassettes to replay them
```

The harness lives in `src/naqid/evals/`. Its only link to a reviewer is the
`ReviewerAdapter` interface, so the same cases and scoring can judge another
model, another prompt version, or a different tool entirely.

## Case format

One JSON object per line, in the [Dokimos](https://github.com/dokimos-dev/dokimos)
dataset shape, so the same files load in a Java/JUnit runner:

```json
{
  "inputs": {
    "requirement": "Round the invoice total to 2 decimal places using HALF_UP.",
    "diff_ref": "fixtures/java-rounding-001.diff"
  },
  "expectedOutputs": {
    "findings": [{
      "file": "InvoiceCalculator.java",
      "anchor": "RoundingMode.HALF_EVEN",
      "category": "business_correctness",
      "severity": "medium",
      "note": "Rounds with HALF_EVEN although the requirement says HALF_UP.",
      "impact": "Invoice totals ending in exactly half a cent can differ by one cent.",
      "keywords": ["half.?even", "half.?up", "rounding mode", "banker"]
    }]
  },
  "metadata": {
    "id": "java-rounding-001", "language": "java", "split": "dev",
    "group": "invoice-rounding", "source": "synthetic"
  }
}
```

| Field | Purpose |
|---|---|
| `inputs` | Everything the reviewer is allowed to see. Nothing else is sent. |
| `expectedOutputs.findings` | Gold labels, for the scorer only. Empty list for a clean change. |
| `anchor` | Text of the line a careful reviewer would point at. Line numbers are derived from it, so fixtures can be edited without renumbering labels. |
| `alt_anchors` | Other lines that are equally fair to cite for the same defect. |
| `keywords` | Regex patterns. A finding must match one to count as the *same* defect, not just the same line. |
| `optional` | A fair secondary observation. Not rewarded, not punished. |
| `metadata.group` | The feature or PR a case comes from. A group never spans both splits. |

## Commands

```bash
naqid eval validate                         # schema, anchors, leakage, lock
naqid eval run --model ollama/qwen3.5:4b    # dev split by default
naqid eval run --split test --model ...     # the held-out split, when you are done tuning
naqid eval compare reports/a.json reports/b.json
naqid eval lock                             # re-freeze the test split after a deliberate change
```

Re-score a published run without a model:

```bash
naqid eval run --split all --model ollama/qwen3.5:4b --reasoning off \
  --cassette evals/reports/cassettes/qwen3.5-4b.jsonl --llm-mode replay
```

Benchmark any other reviewer. The command gets `{"requirement", "diff"}` on
stdin and prints `{"findings": [{"file", "line", "title", ...}]}`:

```bash
naqid eval run --reviewer-cmd "python my_reviewer.py"
```

## Adding a case

1. Put the diff in `dataset/fixtures/<id>.diff`. Use the PR's own language; do
   not translate code to another language.
2. Add one line to `dev.jsonl`. Add to `test.jsonl` only in a deliberate batch,
   then run `naqid eval lock` and say so in the pull request.
3. Give it a `group`. Cases cut from the same PR or feature share a group and
   must stay in one split.
4. Run `naqid eval validate`.

Rules for labels are in [`rubric/review_rules.md`](rubric/review_rules.md).
The short version: a person decides, a model never edits gold answers, and a
clean case needs a person to have read it and found nothing.

### Using your own closed pull requests

Only use repositories you are allowed to use. Keep the requirement and the
code as it was *before* the fix, with the original revision id. Record the
valid findings after a person has verified them. Never give the reviewer the
final fix or the review comments that contain the answer. Remove secrets,
personal data and customer information. If company code may not leave the
building, use a local model or synthetic cases.

## Status of the seed dataset

The 50 seed cases are synthetic and were built defect-first: each defect was
written into the diff deliberately, so the label is known by construction, and
each clean case is a behaviour-preserving change. They have **not** yet had an
independent second human review, which the rubric asks for. `metadata.label_status`
records this as `author-constructed`. Treat results as a sound relative
comparison between models and configurations, and replace or extend the set
with reviewed cases from your own codebase before making a rollout decision.
