import json
import os
import tempfile
import unittest

from helpers import SAMPLE_DIFF, ScriptedClient, finding

from naqid.config import Config, load_config, parse_toml_minimal
from naqid.diff import annotate_file, chunk_files, is_ignored, parse_diff, reviewable
from naqid.grounding import ground
from naqid.jsonx import extract_json
from naqid.render import render_github_annotations, render_markdown, render_sarif, render_text
from naqid.reviewer import Reviewer
from naqid.schema import Finding


class DiffTests(unittest.TestCase):
    def test_line_numbers(self):
        files = parse_diff(SAMPLE_DIFF)
        self.assertEqual(len(files), 1)
        f = files[0]
        self.assertEqual(f.path, "src/billing/InvoiceCalculator.java")
        self.assertEqual(f.language, "java")
        self.assertIn("HALF_EVEN", f.added_lines()[46])
        self.assertEqual(f.removed_lines(), [(42, "        return sum;")])
        self.assertEqual(f.new_lines()[40].strip(), "public BigDecimal total(List<LineItem> items) {")

    def test_annotated_diff_shows_real_line_numbers(self):
        text = annotate_file(parse_diff(SAMPLE_DIFF)[0])
        self.assertIn("   46 +         return value.setScale(2, RoundingMode.HALF_EVEN);", text)
        self.assertIn("      -         return sum;", text)

    def test_removed_sql_comment_is_not_a_file_header(self):
        diff = ("diff --git a/q.sql b/q.sql\n--- a/q.sql\n+++ b/q.sql\n@@ -1,3 +1,2 @@\n"
                " SELECT 1;\n--- old comment\n SELECT 2;\n")
        files = parse_diff(diff)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].removed_lines(), [(2, "-- old comment")])

    def test_new_deleted_binary_and_plain_diffs(self):
        diff = ("diff --git a/n.py b/n.py\nnew file mode 100644\n--- /dev/null\n+++ b/n.py\n@@ -0,0 +1,2 @@\n+a = 1\n+b = 2\n"
                "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n"
                "diff --git a/old.py b/old.py\ndeleted file mode 100644\n--- a/old.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x = 1\n")
        files = parse_diff(diff)
        self.assertEqual([f.status for f in files], ["added", "modified", "deleted"])
        self.assertTrue(files[1].binary)
        keep, skipped = reviewable(files, [])
        self.assertEqual([f.path for f in keep], ["n.py", "old.py"])
        self.assertEqual(skipped[0], ("img.png", "binary"))
        plain = parse_diff("--- a/x.go\n+++ b/x.go\n@@ -1 +1 @@\n-a\n+b\n")
        self.assertEqual(plain[0].path, "x.go")

    def test_ignore_and_chunking_lose_nothing(self):
        self.assertTrue(is_ignored("web/package-lock.json", ["package-lock.json"]))
        self.assertTrue(is_ignored("a/dist/app.js", ["dist/*"]))
        self.assertFalse(is_ignored("src/app.js", ["dist/*"]))
        body = "".join("+line %d\n" % i for i in range(300))
        diff = "diff --git a/big.py b/big.py\n--- /dev/null\n+++ b/big.py\n@@ -0,0 +1,300 @@\n" + body
        chunks = chunk_files(parse_diff(diff), 1500)
        self.assertGreater(len(chunks), 1)
        seen = sorted(n for c in chunks for f in c for n in f.added_lines())
        self.assertEqual(seen, list(range(1, 301)))


class JsonTests(unittest.TestCase):
    def test_recovers_common_model_output_shapes(self):
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(extract_json('Sure!\n```json\n{"a": [1, 2,]}\n```\nDone.'), {"a": [1, 2]})
        self.assertEqual(extract_json('<think>hmm {"x": 0}</think>{"a": 1}'), {"a": 1})
        self.assertEqual(extract_json('{"findings": [{"title": "cut off he'), {"findings": [{"title": "cut off he"}]})
        with self.assertRaises(ValueError):
            extract_json("no json here")


class GroundingTests(unittest.TestCase):
    def setUp(self):
        self.files = parse_diff(SAMPLE_DIFF)

    def test_evidence_corrects_a_wrong_line_number(self):
        f = Finding.from_model(finding(line=12, file="InvoiceCalculator.java"))
        kept, rejected = ground([f], self.files)
        self.assertEqual((kept[0].line, kept[0].grounding, kept[0].file),
                         (46, "evidence", "src/billing/InvoiceCalculator.java"))
        self.assertEqual(rejected, [])

    def test_hallucinated_file_or_code_is_rejected(self):
        ghost_file = Finding.from_model(finding(file="src/Other.java"))
        ghost_code = Finding.from_model(finding(line=900, evidence="connection.close();"))
        kept, rejected = ground([ghost_file, ghost_code], self.files)
        self.assertEqual(kept, [])
        self.assertEqual([r["stage"] for r in rejected], ["grounding", "grounding"])

    def test_line_only_grounding_and_strict_mode(self):
        f = Finding.from_model(finding(evidence="", line=46))
        kept, _ = ground([f], self.files)
        self.assertEqual(kept[0].grounding, "line")
        kept, rejected = ground([Finding.from_model(finding(evidence="", line=46))], self.files, require_evidence=True)
        self.assertEqual((kept, len(rejected)), ([], 1))


