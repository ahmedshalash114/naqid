# Rolling naqid out without becoming the bottleneck

An AI reviewer is worth having when it raises the number of correct changes
that reach production, not when it raises the number of comments. This guide
is the practical side of that idea. It follows the Theory of Constraints from
Eliyahu Goldratt's *The Goal*: improve the system's constraint, not each
station's local speed.

## First, check that review is your constraint

If development produces 20 pull requests a week and review absorbs 5, then 15
pile up. Doubling how fast code is written makes the pile grow faster. It does
not ship more.

```
Development 20 PRs/week  ->  Review 5 PRs/week  ->  Accepted 5 PRs/week
```

Before adding any tool, measure where work waits:

- age of the oldest open pull request;
- waiting time versus working time per pull request;
- how many times a change bounces back for rework;
- what blocks testing and release.

The constraint is where the queue is, not where people look busiest. If the
queue is in QA or release, a review agent will not help; spend there instead.

## The five steps, applied to review

1. **Identify.** Measure the queues above for a week.
2. **Exploit.** Get more out of the review capacity you already have: small
   changes, a clear description, tests passing before the PR is opened.
3. **Subordinate.** Set a work-in-progress limit per stage so reviewers are not
   buried. For example, at most 3 PRs waiting for human review. When that
   stage is full, the team reviews instead of opening more work.
4. **Elevate.** Add capacity: training, delegation, and an assistant reviewer.
   This is where naqid fits.
5. **Repeat.** Measure again. The constraint may have moved to testing or release.

## Who does what

| Stage | Responsibility |
|---|---|
| Before opening the PR | Developer: requirement, unit tests, a description of the decision and the limits of the change |
| CI | Build, lint, tests, formatting, approved security scanners. An LLM does not replace these. |
| naqid | Reads the diff, the requirement and the project rules it is allowed to see. Reports evidenced findings and suggested fixes. Read-only. |
| Peer or lead | Checks accuracy, reviews the design decision and sensitive changes. Never merges because the agent said OK. |
| QA and release | Verifies acceptance cases and side effects, watches defects after release. |

The lead owns the quality bar, decides which risk level needs a human, and
sets the work-in-progress limits. naqid takes the repetitive load. It does not
replace engineering judgement, which is why it has no approve or merge action
and why every review ends with an attention level for the human reviewer
instead of a verdict.

## A four-week pilot

**Week 1: measure.** Record waiting time and review queue length. Collect the
cases you are allowed to use for evaluation.

**Week 2: build the bar.** Write your rubric (start from
[`evals/rubric`](../evals/rubric/review_rules.md)), have people review the
dataset, and run a fixed baseline:

```bash
naqid eval run --split dev --model <your-model> --label baseline
```

**Week 3: shadow mode.** Compare models and prompt versions on the same cases.
In CI, run with `mode = "shadow"`: reviews land in the job summary and nothing
is posted. Nothing is blocked and nothing is merged automatically.

```bash
naqid eval compare evals/reports/baseline.json evals/reports/candidate.json
```

**Week 4: assistant reviewer.** Switch to `mode = "comment"`. Humans still
review every change. Watch review time, escaped defects and rework. If quality
drops, go back to the previous version. A report per version makes that a
one-line decision:

```bash
naqid eval run --split test --model <your-model> --min-precision 0.8 --max-false-alarm 0.1
```

## What to measure

| Metric | Definition |
|---|---|
| Precision | TP / (TP + FP) |
| Recall | TP / (TP + FN) |
| False positives | Wrong findings per PR, and the share of clean changes that got a wrong comment |
| Review latency | Review time and waiting time, median and P90 |
| First-pass acceptance | Share of changes accepted at first review with no rework |
| Cost per accepted PR | (model + infrastructure + human review + rework) / accepted PRs |

Show every metric by severity and by language. An average must not hide weak
performance on the cases that matter. Token count alone says nothing about
success.

naqid's eval harness reports the first three plus latency and tokens. First-pass
acceptance and cost per accepted PR come from your own delivery data.

## The decision

Investing in a review agent pays off if throughput rises and quality does not
fall. If the constraint moves to QA, send the next investment to QA. Measure
the system, not the individuals.
