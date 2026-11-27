import json
import os
import shutil
import tempfile
import unittest

from helpers import DATASET, ScriptedClient

from naqid.config import Config
from naqid.evals.adapters import NaqidAdapter, ReviewerAdapter
from naqid.evals.dataset import Expected, anchor_lines, check_lock, load_dataset, validate
from naqid.evals.matcher import match_case
from naqid.evals.metrics import aggregate, percentile, prf, wilson
from naqid.evals.report import check_gates, compare, to_markdown
from naqid.evals.runner import run_eval
from naqid.schema import Finding


def pred(file, line, title, evidence="", severity="medium", category="business_correctness"):
    return Finding(file=file, line=line, severity=severity, category=category, title=title, evidence=evidence)


class OracleAdapter(ReviewerAdapter):
    """Reads the gold labels (tests only!) to produce a perfect or a noisy reviewer."""
    name = "oracle"

    def __init__(self, cases, noise=False):
        self.by_diff = {c.diff: c for c in cases}
        self.noise = noise

    def review(self, requirement, diff):
        case = self.by_diff[diff]
        files = case.files()
        out = []
        for e in case.expected:
            if e.optional:
                continue
            p = pred(e.file, anchor_lines(e, files, primary_only=True)[0], e.note, severity=e.severity,
                     category=e.category)
            p.impact = e.impact
            out.append(p)
        if self.noise:
            f = files[0]
            out.append(pred(f.path, sorted(f.new_lines())[0], "Variable naming could be clearer"))
        return {"findings": out, "rejected": [], "stats": {"latency_s": 1.0, "llm_calls": 1}}


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.cases = load_dataset(DATASET, "all")

    def test_shipped_dataset_is_valid_balanced_and_frozen(self):
        self.assertEqual(validate(self.cases), [])
        self.assertIsNone(check_lock(DATASET))
        dev = [c for c in self.cases if c.split == "dev"]
        test = [c for c in self.cases if c.split == "test"]
        self.assertEqual((len(dev), len(test)), (35, 15))
        self.assertGreaterEqual(sum(1 for c in self.cases if c.clean), 10)
        self.assertFalse({c.group for c in dev} & {c.group for c in test}, "a group leaks across splits")

    def test_editing_the_test_split_breaks_the_lock(self):
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, "dataset")
            shutil.copytree(DATASET, root)
            with open(os.path.join(root, "test.jsonl"), "a") as fh:
                fh.write("\n")
            self.assertIn("changed since it was frozen", check_lock(root))

    def test_validation_catches_broken_cases(self):
        case = self.cases[0]
        case.expected[0].anchor = "this text is not in the diff"
        case.expected[0].severity = "catastrophic"
        problems = validate([case])
        self.assertTrue(any("anchor" in p for p in problems))
        self.assertTrue(any("severity" in p for p in problems))


class MatcherTests(unittest.TestCase):
    def setUp(self):
        cases = {c.id: c for c in load_dataset(DATASET, "dev")}
        self.case = cases["java-rounding-001"]
        self.files = self.case.files()
        self.line = anchor_lines(self.case.expected[0], self.files)[0]
        self.path = self.files[0].path

    def test_true_positive_within_tolerance(self):
        s = match_case(self.case.expected, [pred(self.path, self.line + 2, "Uses HALF_EVEN instead of HALF_UP")], self.files)
        self.assertEqual((len(s.tp), s.fp, s.fn), (1, [], []))

    def test_right_place_wrong_claim_is_a_near_miss(self):
        s = match_case(self.case.expected, [pred(self.path, self.line, "Method name is unclear")], self.files)
        self.assertEqual((s.tp, s.fp, s.fn, s.near_misses), ([], [0], [0], [(0, 0)]))

    def test_wrong_place_is_a_false_positive(self):
        s = match_case(self.case.expected, [pred(self.path, self.line - 9, "HALF_EVEN rounding")], self.files)
        self.assertEqual((s.tp, s.fp, s.fn), ([], [0], [0]))

    def test_evidence_quote_locates_a_finding_with_a_bad_line(self):
        p = pred(self.path, 1, "Banker's rounding used", evidence="value.setScale(2, RoundingMode.HALF_EVEN)")
        self.assertEqual(len(match_case(self.case.expected, [p], self.files).tp), 1)

    def test_duplicate_reports_count_once(self):
        preds = [pred(self.path, self.line, "HALF_EVEN used"), pred(self.path, self.line + 1, "Wrong rounding mode")]
        s = match_case(self.case.expected, preds, self.files)
        self.assertEqual((len(s.tp), s.fp, len(s.duplicates)), (1, [], 1))

    def test_optional_findings_neither_reward_nor_punish(self):
        exp = [Expected(self.path, "RoundingMode.HALF_EVEN", "error_handling", "low", "nice to have",
                        keywords=["half"], optional=True)]
        hit = match_case(exp, [pred(self.path, self.line, "HALF_EVEN")], self.files)
        self.assertEqual((hit.tp, hit.fp, hit.fn, hit.optional_hits), ([], [], [], [0]))
        self.assertEqual(match_case(exp, [], self.files).fn, [])

    def test_judge_can_rescue_a_reworded_finding_and_is_logged(self):
        p = pred(self.path, self.line, "Totals ending in 5 go to the nearest even digit")
        self.assertEqual(match_case(self.case.expected, [p], self.files).tp, [])
        s = match_case(self.case.expected, [p], self.files, judge=lambda e, f: (True, "same defect"))
        self.assertEqual(len(s.tp), 1)
        self.assertEqual(s.judge_log[0]["same"], True)


