"""Test doubles shared by the unit tests."""
import json
import os

from naqid.llm.base import ChatClient, LLMResponse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASET = os.path.join(ROOT, "evals", "dataset")

SAMPLE_DIFF = """diff --git a/src/billing/InvoiceCalculator.java b/src/billing/InvoiceCalculator.java
--- a/src/billing/InvoiceCalculator.java
+++ b/src/billing/InvoiceCalculator.java
@@ -40,4 +40,8 @@ public class InvoiceCalculator {
     public BigDecimal total(List<LineItem> items) {
         BigDecimal sum = sumOf(items);
-        return sum;
+        return roundTotal(sum);
+    }
+
+    private BigDecimal roundTotal(BigDecimal value) {
+        return value.setScale(2, RoundingMode.HALF_EVEN);
     }
"""


def finding(**kw):
    base = {"file": "src/billing/InvoiceCalculator.java", "line": 46,
            "evidence": "return value.setScale(2, RoundingMode.HALF_EVEN);",
            "title": "Wrong rounding mode", "explanation": "Uses HALF_EVEN, requirement says HALF_UP.",
            "impact": "Totals can be off by one cent.", "severity": "medium",
            "category": "business_correctness", "suggestion": "Use RoundingMode.HALF_UP."}
    base.update(kw)
    return base


class ScriptedClient(ChatClient):
    """Answers from a list of canned replies (strings or callables on the messages)."""

    provider = "scripted"

    def __init__(self, replies, model="fake"):
        super().__init__(model=model)
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, schema=None):
        self.calls.append({"messages": messages, "schema": schema})
        reply = self.replies.pop(0) if self.replies else '{"summary": "", "findings": []}'
        if callable(reply):
            reply = reply(messages)
        if not isinstance(reply, str):
            reply = json.dumps(reply)
        return LLMResponse(text=reply, prompt_tokens=100, completion_tokens=20, latency_s=0.5)
