"""Command-line interface."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

from . import __version__
from .config import Config, find_config, load_config, load_rules
from .llm import PROVIDERS, LLMError, PendingLLMRequest, detect_local_model, make_client, ollama_base
from .schema import SEVERITY_RANK

EXIT_OK, EXIT_FINDINGS, EXIT_ERROR = 0, 1, 2


def _err(msg: str) -> None:
    sys.stderr.write(msg.rstrip() + "\n")


def _add_model_flags(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("model")
    g.add_argument("--model", help="provider/model, e.g. ollama/qwen2.5-coder:7b, openai/<model>, anthropic/<model>")
    g.add_argument("--base-url", dest="base_url", help="override the provider endpoint")
    g.add_argument("--api-key-env", dest="api_key_env", help="name of the environment variable holding the API key")
    g.add_argument("--context-tokens", dest="context_tokens", type=int, help="context window to plan for (default 8192)")
    g.add_argument("--max-output-tokens", dest="max_output_tokens", type=int)
    g.add_argument("--temperature", type=float)
    g.add_argument("--reasoning", choices=["auto", "on", "off"], help="thinking mode, for models that have one")
    g.add_argument("--verify", dest="verify", action="store_true", default=None, help="run the skeptic pass on each finding")
    g.add_argument("--no-verify", dest="verify", action="store_false")
    g.add_argument("--require-evidence", dest="require_evidence", action="store_true", default=None,
                   help="drop findings whose quoted code is not in the diff")
    g.add_argument("--cassette", help="record/replay file for model calls")
    g.add_argument("--llm-mode", dest="llm_mode", choices=["live", "record", "replay", "export"])
    g.add_argument("--config", help="path to .naqid.toml (default: nearest one above the current directory)")


def _config_from(args: argparse.Namespace) -> Config:
    keys = ("model", "base_url", "api_key_env", "context_tokens", "max_output_tokens", "temperature",
            "reasoning", "verify", "require_evidence", "cassette", "llm_mode", "max_findings", "min_severity", "mode")
    overrides = {k: getattr(args, k, None) for k in keys}
    return load_config(getattr(args, "config", None), overrides)


def _read_text_arg(value: Optional[str]) -> str:
    if not value:
        return ""
    if value.startswith("@"):
        with open(value[1:], "r", encoding="utf-8") as fh:
            return fh.read()
    return value


# --- review ---------------------------------------------------------------------

def cmd_review(args: argparse.Namespace) -> int:
    from . import gitutil
    from .render import RENDERERS, render_markdown, render_text
    from .reviewer import Reviewer

    cfg = _config_from(args)
    requirement = _read_text_arg(args.requirement)
    pr = None
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if args.pr:
        from . import github
        owner, repo, number = github.parse_pr(args.pr)
        pr = (owner, repo, number, github.fetch_pr(owner, repo, number, token))
        diff_text = pr[3]["diff"]
        if not requirement:
            requirement = (pr[3]["title"] + "\n\n" + pr[3]["body"]).strip()
    elif args.diff:
        diff_text = sys.stdin.read() if args.diff == "-" else open(args.diff, "r", encoding="utf-8").read()
    elif not sys.stdin.isatty() and not args.base and not args.staged and not args.worktree:
        diff_text = sys.stdin.read()
    else:
        try:
            if args.staged:
                diff_text = gitutil.diff_staged()
            elif args.worktree:
                diff_text = gitutil.diff_worktree()
            else:
                diff_text = gitutil.diff_range(args.base, args.head)
                if not requirement:
                    requirement = gitutil.last_commit_message()
        except gitutil.GitError as e:
            _err("naqid: %s" % e)
            return EXIT_ERROR
    if not diff_text.strip():
        _err("naqid: the diff is empty, nothing to review")
        return EXIT_OK

    rules = load_rules(cfg.rules) if not args.no_rules else ""
    client = make_client(cfg)
    result = Reviewer(client, cfg).review(diff_text, requirement=requirement, rules=rules,
                                          context=_read_text_arg(args.context))
    fmt = args.format
    text = render_text(result, color=sys.stdout.isatty() and not args.output) if fmt == "text" else RENDERERS[fmt](result)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:  # inside GitHub Actions: always leave the review in the job summary
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(render_markdown(result) + "\n")
    if args.post:
        if pr is None:
            _err("naqid: --post needs --pr")
            return EXIT_ERROR
        if cfg.mode != "comment":
            _err("naqid: shadow mode, nothing posted to the pull request (set mode = \"comment\" to post)")
        elif not token:
            _err("naqid: --post needs GITHUB_TOKEN")
            return EXIT_ERROR
        else:
            from . import github
            github.post_review(pr[0], pr[1], pr[2], token, result, pr[3]["head_sha"])
            _err("naqid: posted a comment review with %d finding(s)" % len(result.findings))
    if args.fail_on:
        floor = SEVERITY_RANK[args.fail_on]
        if any(SEVERITY_RANK[f.severity] >= floor for f in result.findings):
            return EXIT_FINDINGS
    return EXIT_OK


# --- eval -----------------------------------------------------------------------

def cmd_eval_run(args: argparse.Namespace) -> int:
    from .evals.adapters import CommandAdapter, NaqidAdapter
    from .evals.dataset import check_lock, load_dataset, validate
    from .evals.report import check_gates, headline
    from .evals.runner import make_judge, run_eval, save_report

    cases = load_dataset(args.dataset, args.split)
    problems = validate(load_dataset(args.dataset, "all"))
    if problems:
        _err("naqid: the dataset has %d problem(s); run `naqid eval validate`" % len(problems))
        return EXIT_ERROR
    if args.split in ("test", "all"):
        lock_problem = check_lock(args.dataset)
        if lock_problem and not args.allow_unlocked:
            _err("naqid: " + lock_problem)
            return EXIT_ERROR
    if args.ids:
        wanted = set(args.ids.split(","))
        cases = [c for c in cases if c.id in wanted]
    if args.limit:
        cases = cases[:args.limit]
    cfg = _config_from(args)
    if args.reviewer_cmd:
        adapter = CommandAdapter(args.reviewer_cmd)
    else:
        adapter = NaqidAdapter(make_client(cfg), cfg, rules=load_rules([args.rules]) if args.rules else "")
    judge = None
    if args.judge_model:
        jcfg = load_config(getattr(args, "config", None), {"model": args.judge_model, "cassette": cfg.cassette,
                                                             "llm_mode": cfg.llm_mode})
        judge = make_judge(make_client(jcfg))
    _err("naqid eval: %d case(s) from %s [%s] with %s" % (len(cases), args.dataset, args.split, adapter.name))
    report = run_eval(cases, adapter, dataset_root=args.dataset, label=args.label or "", tolerance=args.tolerance,
                      judge=judge, progress=_err)
    s = report["summary"]
    if s["pending"]:
        _err("\n%d case(s) are waiting for model responses. Run the exported requests, import the answers "
             "with `naqid cassette import`, then run this command again." % s["pending"])
        return EXIT_OK
    base = save_report(report, args.out, args.name or "")
    print("")
    for key, value in headline(s):
        print("%-34s %s" % (key, value))
    print("\nReport: %s.md" % base)
    failed = check_gates(s, args.min_precision, args.min_recall, args.max_false_alarm)
    gated = any(v is not None for v in (args.min_precision, args.min_recall, args.max_false_alarm))
    if gated and failed:
        for f in failed:
            _err("GATE FAILED: " + f)
        return EXIT_FINDINGS
    return EXIT_OK


def cmd_eval_compare(args: argparse.Namespace) -> int:
    from .evals.report import compare
    with open(args.a, "r", encoding="utf-8") as fa, open(args.b, "r", encoding="utf-8") as fb:
        print(compare(json.load(fa), json.load(fb)))
    return EXIT_OK


def cmd_eval_validate(args: argparse.Namespace) -> int:
    from .evals.dataset import check_lock, load_dataset, validate
    cases = load_dataset(args.dataset, "all")
    problems = validate(cases)
    lock_problem = check_lock(args.dataset)
    if lock_problem:
        problems.append(lock_problem)
    dev = [c for c in cases if c.split == "dev"]
    test = [c for c in cases if c.split == "test"]
    print("%d cases: %d dev, %d test, %d clean, %d expected findings, %d languages" % (
        len(cases), len(dev), len(test), sum(1 for c in cases if c.clean),
        sum(len([e for e in c.expected if not e.optional]) for c in cases), len({c.language for c in cases})))
    for p in problems:
        print("PROBLEM: " + p)
    if not problems:
        print("Dataset is valid and the held-out split matches its lock.")
    return EXIT_ERROR if problems else EXIT_OK


def cmd_eval_lock(args: argparse.Namespace) -> int:
    from .evals.dataset import write_lock
    print("test split frozen: sha256 %s" % write_lock(args.dataset))
    return EXIT_OK


# --- helpers --------------------------------------------------------------------

def cmd_cassette_import(args: argparse.Namespace) -> int:
    from .llm.cassette import import_responses
    cfg = _config_from(args)
    cfg.cassette, cfg.llm_mode = args.cassette_file, "replay"  # offline: never needs an API key
    client = make_client(cfg)
    n = import_responses(args.cassette_file, args.responses, getattr(client, "inner", client))
    print("imported %d response(s) into %s" % (n, args.cassette_file))
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    from .jsonx import extract_json
    from .llm.ollama import list_models
    cfg = _config_from(args)
    print("naqid %s · Python %s" % (__version__, sys.version.split()[0]))
    print("config file: %s" % (find_config() or "none (defaults)"))
    try:
        models = list_models(ollama_base(cfg.base_url if cfg.model.startswith("ollama/") else ""), timeout=3)
        names = ", ".join(str(m.get("name")) for m in models) or "none pulled"
        print("ollama: running · models: %s" % names)
    except LLMError:
        print("ollama: not reachable at %s" % ollama_base())
    spec = cfg.model or detect_local_model(cfg.base_url)
    if not spec:
        print("model: none configured and no local chat model found")
        print("  -> pass --model provider/model (providers: %s)" % ", ".join(sorted(PROVIDERS)))
        return EXIT_ERROR
    cfg.model = spec
    print("model: %s%s" % (spec, "" if _config_from(args).model else "  (auto-detected)"))
    try:
        client = make_client(cfg)
        resp = client.chat(
            [{"role": "system", "content": "Reply with JSON only."},
             {"role": "user", "content": 'Return {"ok": true, "answer": 4} if 2 + 2 = 4.'}],
            {"type": "object", "properties": {"ok": {"type": "boolean"}, "answer": {"type": "integer"}},
             "required": ["ok", "answer"]})
        obj = extract_json(resp.text)
        print("probe: model answered in %.1fs with valid JSON %s" % (resp.latency_s, json.dumps(obj)))
    except (LLMError, ValueError) as e:
        print("probe: FAILED: %s" % e)
        return EXIT_ERROR
    print("ready. Try: git diff main... | naqid review")
    return EXIT_OK


INIT_CONFIG = '''# naqid configuration. Every key is optional.

# provider/model. Leave empty to use the best chat model in your local Ollama.
# model = "ollama/qwen2.5-coder:7b"
# model = "openai/<model>"        # needs OPENAI_API_KEY
# model = "anthropic/<model>"     # needs ANTHROPIC_API_KEY

context_tokens = 8192     # context window to plan for; raise it for large PRs if your model allows
verify = false            # second "skeptic" pass per finding. Measure before enabling: naqid eval run --verify
require_evidence = false  # drop findings whose quoted code is not found in the diff
max_findings = 10
min_severity = "low"      # low | medium | high

# shadow: review but never write to the pull request (start here).
# comment: post one COMMENT review. naqid never approves, blocks or merges.
mode = "shadow"

# Project rules are plain Markdown. Give each rule a right and a wrong example.
rules = [".naqid/rules", "REVIEW.md"]

# Changes under these paths raise the attention level for the human reviewer.
# sensitive_paths = ["*billing*", "*auth*", "*.sql"]
'''

INIT_RULE = '''# Example project rule

Rules tell naqid what counts as a defect in *this* codebase. Keep each rule
measurable: one sentence, one correct example, one incorrect example.

## Money is never a float

Amounts use a decimal type and are rounded HALF_UP to 2 places at the boundary.

Correct:

    total.setScale(2, RoundingMode.HALF_UP)

Incorrect:

    double total = price * quantity;
'''


def cmd_init(args: argparse.Namespace) -> int:
    created = []
    # The example rule is written as .sample so it is not applied until you rename it.
    targets = [(".naqid.toml", INIT_CONFIG), (os.path.join(".naqid", "rules", "example.md.sample"), INIT_RULE)]
    for path, content in targets:
        if os.path.exists(path):
            _err("exists, left alone: %s" % path)
            continue
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        created.append(path)
    for path in created:
        print("created %s" % path)
    print("Rules in .naqid/rules/*.md are given to the reviewer. Edit the sample and rename it to .md to use it.")
    print("Next: `naqid doctor`, then `naqid review`.")
    return EXIT_OK


# --- parser ---------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="naqid", description="Eval-first, model-agnostic AI code review.")
    p.add_argument("--version", action="version", version="naqid " + __version__)
    sub = p.add_subparsers(dest="command")

    r = sub.add_parser("review", help="review a diff, a git range or a GitHub pull request")
    src = r.add_argument_group("what to review (default: git diff <base>...HEAD, or a diff on stdin)")
    src.add_argument("--base", help="base ref (default: origin/main, origin/master, main or master)")
    src.add_argument("--head", default="HEAD")
    src.add_argument("--staged", action="store_true", help="review staged changes")
    src.add_argument("--worktree", action="store_true", help="review uncommitted changes")
    src.add_argument("--diff", help="path to a diff file, or - for stdin")
    src.add_argument("--pr", help="GitHub pull request URL or owner/repo#number")
    r.add_argument("--requirement", help="what the change is supposed to do (text, or @file)")
    r.add_argument("--context", help="extra context for the reviewer (text, or @file)")
    r.add_argument("--no-rules", action="store_true", help="ignore project rule files")
    r.add_argument("--format", choices=["text", "md", "json", "sarif", "github"], default="text")
    r.add_argument("--output", "-o", help="write the review to a file")
    r.add_argument("--max-findings", dest="max_findings", type=int)
    r.add_argument("--min-severity", dest="min_severity", choices=["low", "medium", "high"])
    r.add_argument("--fail-on", dest="fail_on", choices=["low", "medium", "high"],
                   help="exit 1 if a finding at or above this severity is reported")
    r.add_argument("--post", action="store_true", help="post the review to the PR (only when mode = comment)")
    r.add_argument("--mode", choices=["shadow", "comment"])
    _add_model_flags(r)
    r.set_defaults(func=cmd_review)

    e = sub.add_parser("eval", help="measure a reviewer against the dataset")
    esub = e.add_subparsers(dest="eval_command")
    er = esub.add_parser("run", help="run the dataset and write a report")
    er.add_argument("--dataset", default=os.path.join("evals", "dataset"))
    er.add_argument("--split", choices=["dev", "test", "all"], default="dev",
                    help="dev for tuning (default); test is the frozen held-out split")
    er.add_argument("--out", default=os.path.join("evals", "reports"))
    er.add_argument("--name", help="report file name (without extension)")
    er.add_argument("--label", help="label shown in the report")
    er.add_argument("--ids", help="comma-separated case ids")
    er.add_argument("--limit", type=int)
    er.add_argument("--tolerance", type=int, default=3, help="line tolerance for location matching")
    er.add_argument("--rules", help="project rules file or directory to give the reviewer")
    er.add_argument("--reviewer-cmd", dest="reviewer_cmd", help="benchmark an external reviewer command instead of naqid")
    er.add_argument("--judge-model", dest="judge_model", help="provider/model for the optional LLM judge")
    er.add_argument("--allow-unlocked", action="store_true", help="run the test split even if it changed since frozen")
    er.add_argument("--min-precision", type=float)
    er.add_argument("--min-recall", type=float)
    er.add_argument("--max-false-alarm", type=float)
    _add_model_flags(er)
    er.set_defaults(func=cmd_eval_run)
    ec = esub.add_parser("compare", help="compare two report JSON files")
    ec.add_argument("a")
    ec.add_argument("b")
    ec.set_defaults(func=cmd_eval_compare)
    ev = esub.add_parser("validate", help="check the dataset and the held-out lock")
    ev.add_argument("--dataset", default=os.path.join("evals", "dataset"))
    ev.set_defaults(func=cmd_eval_validate)
    el = esub.add_parser("lock", help="freeze the held-out test split")
    el.add_argument("--dataset", default=os.path.join("evals", "dataset"))
    el.set_defaults(func=cmd_eval_lock)

    c = sub.add_parser("cassette", help="work with recorded model calls")
    csub = c.add_subparsers(dest="cassette_command")
    ci = csub.add_parser("import", help="import externally-run responses into a cassette")
    ci.add_argument("cassette_file")
    ci.add_argument("responses")
    _add_model_flags(ci)
    ci.set_defaults(func=cmd_cassette_import)

    d = sub.add_parser("doctor", help="check the setup and probe the model")
    _add_model_flags(d)
    d.set_defaults(func=cmd_doctor)

    i = sub.add_parser("init", help="create .naqid.toml and a sample rule")
    i.set_defaults(func=cmd_init)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_ERROR
    try:
        return int(args.func(args))
    except PendingLLMRequest as e:
        _err("naqid: %s" % e)
        return EXIT_OK
    except (LLMError, FileNotFoundError, ValueError) as e:
        _err("naqid: %s" % e)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return 130
