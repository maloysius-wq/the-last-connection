"""Opt-in Inkwell API adapter for controlled replay; never the production default.

Inkwell v0.1.3 does not implement llama.cpp's response_format grammar. Accept
only complete, schema-valid JSON and leave engine authority and action gating
unchanged. Do not salvage prose, code fences or partial action proposals.
"""
import json
import time
import subprocess
from io import BytesIO
from urllib import request
from .inkling_experiment import InklingNeutralBackend, InklingTransport, inkling_messages, GOAL_SCHEMA, BackendUnavailable

ENDPOINT = "http://127.0.0.1:8877/v1/chat/completions"


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def validate_schema(value, schema):
    """Validate the complete, small historical goal schema, including exact keys."""
    expected = schema.get("type")
    if expected == "object":
        if type(value) is not dict:
            raise ValueError("Expected object")
        props = schema["properties"]
        if set(schema.get("required", ())) - set(value):
            raise ValueError("Missing required field")
        if schema.get("additionalProperties") is False and set(value) - set(props):
            raise ValueError("Unknown field")
        for key, item in value.items():
            if key in props:
                validate_schema(item, props[key])
    elif expected == "array":
        if type(value) is not list or len(value) > schema.get("maxItems", 5):
            raise ValueError("Invalid array")
        for item in value:
            validate_schema(item, schema["items"])
    elif expected == "string":
        if type(value) is not str or len(value) > 6000:
            raise ValueError("Invalid string")
    else:
        raise ValueError("Unrecognized schema")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("Unknown enum")


def parse_proposal(content, finish_reason):
    if finish_reason != "stop":
        raise ValueError("Incomplete model generation")
    if not isinstance(content, str) or len(content) > 24000:
        raise ValueError("Missing or oversized output")
    result = json.loads(content, object_pairs_hook=_unique_pairs)
    validate_schema(result, GOAL_SCHEMA)
    if not result["speech"].strip():
        raise ValueError("Empty speech")
    if bool(result["goals"]) != (result["kind"] == "action"):
        raise ValueError("Contradictory action proposal")
    return result


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Local inference may not redirect")


# Send only the request body on stdin; the URL is fixed loopback inside the
# selected distribution. Avoid Windows-to-WSL localhost proxy idle limits.
# Python is provided by the supported Ubuntu distributions; no pip dependency.
WSL_HTTP_CLIENT = r'''
import sys
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Local inference may not redirect")

try:
    payload = sys.stdin.buffer.read(1000001)
    if len(payload) > 1000000:
        raise ValueError("Oversized local request")
    req = urllib.request.Request(
        "http://127.0.0.1:8877/v1/chat/completions", payload,
        {"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=float(sys.argv[1])) as response:
        data = response.read(1000001)
    if len(data) > 1000000:
        raise ValueError("Oversized local response")
    sys.stdout.buffer.write(data)
except Exception as exc:
    print(type(exc).__name__ + ": " + str(exc)[:500], file=sys.stderr)
    sys.exit(1)
'''