class MetricsTests(unittest.TestCase):
    def test_playbook_example(self):
        # 18 correct findings, 6 wrong, 2 missed -> 75% precision, 90% recall
        m = prf(18, 6, 2)
        self.assertEqual((m["precision"]["value"], m["recall"]["value"]), (0.75, 0.9))

    def test_wilson_interval_and_percentiles(self):
        lo, hi = wilson(9, 10)
        self.assertTrue(0.55 < lo < 0.62 and 0.97 < hi < 0.99)
        self.assertEqual(wilson(0, 0), (0.0, 1.0))
        self.assertEqual(percentile([1, 2, 3, 4, 5], 50), 3)
        self.assertAlmostEqual(percentile([1, 2, 3, 4, 5], 90), 4.6)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.cases = load_dataset(DATASET, "all")

    def test_perfect_reviewer_scores_perfectly(self):
        report = run_eval(self.cases, OracleAdapter(self.cases), dataset_root=DATASET)
        s = report["summary"]
        self.assertEqual((s["overall"]["precision"]["value"], s["overall"]["recall"]["value"]), (1.0, 1.0))
        self.assertEqual(s["clean_cases"]["with_false_alarm"], 0)
        self.assertEqual(s["overall"]["tp"], 39)
        self.assertEqual(check_gates(s, 0.9, 0.9, 0.1), [])

    def test_noisy_reviewer_is_penalised_and_gates_fail(self):
        report = run_eval(self.cases, OracleAdapter(self.cases, noise=True), dataset_root=DATASET)
        s = report["summary"]
        self.assertEqual(s["overall"]["fp"], 50)
        self.assertEqual(s["clean_cases"]["false_alarm_rate"]["value"], 1.0)
        self.assertEqual(s["overall"]["recall"]["value"], 1.0)
        self.assertTrue(check_gates(s, min_precision=0.6))
        md = to_markdown(report)
        self.assertIn("## False positives", md)
        self.assertIn("By language", md)

    def test_silent_reviewer_and_report_comparison(self):
        class Silent(ReviewerAdapter):
            name = "silent"
            def review(self, requirement, diff):
                return {"findings": [], "rejected": [], "stats": {}}
        quiet = run_eval(self.cases, Silent(), dataset_root=DATASET, label="silent")
        good = run_eval(self.cases, OracleAdapter(self.cases), dataset_root=DATASET, label="oracle")
        self.assertEqual(quiet["summary"]["overall"]["recall"]["value"], 0.0)
        self.assertIsNone(quiet["summary"]["overall"]["precision"]["value"])
        text = compare(quiet, good)
        self.assertIn("did better on 38", text)

    def test_reviewer_never_sees_expected_outputs(self):
        client = ScriptedClient([])
        adapter = NaqidAdapter(client, Config())
        report = run_eval(self.cases, adapter, dataset_root=DATASET)
        self.assertEqual(report["summary"]["errors"], 0)
        prompts = "\n".join(m["content"] for call in client.calls for m in call["messages"])
        for case in self.cases:
            for e in case.expected:
                self.assertNotIn(e.note, prompts, "gold label leaked into a prompt for %s" % case.id)
                self.assertNotIn(e.impact, prompts)

    def test_one_crashing_case_does_not_hide_the_rest(self):
        class Flaky(OracleAdapter):
            def review(self, requirement, diff):
                if "InvoiceCalculator" in diff:
                    raise RuntimeError("model server went away")
                return super().review(requirement, diff)
        s = run_eval(self.cases, Flaky(self.cases), dataset_root=DATASET)["summary"]
        self.assertEqual((s["errors"], s["scored"]), (1, 49))
        self.assertTrue(check_gates(s))