class ReviewerTests(unittest.TestCase):
    def test_pipeline_grounds_dedups_and_ranks(self):
        reply = {"summary": "Adds rounding.", "findings": [
            finding(),
            finding(title="Rounding mode is HALF_EVEN", line=45),             # duplicate of the first
            finding(file="Ghost.java", title="Invented"),                      # not in the diff
            finding(line=41, evidence="BigDecimal sum = sumOf(items);", severity="high",
                    category="error_handling", title="sumOf may return null"),
        ]}
        client = ScriptedClient([reply])
        result = Reviewer(client, Config()).review(SAMPLE_DIFF, requirement="Round HALF_UP")
        self.assertEqual([f.severity for f in result.findings], ["high", "medium"])
        self.assertEqual(sorted(r["stage"] for r in result.rejected), ["dedup", "grounding"])
        self.assertEqual(result.stats.llm_calls, 1)
        self.assertEqual(result.risk["level"], "high")
        user_prompt = client.calls[0]["messages"][1]["content"]
        self.assertIn("Round HALF_UP", user_prompt)
        self.assertIn("   46 + ", user_prompt)

    def test_empty_review_is_a_valid_result(self):
        result = Reviewer(ScriptedClient(['{"summary": "Refactor.", "findings": []}']), Config()).review(SAMPLE_DIFF)
        self.assertEqual(result.findings, [])
        self.assertIn("No findings", render_text(result))

    def test_verify_pass_drops_rejected_findings_and_fails_open(self):
        def skeptic(messages):
            if "Null sum" in messages[1]["content"]:
                return {"reason": "sumOf never returns null here", "verdict": "rejected"}
            return "this is not json"  # unreadable verdict: the finding must be kept

        replies = [{"summary": "", "findings": [finding(), finding(line=41, evidence="BigDecimal sum = sumOf(items);",
                                                                  title="Null sum", category="error_handling")]},
                   skeptic, skeptic, skeptic]
        cfg = Config(verify=True)
        result = Reviewer(ScriptedClient(replies), cfg).review(SAMPLE_DIFF)
        self.assertEqual([f.title for f in result.findings], ["Wrong rounding mode"])
        self.assertEqual([r["stage"] for r in result.rejected], ["verify"])
        self.assertEqual(result.stats.parse_failures, 1)

    def test_bad_json_gets_one_repair_turn(self):
        client = ScriptedClient(["I think the code is fine.", {"summary": "", "findings": [finding()]}])
        result = Reviewer(client, Config()).review(SAMPLE_DIFF)
        self.assertEqual(len(result.findings), 1)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(client.calls[1]["messages"][-1]["role"], "user")

    def test_ignored_files_never_reach_the_model(self):
        diff = "diff --git a/package-lock.json b/package-lock.json\n--- a/package-lock.json\n+++ b/package-lock.json\n@@ -1 +1 @@\n-a\n+b\n"
        client = ScriptedClient([])
        result = Reviewer(client, Config()).review(diff)
        self.assertEqual(client.calls, [])
        self.assertEqual(result.skipped_files[0]["file"], "package-lock.json")


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.result = Reviewer(ScriptedClient([{"summary": "s", "findings": [finding()]}]), Config()).review(SAMPLE_DIFF)

    def test_sarif_and_annotations(self):
        sarif = json.loads(render_sarif(self.result))
        res = sarif["runs"][0]["results"][0]
        self.assertEqual(sarif["version"], "2.1.0")
        self.assertEqual(res["level"], "warning")
        self.assertEqual(res["locations"][0]["physicalLocation"]["region"]["startLine"], 46)
        self.assertTrue(render_github_annotations(self.result).startswith(
            "::warning file=src/billing/InvoiceCalculator.java,line=46,"))

    def test_markdown_states_the_human_owns_the_merge(self):
        md = render_markdown(self.result)
        self.assertIn("A human reviewer owns the merge decision", md)
        self.assertIn("`src/billing/InvoiceCalculator.java:46`", md)


class ConfigTests(unittest.TestCase):
    TOML = '# comment\nmodel = "ollama/x:7b"  # trailing\nverify = true\ncontext_tokens = 4096\n' \
           'ignore = [\n  "*.lock",\n  "dist/*",\n]\n[risk]\nsensitive_paths = ["*billing*"]\n'

    def test_minimal_toml_reader_matches_expected_values(self):
        data = parse_toml_minimal(self.TOML)
        self.assertEqual(data["model"], "ollama/x:7b")
        self.assertIs(data["verify"], True)
        self.assertEqual(data["ignore"], ["*.lock", "dist/*"])
        self.assertEqual(data["risk"]["sensitive_paths"], ["*billing*"])

    def test_precedence_file_then_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".naqid.toml")
            with open(path, "w") as fh:
                fh.write(self.TOML)
            cfg = load_config(path, {"context_tokens": 16000, "model": None})
            self.assertEqual((cfg.model, cfg.verify, cfg.context_tokens), ("ollama/x:7b", True, 16000))
            self.assertEqual(cfg.sensitive_paths, ["*billing*"])


if __name__ == "__main__":
    unittest.main()