class WslInferenceOpener:
    """Use the Linux loopback socket directly, preserving the strict adapter."""
    def __init__(self, distro, *, runner=None):
        if not isinstance(distro, str) or not distro.strip() or distro.startswith("-"):
            raise ValueError("A selected WSL distribution is required.")
        self.distro = distro
        self.runner = runner or subprocess.run

    def __call__(self, req, timeout):
        if req.full_url != ENDPOINT or req.get_method() != "POST":
            raise ValueError("WSL inference may only POST to the fixed local endpoint.")
        if not isinstance(req.data, bytes) or len(req.data) > 1_000_000:
            raise ValueError("Invalid or oversized local request.")
        try:
            result = self.runner(["wsl.exe", "--distribution", self.distro, "--exec",
                                  "/usr/bin/python3", "-c", WSL_HTTP_CLIENT, str(timeout)],
                                 input=req.data, capture_output=True, timeout=timeout + 5,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("Inkwell did not respond within the inference time budget inside WSL.") from exc
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()[:500]
            raise OSError("WSL-local Inkwell request failed: " + (detail or str(result.returncode)))
        if len(result.stdout) > 1_000_000:
            raise ValueError("Oversized WSL inference response.")
        return BytesIO(result.stdout)


class InkwellTransport(InklingTransport):
    def __init__(self, endpoint=ENDPOINT, model="inkling", *, opener=None, native_grammar=False):
        if endpoint != ENDPOINT:
            raise ValueError("Inkwell test endpoint must be loopback port 8877")
        super().__init__(endpoint=endpoint, model=model)
        self.native_grammar = native_grammar
        self.opener = opener or request.build_opener(request.ProxyHandler({}), NoRedirect()).open

    def plan_goals(self, messages):
        payload = {"model": self.model, "messages": inkling_messages(messages),
                   "stream": False, "temperature": 0.1, "max_tokens": 1100,
                   "reasoning_effort": "none"}
        payload["messages"][0]["content"] += "\nReturn only the JSON object, without Markdown or extra text. Exact allowed schema: " + json.dumps(GOAL_SCHEMA, separators=(",", ":"))
        if self.native_grammar:
            payload["tlc_goal_grammar"] = True
            payload["messages"][0]["content"] += "\nUse the exact field order kind, speech, emotion, goals; each goal uses action, target, argument."
        # Only retry a syntax failure, not a contradictory plan, truncated output,
        # network error or schema violation. Never feed rejected text back as context.
        deadline = time.monotonic() + 420
        for attempt in range(1 if self.native_grammar else 2):
            if attempt:
                payload["messages"][0]["content"] += (
                    "\nFORMAT CORRECTION: Your next answer must begin with { and end with }. "
                    "Place all spoken words in the speech string, never outside the object. "
                    "Include kind, speech, emotion and goals, even for an ordinary question. "
                    "Use an empty goals array for conversation or clarification. "
                    "Interpret the original latest user message from scratch. No new action permission.")
                payload["temperature"] = 0.0
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("Inference time budget exhausted")
                req = request.Request(self.endpoint, json.dumps(payload).encode("utf-8"),
                                      {"Content-Type": "application/json"}, method="POST")
                with self.opener(req, timeout=remaining) as res:
                    raw = res.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise ValueError("Oversized response")
                body = json.loads(raw)
                if self.native_grammar and body.get("tlc_goal_grammar") is not True:
                    raise ValueError("Server did not acknowledge native TLC grammar")
                choice = body["choices"][0]
                content = choice["message"].get("content")
                print("INKWELL TRANSPORT", json.dumps({"content": content,
                      "attempt": attempt + 1, "finish_reason": choice.get("finish_reason"),
                      "reasoning_chars": len(choice["message"].get("reasoning_content") or ""),
                      "usage": body.get("usage")}, ensure_ascii=False), flush=True)
                try:
                    return parse_proposal(content, choice.get("finish_reason"))
                except json.JSONDecodeError:
                    if attempt == 0 and not self.native_grammar:
                        print("INKWELL FORMAT RETRY: invalid JSON; discarded original response", flush=True)
                        continue
                    raise
            except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
                raise BackendUnavailable("Inkwell response rejected; no action authorized") from exc
        raise BackendUnavailable("Inkwell format retry exhausted")


class InkwellNeutralBackend(InklingNeutralBackend):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.original = InkwellTransport(endpoint=self.endpoint, model="inkling")
        self.profile = "inkwell_neutral_experiment"


class InkwellGrammarBackend(InkwellNeutralBackend):
    def __init__(self, *args, wsl_distro=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.original = InkwellTransport(endpoint=self.endpoint, model="inkling", native_grammar=True,
            opener=WslInferenceOpener(wsl_distro) if wsl_distro else None)
        self.profile = "inkwell_grammar_experiment"
