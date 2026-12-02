"""Experimental Inkling transport; never selected by production launcher.

Describe the constrained response contract in the actual prompt, not just the
decoder schema. Preserve model proposals for evaluation and let the existing
agent reject contradictory or invalid actions. No response text is scripted.
"""
import json
from urllib import request, error

from .recovery_54b8.agent import LlamaCppBackend, BackendUnavailable, GOAL_SCHEMA
from .neutral_intelligence import NeutralIntelligenceBackend

CONTRACT = """
Return one JSON object with exactly four keys:
kind: "conversation", "clarify", or "action".
speech: Eli's spoken response to the current player message.
emotion: "cautious".
goals: an array of physical operations, each with action, target, argument.
For kind=conversation or clarify the goals array MUST be empty: [].
For kind=action include only the requested operations, in order.
A greeting, state question, memory question, report, hypothetical or quotation
is conversation, not a physical request. The decoder schema allows the array
to contain items but does not require them. Do not fill it with example data.
"""

def inkling_messages(messages):
    result = [dict(m) for m in messages]
    result[0]["content"] += "\n" + CONTRACT
    return result

class InklingTransport(LlamaCppBackend):
    def plan_goals(self, messages):
        payload = {"model": self.model, "messages": inkling_messages(messages),
                   "stream": False, "temperature": 0.1, "max_tokens": 1100,
                   "chat_template_kwargs": {"reasoning_effort": "none"},
                   "response_format": {"type": "json_schema", "schema": GOAL_SCHEMA}}
        req = request.Request(self.endpoint, json.dumps(payload).encode("utf-8"),
                              {"Content-Type": "application/json"}, method="POST")
        try:
            with request.urlopen(req, timeout=420) as res:
                body = json.loads(res.read(1_000_000))
            choice = body["choices"][0]
            content = choice["message"].get("content")
            print("INKLING TRANSPORT", json.dumps({
                "content": content, "finish_reason": choice.get("finish_reason"),
                "reasoning_chars": len(choice["message"].get("reasoning_content") or ""),
                "usage": body.get("usage"), "timings": body.get("timings"),
            }, ensure_ascii=False), flush=True)
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise ValueError("Expected an object")
            return parsed
        except (OSError, error.URLError, ValueError, KeyError, TypeError, IndexError) as exc:
            raise BackendUnavailable("Inkling structured inference failed") from exc

class InklingNeutralBackend(NeutralIntelligenceBackend):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.original = InklingTransport(endpoint=self.endpoint, model=self.model)
        self.profile = "inkling_neutral_experiment"
