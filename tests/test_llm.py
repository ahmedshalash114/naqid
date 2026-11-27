"""Provider clients, tested against a fake HTTP layer (no network)."""
import json
import os
import tempfile
import unittest
from unittest import mock

from helpers import SAMPLE_DIFF, ScriptedClient, finding

from naqid.config import Config
from naqid.llm import make_client, split_model
from naqid.llm.anthropic import AnthropicClient
from naqid.llm.base import LLMError, PendingLLMRequest
from naqid.llm.cassette import CassetteClient, import_responses
from naqid.llm.ollama import OllamaClient, pick_chat_model
from naqid.llm.openai_compat import OpenAICompatClient
from naqid.reviewer import Reviewer

MSGS = [{"role": "system", "content": "Reply with JSON."}, {"role": "user", "content": "hi"}]
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


class FakeHTTP:
    """Stands in for naqid.llm.base.http_json and records every request."""

    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def __call__(self, url, body, headers, timeout=600, retries=2, method=None):
        self.requests.append({"url": url, "body": body, "headers": headers})
        return self.handler(url, body, headers)


class OllamaTests(unittest.TestCase):
    def test_request_sets_context_window_schema_and_parses_usage(self):
        fake = FakeHTTP(lambda u, b, h: {"message": {"content": '{"ok": true}'}, "prompt_eval_count": 12, "eval_count": 5})
        with mock.patch("naqid.llm.base.http_json", fake):
            c = OllamaClient(model="qwen:4b", base_url="http://localhost:11434", context_tokens=8192, reasoning="off")
            resp = c.chat(MSGS, SCHEMA)
        req = fake.requests[0]
        self.assertEqual(req["url"], "http://localhost:11434/api/chat")
        self.assertEqual(req["body"]["options"]["num_ctx"], 8192)
        self.assertEqual(req["body"]["format"], SCHEMA)
        self.assertIs(req["body"]["think"], False)
        self.assertIs(req["body"]["stream"], False)
        self.assertEqual((resp.text, resp.prompt_tokens, resp.completion_tokens), ('{"ok": true}', 12, 5))

    def test_drops_think_flag_when_model_has_no_thinking_mode(self):
        def handler(url, body, headers):
            if "think" in body:
                raise LLMError("HTTP 400", 400, '{"error":"\\"m\\" does not support thinking"}')
            return {"message": {"content": "{}"}}
        fake = FakeHTTP(handler)
        with mock.patch("naqid.llm.base.http_json", fake):
            OllamaClient(model="m", base_url="http://h", reasoning="on").chat(MSGS, SCHEMA)
        self.assertEqual(len(fake.requests), 2)
        self.assertNotIn("think", fake.requests[1]["body"])

    def test_auto_detect_skips_embedding_models_and_prefers_code_models(self):
        models = [{"name": "bge-m3:latest", "size": 9, "details": {"family": "bert"}},
                  {"name": "llama:70b", "size": 40, "details": {"family": "llama"}},
                  {"name": "qwen-coder:7b", "size": 5, "details": {"family": "qwen"}}]
        self.assertEqual(pick_chat_model(models), "qwen-coder:7b")
        self.assertEqual(pick_chat_model(models[:1]), None)


class OpenAICompatTests(unittest.TestCase):
    OK = {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}

    def test_happy_path_uses_json_schema_and_bearer_auth(self):
        fake = FakeHTTP(lambda u, b, h: self.OK)
        with mock.patch("naqid.llm.base.http_json", fake):
            c = OpenAICompatClient(model="some-model", base_url="https://api.example.com/v1", api_key="k")
            resp = c.chat(MSGS, SCHEMA)
        req = fake.requests[0]
        self.assertEqual(req["url"], "https://api.example.com/v1/chat/completions")
        self.assertEqual(req["headers"]["Authorization"], "Bearer k")
        self.assertEqual(req["body"]["response_format"]["type"], "json_schema")
        self.assertEqual(resp.prompt_tokens, 7)

    def test_steps_down_when_the_server_rejects_parameters(self):
        def handler(url, body, headers):
            if "max_tokens" in body:
                raise LLMError("400", 400, "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.")
            if "temperature" in body:
                raise LLMError("400", 400, "Unsupported value: 'temperature' does not support 0 with this model.")
            if body.get("response_format", {}).get("type") == "json_schema":
                raise LLMError("400", 400, "response_format json_schema is not supported")
            if "response_format" in body:
                raise LLMError("400", 400, "'response_format' of type json_object is not supported")
            return self.OK
        fake = FakeHTTP(handler)
        with mock.patch("naqid.llm.base.http_json", fake):
            c = OpenAICompatClient(model="picky", base_url="http://localhost:1234/v1")
            c.chat(MSGS, SCHEMA)
            c.chat(MSGS, SCHEMA)
        final = fake.requests[-1]["body"]
        self.assertEqual(len(fake.requests), 6)  # four rejections, then success, then one clean call
        self.assertNotIn("response_format", final)
        self.assertNotIn("temperature", final)
        self.assertIn("max_completion_tokens", final)

    def test_auth_errors_are_not_retried_as_adaptations(self):
        def handler(url, body, headers):
            raise LLMError("401", 401, "invalid api key for response_format")
        fake = FakeHTTP(handler)
        with mock.patch("naqid.llm.base.http_json", fake):
            with self.assertRaises(LLMError):
                OpenAICompatClient(model="m", base_url="http://h/v1").chat(MSGS, SCHEMA)
        self.assertEqual(len(fake.requests), 1)


