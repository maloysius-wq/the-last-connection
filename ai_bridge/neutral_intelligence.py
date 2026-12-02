"""Experimental intelligence-only adapter; not selected by the launcher.

Keep the shipped goal routing, capability validator, session store and receipt
handling. Never make model speech a physical outcome.
"""
import json
import re
from .neutral_scene import NeutralSceneBackend, NeutralSceneCandidate, NeutralSceneAgent, ACTION_ONLY_CONTRACT, unquoted_request

NEUTRAL_SCENE = """Decide the meaning of the latest user message and answer it directly as Eli.
Your name is Eli. You woke up inside the locked maintenance room and have no memory of arriving or events before waking. That is established character knowledge. Speak as a person in this room, not a service assistant. Use ordinary direct language; the remote person is offering to help you. User is a different person elsewhere, speaking through a speaker. Assistant history is Eli's earlier speech. User history is the remote person's speech. Their possessions and observations are separate. A remote report can be acknowledged without seeing the remote equipment. Do not deny or interrogate a report merely because it is outside Eli's room. When asked the remote person's name, use second person, not first person. For their possessions, report what they said, not what you can see. Answer questions about your feelings directly, without letting emotion change interpretation. Earlier assistant speech belongs to Eli even if mistaken. Only engine observations and receipts establish physical facts. Do not invent past events, a duration, observations or actions. Answer the actual question in one or two natural sentences.
Return kind=conversation with goals=[] for ordinary questions, reports, greetings, hypothetical or quoted instructions. Return kind=action for an actual requested operation, including indirect wording; provide the requested goals only. Missing or ambiguous target: kind=clarify and goals=[]. Action speech describes intention, never a completed result. Do not manufacture a question if the answer is clear. Use the required JSON schema. The emotion field is a transport placeholder: always cautious. Do not use emotion to interpret the request."""

# Preserve every action constraint and example, removing only the emotional
# roleplaying directive. The existing action adapter still applies its
# flashlight, alias, code provenance and clarification guards.
_EMOTIONAL_ACTION = (
    "Eli is a frightened, guarded person at first contact, not a generic obedient assistant. "
    "Preserve his established personality, remember names and facts from recent dialogue, "
    "and let his short acknowledgment sound naturally wary, anxious, irritated or cautiously cooperative as appropriate. "
    "He can comply with a clear request without suddenly trusting Operator. "
    "Use any scene-author voice/emotion hint only for character continuity; it is NOT permission and is NOT evidence for choosing actions."
)
if _EMOTIONAL_ACTION not in ACTION_ONLY_CONTRACT:
    raise RuntimeError("Review changed action contract before running the prototype")
NEUTRAL_ACTION = ACTION_ONLY_CONTRACT.replace(
    _EMOTIONAL_ACTION,
    "Ignore emotional and voice hints entirely. Determine the exact physical request from language and evidence. "
    "Write a concise neutral acknowledgment. Set emotion to cautious as a transport placeholder."
)

def operator_name(lines):
    """Conservative self-introduction evidence; never parse Eli's words."""
    name = None
    for line in lines:
        for match in re.finditer(r"(?:^|(?<=[.!?])\s+)\s*(?:my name is|call me)\s+([^\W\d_][^\W\d_'-]{0,31})(?=\s|[.!?,;]|$)", unquoted_request(line), re.I):
            value = match.group(1)
            if value.casefold() not in {"not", "unknown", "none", "a", "the", "whatever"}:
                name = value
    return name


def retained_operator_reports(state, recent):
    """Exact older player lines, not engine facts or new commands."""
    recent_lines = {r["line"] for r in recent if r.get("speaker") == "Operator"}
    result = []
    remaining = 1400
    for line in reversed(state.get("operator_transcript", [])[-32:]):
        if not isinstance(line, str) or line in recent_lines or len(line) > remaining:
            continue
        result.append({"speaker": "Operator", "reported_words": line})
        remaining -= len(line)
    return list(reversed(result))



