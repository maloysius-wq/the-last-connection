"""Experimental third-person comprehension followed by isolated speech.

No launcher registration. Existing neutral action planner and engine validator
remain the only path to physical goals. Analysis is turn-local, not a new source
of persistent facts. All calls use the same local model.
"""
import json
import time
from urllib import request, error

from .agent import BackendUnavailable
from .neutral_intelligence import (
    NeutralIntelligenceBackend, relevant_transcript, focused_world_evidence,
)

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["conversation", "clarify", "action"]},
        "focus": {"type": "string", "enum": ["Operator", "Eli", "both", "other"]},
        "meaning": {"type": "string"},
        "claims": {
            "type": "array", "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string", "enum": ["Operator", "Eli", "both", "other"]},
                    "basis": {"type": "string", "enum": ["operator_report", "eli_prior_speech", "engine", "character", "uncertain"]},
                    "evidence_id": {"type": "string"},
                    "statement": {"type": "string"},
                },
                "required": ["subject", "basis", "evidence_id", "statement"],
                "additionalProperties": False,
            },
        },
        "answer": {"type": "string"},
    },
    "required": ["intent", "focus", "meaning", "claims", "answer"],
    "additionalProperties": False,
}
SPEECH_SCHEMA = {
    "type": "object",
    "properties": {"speech": {"type": "string"}},
    "required": ["speech"],
    "additionalProperties": False,
}

ANALYST = """You are a neutral third-person conversation analyst, NOT Eli or Operator.
Operator is the remote human who sent the latest message. Eli is the person inside the maintenance chamber. They cannot see each other's rooms directly. A message authored by Operator uses I/my/me for Operator and you/your for Eli. A message authored by Eli uses I/my/me for Eli and you/your for Operator. Resolve those references BEFORE reasoning. A quoted statement does not change who originally said it.
Read the latest message, source-labeled dialogue, and engine evidence. Classify whether the latest message actually requests a physical operation. Reports, questions about a state, memories, hypothetical or quoted commands, and negations are conversation, not permission. Polite indirect requests for a physical operation are action. For action, do not plan goals; another component does that.
For conversation, identify the exact question or report. Return a short third-person answer plan using explicit names Operator and Eli instead of I/you/my/your. Do NOT write spoken dialogue. In claims, use the subject that owns the object, statement or observation, and its basis and evidence ID from the supplied sources. Reports from Operator are reported knowledge, not verified room facts. Prior Eli speech proves only that Eli said something, not that it happened. If the latest message refers to earlier words, identify their actual speaker. Current engine facts override stale dialogue about physical states. Do not copy evidence verbatim into the answer; resolve pronouns into names. If evidence is absent, distinguish uncertainty from fact. Eli has no memory of arriving or events before waking. Acknowledge remote reports without denying them just because Eli cannot see the other room. Do not infer a mood, play a character or make up a history. The answer must address the latest message; irrelevant evidence is not an answer.
Return the required JSON. For a claim without reliable evidence, use basis=uncertain and evidence_id=none. The answer plan should be brief and substantive, not a generic request for instructions."""

WRITER = """Turn the supplied neutral third-person answer plan into one or two natural spoken sentences by Eli. This is a language conversion, not a new reasoning task. Eli says I/my/me about Eli, and you/your about Operator. A reported fact owned by Operator remains Operator's, not Eli's. Render reported knowledge as something Operator said, not something Eli directly saw. Do not add facts, actions, suspicions, memories, questions, technical field names or explanations that are absent from the plan. If the plan acknowledges a mistake or earlier statement, preserve that ownership. Keep the answer grounded and conversational. Eli is a person trapped in a room, not a customer-service assistant. Do not act out emotion. Do not generate physical goals. Return only JSON with speech."""

def build_analysis_input(context):
    """The model sees named evidence, with original sources and ownership intact."""
    latest = context["latest_line"]["line"]
    prior = context.get("recent_dialogue", [])
    evidence = []
    def add(basis, author, data):
        evidence.append({"id": "e" + str(len(evidence) + 1), "basis": basis,
                         "author": author, "content": data})
    add("character", "character", {"Eli": "Woke up in the maintenance room; no memory before waking.",
                                  "reported_operator_identity": context.get("operator_identity",{})})
    room = context.get("Eli_room", {})
    add("engine", "engine", room)
    if context.get("Eli_confirmed_events"):
        add("engine", "engine", context["Eli_confirmed_events"])
    if context.get("verified_dialogue_reference"):
        add("eli_prior_speech", "Eli", context["verified_dialogue_reference"])
    selected = relevant_transcript(latest, prior, context.get("older_operator_reports", []))
    seen = set()
    for row in selected + [{"speaker": r["speaker"], "verbatim_prior_statement": r["line"]}
                           for r in prior[-8:]]:
        speaker, line = row["speaker"], row["verbatim_prior_statement"]
        if (speaker, line) not in seen:
            add("operator_report" if speaker == "Operator" else "eli_prior_speech", speaker, line)
            seen.add((speaker, line))
    add("operator_report", "Operator", latest)
    return {"latest_message": {"author":"Operator","words":latest,
                              "evidence_id":evidence[-1]["id"]},
            "sources":evidence}

