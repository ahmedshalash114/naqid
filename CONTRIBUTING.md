# Contributing to naqid

Thanks for helping. The most valuable contribution is usually not code: it is
an **eval case** that naqid (or any reviewer) gets wrong.

## Ways to contribute

| Contribution | Where | Notes |
|---|---|---|
| A new eval case | `evals/dataset/` | See [evals/README.md](evals/README.md#adding-a-case). Real bugs you have seen in review are ideal, once anonymised. |
| A missed defect or a false alarm | GitHub issue | Attach the diff and what you expected. It will become a case. |
| A provider or runtime | `src/naqid/llm/` | Most servers already work through `compatible/<model>` and `--base-url`. |
| A prompt change | `src/naqid/prompts.py` | Must come with before/after eval reports. See below. |
| An output format or integration | `src/naqid/render.py`, `github.py` | |

## Ground rules

1. **No prompt or pipeline change without numbers.** Run the dev split before
   and after, and paste `naqid eval compare` into the pull request. A change
   that raises recall by flooding clean changes with comments is a regression.
2. **Tune on dev, report on test.** Never look at test-split failures to
   decide what to change. If you edit the test split, re-freeze it with
   `naqid eval lock` and say why; older reports stop being comparable.
3. **No runtime dependencies.** naqid installs anywhere Python 3.9+ does. Use
   the standard library.
4. **The reviewer stays read-only.** No auto-approve, no auto-merge, no
   request-changes. The merge decision belongs to a person.
5. **Keep the two halves apart.** `src/naqid/evals/` must not import reviewer
   internals except through `adapters.py`, and expected outputs must never
   reach a prompt. A test enforces the second rule.

## Development

```bash
git clone https://github.com/ahmedshalash114/naqid && cd naqid
pip install -e .
python -m unittest discover -s tests     # no network, no model needed
naqid eval validate
```

The tests replay scripted model replies, so they run in seconds without a
model. To check a change against a real model, run the dev split:

```bash
naqid eval run --model ollama/<your-model> --label my-change
```

## Contributor License Agreement

Before a pull request can be merged you need to agree to the
[Contributor License Agreement](CLA.md). You keep the copyright in your work.
You confirm you have the right to contribute it and grant the project a
licence to use and relicense it. This is what allows the project to stay
Apache-2.0 for everyone while keeping the option of a sustainable commercial
offering around it.

To agree, add this line to your pull request description:

> I have read the naqid CLA and I agree to it.

## Reporting security issues

Do not open a public issue. See [SECURITY.md](SECURITY.md).