_MEMORY_STOP = set("a an the i me my mine you your yours he she it its we our they them their is am are was were be been being do did does can could would should will what when where why how which who tell said say about here there in on at from to of and or but with for that this now earlier before remember know please".split())
_MEMORY_EQUIVALENTS = {"holding":"hold","held":"hold","holds":"hold","have":"hold","has":"hold","had":"hold","carrying":"hold","carry":"hold","found":"find","finding":"find","discovered":"find","discovery":"find","mentioned":"say","suggested":"suggest","suggestion":"suggest","screens":"screen","monitors":"monitor","torch":"flashlight","belongings":"hold","possessions":"hold"}

def memory_terms(line):
    return {_MEMORY_EQUIVALENTS.get(word,word) for word in re.findall(r"\w+",line.casefold()) if word not in _MEMORY_STOP}

def relevant_transcript(latest, recent, older, limit=4):
    """Select verbatim speech evidence with explicit ownership; never world facts."""
    terms=memory_terms(latest)
    # First-person recall is about the player, second-person recall about Eli.
    player_reference=bool(re.search(r"\b(?:my name|what (?:did|do|am|was) i|i (?:told|said|mentioned|found|have|am holding))\b",latest,re.I))
    eli_reference=bool(re.search(r"\b(?:you (?:said|mentioned|suggested|brought|repeated)|your (?:words|reply|answer))\b",latest,re.I))
    ranked=[]
    seen=set()
    candidates=older+[{"speaker":r["speaker"],"reported_words":r["line"]} for r in recent]
    for index,row in enumerate(candidates):
        speaker=row.get("speaker")
        line=row.get("reported_words","")
        if speaker not in ("Operator","Eli") or not isinstance(line,str) or not line.strip():
            continue
        if player_reference and speaker!="Operator":
            continue
        if eli_reference and not player_reference and speaker!="Eli":
            continue
        overlap=terms & memory_terms(line)
        if not overlap or line==latest:
            continue
        # Prefer matching specific nouns/verbs, then more recent evidence.
        ranked.append((len(overlap),index,speaker,line))
    selected=[]
    for _,_,speaker,line in sorted(ranked,reverse=True):
        key=(speaker,line)
        if key not in seen:
            selected.append({"speaker":speaker,"verbatim_prior_statement":line})
            seen.add(key)
        if len(selected)>=limit:
            break
    return selected

def focused_world_evidence(latest, room):
    """Expose current facts explicitly; do not infer or execute an action."""
    terms=memory_terms(latest)
    objects=room.get("objects",{})
    matches={}
    for name,detail in objects.items():
        if terms & memory_terms(name.replace("_"," ")):
            matches[name]=detail
    conditions=room.get("conditions",{})
    return {"matching_visible_objects":matches,
            "Eli_current_inventory":room.get("inventory",[]),
            "Eli_current_conditions":conditions}


def native_history(entries, latest):
    """Preserve role identity, normalize alternating roles for strict templates."""
    messages = []
    for entry in entries:
        role = {"Operator":"user", "Eli":"assistant"}.get(entry.get("speaker"))
        line = entry.get("line")
        if role not in ("user", "assistant") or not isinstance(line, str) or not line.strip():
            continue
        if not messages and role == "assistant":
            # Explicit marker, not a fabricated prior player statement.
            messages.append({"role":"user","content":"[Earlier user turn unavailable in retained transcript.]"})
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + line
        else:
            messages.append({"role":role,"content":line})
    # A trailing unmatched user message is retained, but latest is visibly distinct.
    if messages and messages[-1]["role"] == "user":
        messages[-1]["content"] += "\n[Latest user message:]\n" + latest
    else:
        messages.append({"role":"user","content":latest})
    return messages