class AdapterAndJudgeTests(unittest.TestCase):
    def test_any_external_reviewer_can_be_scored_through_a_command(self):
        import sys
        import tempfile
        from naqid.evals.adapters import CommandAdapter
        script = ("import json, sys\n"
                  "case = json.load(sys.stdin)\n"
                  "assert set(case) == {'requirement', 'diff'}\n"
                  "hit = 'HALF_EVEN' in case['diff']\n"
                  "print(json.dumps({'findings': [{'file': 'InvoiceCalculator.java', 'line': 50, "
                  "'title': 'HALF_EVEN used instead of HALF_UP'}] if hit else []}))\n")
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
            fh.write(script)
        try:
            cases = [c for c in load_dataset(DATASET, "dev") if c.id in ("java-rounding-001", "java-clean-extract-010")]
            report = run_eval(cases, CommandAdapter("%s %s" % (sys.executable, fh.name)), dataset_root=DATASET)
        finally:
            os.unlink(fh.name)
        self.assertEqual((report["summary"]["overall"]["tp"], report["summary"]["overall"]["fp"]), (1, 0))
        self.assertEqual(report["summary"]["errors"], 0)

    def test_llm_judge_prompt_and_verdict(self):
        from naqid.evals.runner import make_judge
        client = ScriptedClient([{"reason": "both are about the rounding mode", "same_defect": True}, "garbage"])
        judge = make_judge(client)
        exp = Expected("a.java", "x", "business_correctness", "medium", "Rounds with HALF_EVEN", impact="off by a cent")
        same, reason = judge(exp, pred("a.java", 1, "Uses banker's rounding"))
        self.assertTrue(same)
        self.assertIn("Rounds with HALF_EVEN", client.calls[0]["messages"][1]["content"])
        self.assertEqual(judge(exp, pred("a.java", 1, "x"))[0], False)  # unreadable judge output never grants a match


class PublishedBaselineTests(unittest.TestCase):
    """The numbers in the README must be reproducible from the committed cassette."""

    REPORTS = os.path.join(os.path.dirname(DATASET), "reports")

    def replay(self, split, verify):
        from naqid.llm import make_client
        cfg = Config(model="ollama/qwen3.5:4b", reasoning="off", verify=verify, llm_mode="replay",
                     cassette=os.path.join(self.REPORTS, "cassettes", "qwen3.5-4b.jsonl"))
        cases = load_dataset(DATASET, split)
        return run_eval(cases, NaqidAdapter(make_client(cfg), cfg), dataset_root=DATASET)

    def published(self, name):
        with open(os.path.join(self.REPORTS, name)) as fh:
            return json.load(fh)

    def assert_same_scores(self, got, want):
        self.assertEqual(got["summary"]["pending"], 0, "the cassette no longer covers every request")
        self.assertEqual({c["id"]: (c["tp"], c["fp"], c["fn"]) for c in got["cases"]},
                         {c["id"]: (c["tp"], c["fp"], c["fn"]) for c in want["cases"]})

    def test_default_configuration_reports_replay_exactly(self):
        for split in ("dev", "test"):
            self.assert_same_scores(self.replay(split, False), self.published("v0.1.0-qwen3.5-4b-%s.json" % split))

    def test_verification_experiment_replays_exactly(self):
        got = self.replay("all", True)
        want = self.published("v0.1.0-qwen3.5-4b-verify-all.json")
        self.assert_same_scores(got, want)
        self.assertEqual(got["summary"]["without_verify"]["tp"], want["summary"]["without_verify"]["tp"])


if __name__ == "__main__":
    unittest.main()