def validate_analysis(plan, supplied):
    """Validate shape and provenance references, not the truth of generated prose."""
    if not isinstance(plan, dict) or set(plan) != set(ANALYSIS_SCHEMA["required"]):
        raise ValueError("Unexpected comprehension fields")
    if plan["intent"] not in ("conversation","clarify","action") or plan["focus"] not in ("Operator","Eli","both","other"):
        raise ValueError("Unknown comprehension classification")
    if not all(isinstance(plan[k], str) and plan[k].strip() for k in ("meaning","answer")):
        raise ValueError("Empty comprehension text")
    claims = plan["claims"]
    if not isinstance(claims,list) or len(claims)>4:
        raise ValueError("Invalid claim list")
    sources = {row["id"]:row for row in supplied["sources"]}
    for claim in claims:
        if not isinstance(claim,dict) or set(claim)!={"subject","basis","evidence_id","statement"}:
            raise ValueError("Unexpected comprehension claim")
        if claim["subject"] not in ("Operator","Eli","both","other") or not isinstance(claim["statement"],str) or not claim["statement"].strip():
            raise ValueError("Invalid claim")
        basis, eid = claim["basis"], claim["evidence_id"]
        if basis=="uncertain" and eid=="none":
            continue
        if eid not in sources or sources[eid]["basis"]!=basis:
            raise ValueError("Unmatched evidence ID or basis")
    return plan

def writer_input(plan):
    # Do not provide first-person historical quotations or entire room context.
    # The writer only receives the third-person interpretation and its claims.
    return {"focus":plan["focus"],"meaning":plan["meaning"],
            "claims":[{k:v for k,v in row.items() if k!="evidence_id"} for row in plan["claims"]],
            "answer_plan":plan["answer"]}

class ThirdPersonBackend(NeutralIntelligenceBackend):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.profile="third_person_comprehension_prototype"
        self.stages=[]
        self.extra_calls=0

    def _structured(self, system, supplied, schema, max_tokens):
        # Same loopback endpoint, same GGUF, no additional weights.
        payload={"model":self.model,"messages":[{"role":"system","content":system},
                  {"role":"user","content":json.dumps(supplied,ensure_ascii=False,separators=(",",":"))}],
                 "stream":False,"temperature":0.1,"max_tokens":max_tokens,
                 "response_format":{"type":"json_schema","schema":schema}}
        req=request.Request(self.endpoint,json.dumps(payload).encode("utf-8"),
                            {"Content-Type":"application/json"},method="POST")
        try:
            with request.urlopen(req,timeout=300) as res:
                reply=json.loads(res.read(1_000_000))
            result=json.loads(reply["choices"][0]["message"]["content"])
            if not isinstance(result,dict):
                raise ValueError("Expected structured object")
            return result
        except (OSError,error.URLError,ValueError,KeyError,TypeError,IndexError) as exc:
            raise BackendUnavailable("Third-person inference failed",
                                     category="third_person_inference",detail=str(exc)[:300]) from exc

    def plan_goals(self,messages,*,on_speech=None):
        self.stages=[]
        self.extra_calls=0
        try:
            result=super().plan_goals(messages,on_speech=on_speech)
            return result
        finally:
            self.last_model_calls+=self.extra_calls
            self.last_plan_trace["comprehension_stages"]=self.stages

    def _scene_proposal(self,messages):
        context=json.loads(messages[-1]["content"])
        supplied=build_analysis_input(context)
        repair="Your draft repeated a previous Eli reply" in messages[0]["content"]
        system=ANALYST
        if repair:
            system+="\nThis is a conversation-only repair. Address the latest message, own earlier speech and do not repeat a previous answer."
        started=time.monotonic()
        raw=self._structured(system,supplied,ANALYSIS_SCHEMA,340)
        stage={"analysis_input":supplied,"analysis":raw,
               "analysis_ms":round((time.monotonic()-started)*1000)}
        self.stages.append(stage)
        try:
            plan=validate_analysis(raw,supplied)
        except (ValueError,TypeError,KeyError) as exc:
            # Do not trust an invalid analysis or make up an answer. Retain
            # the previous experimental scene proposer as an explicit fallback.
            stage["analysis_rejected"]=str(exc)
            self.extra_calls+=1
            return super()._scene_proposal(messages)
        if plan["intent"]=="action" and not repair:
            # Parent independently plans and validates all goals from the
            # original request, never from the analyst's claims.
            return {"kind":"action","speech":"","emotion":"cautious","goals":[]}
        if plan["intent"]=="action" and repair:
            return {"kind":"clarify","speech":"","emotion":"cautious","goals":[]}
        supplied_writer=writer_input(plan)
        self.extra_calls+=1
        started=time.monotonic()
        written=self._structured(WRITER,supplied_writer,SPEECH_SCHEMA,140)
        stage.update(writer_input=supplied_writer,writer_output=written,
                     writer_ms=round((time.monotonic()-started)*1000))
        if set(written)!={"speech"} or not isinstance(written["speech"],str) or not written["speech"].strip():
            raise BackendUnavailable("Dialogue writer returned no usable speech",category="third_person_writer")
        return {"kind":plan["intent"],"speech":written["speech"],"emotion":"cautious","goals":[]}