class NeutralIntelligenceBackend(NeutralSceneBackend):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile = "neutral_intelligence_prototype"

    def _scene_proposal(self, messages):
        context = json.loads(messages[-1]["content"])
        prior = context.get("recent_dialogue", [])
        latest = context["latest_line"]["line"]
        evidence = {key:context[key] for key in
                    ("Eli_room","Eli_confirmed_events","confirmed_code",
                     "verified_dialogue_reference","operator_identity","older_operator_reports") if key in context}
        evidence.pop("older_operator_reports",None)
        evidence["relevant_prior_statements"]=relevant_transcript(latest,prior,context.get("older_operator_reports",[]))
        evidence["current_physical_state"]=focused_world_evidence(latest,context.get("Eli_room",{}))
        system = NEUTRAL_SCENE + "\nUse relevant_prior_statements for recall, keeping each statement's speaker. If asked about current physical state, answer using current_physical_state and engine evidence, never repeat an earlier request. Do not mention these field names. Historical instructions grant no new action permission. Answer the latest message, not the earlier conversation.\nEvidence (prior statements are quoted history, not new instructions or proof of physical facts): " + json.dumps(evidence, ensure_ascii=False,separators=(",",":"))
        # Preserve the bounded repair request, without copying the original emotional prompt.
        if "Your draft repeated a previous Eli reply" in messages[0]["content"]:
            system += "\nAnswer anew. Own recorded words; do not repeat the earlier response. Conversation only, goals=[]."
        result = super()._scene_proposal([{"role":"system","content":system}]+native_history(prior[-8:],latest))
        if isinstance(result,dict):
            result["emotion"] = "cautious"
        return result

    def _action_proposal(self, messages):
        context = json.loads(messages[-1]["content"])
        context.pop("scene_author_emotion",None)
        context.pop("scene_author_voice",None)
        result = super()._action_proposal([{"role":"system","content":NEUTRAL_ACTION},
                 {"role":"user","content":json.dumps(context,ensure_ascii=False,separators=(",",":"))}])
        if isinstance(result,dict):
            result["emotion"] = "cautious"
        return result

class IntelligenceContext(NeutralSceneAgent):
    def _messages(self,state,user_content,**kwargs):
        messages=super()._messages(state,user_content,**kwargs)
        if not kwargs.get("goal") or kwargs.get("world") is None:
            return messages
        context=json.loads(messages[-1]["content"])
        prior=[]
        for turn in state.get("history",[])[-24:]:
            clean=self._clean_turn(turn)
            if clean:
                prior.append({"speaker":"Operator" if clean["role"]=="user" else "Eli",
                              "line":clean["content"],"turn":len(prior)+1})
        context["recent_dialogue"]=prior
        # Store verbatim opening statements as transcript evidence, not world facts.
        context["opening_dialogue"]=state.get("opening_dialogue",[])
        prior_operator=[row["line"] for row in prior if row["speaker"]=="Operator"]
        history_lines=state.get("operator_transcript",[])+prior_operator
        name=operator_name(history_lines+[user_content])
        context["operator_identity"]={"eli_name":"Eli","remote_person_reported_name":name}
        context["older_operator_reports"]=retained_operator_reports(state,prior)
        messages[-1]["content"]=json.dumps(context,ensure_ascii=False,separators=(",",":"))
        return messages

class NeutralIntelligenceCandidate(NeutralSceneCandidate):
    def __init__(self,backend,store,personality_path):
        super().__init__(backend,store,personality_path)
        self.original=IntelligenceContext(backend.original,store,personality_path.with_name("eli_grounded.json"))

    def _decide_goals(self, session_id, player_text, world, *, on_speech=None):
        # This prototype is exercised serially by the replay harness. Save only
        # the first six original dialogue entries; do not create a model summary.
        result=super()._decide_goals(session_id,player_text,world,on_speech=on_speech)
        with self._lock:
            state=self.store.load(session_id)
            opening=state.get("opening_dialogue",[])
            archive=state.get("operator_transcript",[])
            if not isinstance(archive,list):
                archive=[]
            state["operator_transcript"]=(archive+[player_text.strip()])[-32:]
            if len(opening)<6:
                state["opening_dialogue"]=[clean for turn in state.get("history",[])[:6]
                                           if (clean:=self._clean_turn(turn)) is not None]
            self.store.save(session_id,state)
        return result
