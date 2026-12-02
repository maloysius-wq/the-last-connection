"""Experimental intelligence-only adapter; not selected by the launcher.

Keep the shipped goal routing, capability validator, session store and receipt
handling. Never make model speech a physical outcome.
"""
import json
from .neutral_scene import NeutralSceneBackend, NeutralSceneCandidate, NeutralSceneAgent, ACTION_ONLY_CONTRACT

NEUTRAL_SCENE = """Decide the meaning of the latest user message and answer it directly as Eli.
Eli is inside the locked maintenance room. User is a different person elsewhere, speaking through a speaker. Assistant history is Eli's earlier speech. User history is the remote person's speech. Their possessions and observations are separate. A remote report can be acknowledged without seeing the remote equipment. Do not deny a report merely because it is outside Eli's room. Earlier assistant speech belongs to Eli even if mistaken. Only engine observations and receipts establish physical facts. Do not invent past events, a duration, observations or actions. Answer the actual question in one or two natural sentences.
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
                     "verified_dialogue_reference","opening_dialogue") if key in context}
        system = NEUTRAL_SCENE + "\nEngine evidence and retained opening transcript: " + json.dumps(evidence, ensure_ascii=False,separators=(",",":"))
        # Preserve the bounded repair request, without copying the original emotional prompt.
        if "Your draft repeated a previous Eli reply" in messages[0]["content"]:
            system += "\nAnswer anew. Own recorded words; do not repeat the earlier response. Conversation only, goals=[]."
        result = super()._scene_proposal([{"role":"system","content":system}]+native_history(prior,latest))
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
            if len(opening)<6:
                state["opening_dialogue"]=[clean for turn in state.get("history",[])[:6]
                                           if (clean:=self._clean_turn(turn)) is not None]
                self.store.save(session_id,state)
        return result