class AnthropicTests(unittest.TestCase):
    def test_structured_output_goes_through_a_forced_tool_call(self):
        reply = {"content": [{"type": "tool_use", "name": "report", "input": {"ok": True}}],
                 "usage": {"input_tokens": 9, "output_tokens": 4}}
        fake = FakeHTTP(lambda u, b, h: reply)
        with mock.patch("naqid.llm.base.http_json", fake):
            resp = AnthropicClient(model="some-claude", base_url="https://api.anthropic.com", api_key="k").chat(MSGS, SCHEMA)
        req = fake.requests[0]
        self.assertEqual(req["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(req["headers"]["x-api-key"], "k")
        self.assertEqual(req["body"]["system"], "Reply with JSON.")
        self.assertEqual([m["role"] for m in req["body"]["messages"]], ["user"])
        self.assertEqual(req["body"]["tool_choice"], {"type": "tool", "name": "report"})
        self.assertEqual((json.loads(resp.text), resp.prompt_tokens), ({"ok": True}, 9))


class RegistryTests(unittest.TestCase):
    def test_model_spec_parsing(self):
        self.assertEqual(split_model("ollama/qwen3.5:4b"), ("ollama", "qwen3.5:4b"))
        self.assertEqual(split_model("openrouter/vendor/model-x"), ("openrouter", "vendor/model-x"))
        with self.assertRaises(LLMError):
            split_model("just-a-name")
        with self.assertRaises(LLMError):
            split_model("nosuchprovider/model")

    def test_hosted_provider_without_key_fails_with_a_clear_message(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(LLMError) as ctx:
                make_client(Config(model="openai/some-model"))
        self.assertIn("OPENAI_API_KEY", str(ctx.exception))

    def test_local_and_custom_endpoints_need_no_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(make_client(Config(model="lmstudio/local")).base_url, "http://localhost:1234/v1")
            c = make_client(Config(model="compatible/x", base_url="http://gpu-box:9000/v1"))
            self.assertEqual(c.name, "compatible/x")


class CassetteTests(unittest.TestCase):
    def test_record_then_replay_gives_identical_reviews_without_a_model(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "run.jsonl")
            live = ScriptedClient([{"summary": "s", "findings": [finding()]}])
            first = Reviewer(CassetteClient(live, path, "record"), Config()).review(SAMPLE_DIFF, requirement="r")
            dead = ScriptedClient([])
            replayed = Reviewer(CassetteClient(dead, path, "replay"), Config()).review(SAMPLE_DIFF, requirement="r")
            self.assertEqual(dead.calls, [])
            self.assertEqual([f.to_dict() for f in first.findings], [f.to_dict() for f in replayed.findings])
            with self.assertRaises(PendingLLMRequest):  # a different prompt is not in the cassette
                Reviewer(CassetteClient(dead, path, "replay"), Config()).review(SAMPLE_DIFF, requirement="other")

    def test_export_then_import_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "run.jsonl")
            inner = OllamaClient(model="m", base_url="http://localhost:11434")
            with self.assertRaises(PendingLLMRequest):
                Reviewer(CassetteClient(inner, path, "export"), Config()).review(SAMPLE_DIFF)
            with open(path + ".pending.jsonl") as fh:
                pending = [json.loads(l) for l in fh]
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["url"], "http://localhost:11434/api/chat")
            answers = os.path.join(d, "answers.jsonl")
            raw = {"message": {"content": json.dumps({"summary": "", "findings": [finding()]})},
                   "prompt_eval_count": 50, "eval_count": 9}
            with open(answers, "w") as fh:
                fh.write(json.dumps({"key": pending[0]["key"], "raw": raw, "latency_s": 2.5}) + "\n")
            self.assertEqual(import_responses(path, answers, inner), 1)
            result = Reviewer(CassetteClient(inner, path, "replay"), Config()).review(SAMPLE_DIFF)
            self.assertEqual(len(result.findings), 1)
            self.assertEqual(result.stats.latency_s, 2.5)


class GitHubTests(unittest.TestCase):
    def result(self):
        return Reviewer(ScriptedClient([{"summary": "s", "findings": [finding()]}]), Config()).review(SAMPLE_DIFF)

    def test_pr_reference_parsing(self):
        from naqid.github import parse_pr
        self.assertEqual(parse_pr("https://github.com/acme/shop/pull/42/files"), ("acme", "shop", 42))
        self.assertEqual(parse_pr("acme/shop#7"), ("acme", "shop", 7))
        with self.assertRaises(ValueError):
            parse_pr("not a pull request")

    def test_review_is_comment_only_and_falls_back_when_a_line_is_rejected(self):
        from naqid import github
        calls = []

        def fake(url, body, headers, timeout=60, retries=1, method=None):
            calls.append(dict(body))
            if "comments" in body:
                raise LLMError("422", 422, "pull_request_review_thread.line must be part of the diff")
            return {"id": 1}
        with mock.patch("naqid.github.http_json", fake):
            github.post_review("acme", "shop", 42, "tok", self.result(), "abc123")
        self.assertEqual([c["event"] for c in calls], ["COMMENT", "COMMENT"])
        self.assertEqual(calls[0]["comments"][0]["line"], 46)
        self.assertEqual(calls[0]["comments"][0]["side"], "RIGHT")
        self.assertEqual(calls[0]["commit_id"], "abc123")
        self.assertNotIn("comments", calls[1])
        self.assertIn("Wrong rounding mode", calls[1]["body"])


if __name__ == "__main__":
    unittest.main()
