"""Neutral, evidence-bound reading of the speaker's latest message.

This is not Eli's internal monologue and has no authority to perform actions.
Only the current speaker's literal text may supply evidence for social change.
"""
from __future__ import annotations

import json

INTENTS = ("conversation", "physical_request", "unclear")
SIGNALS = ("neutral", "supportive", "hostile", "mixed")
PURPOSES = ("unchanged", "just_talking", "offering_help", "requesting_action", "other")

UNDERSTANDING_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(INTENTS)},
        "meaning": {"type": "string", "maxLength": 360},
        "social_signal": {"type": "string", "enum": list(SIGNALS)},
        "social_evidence": {"type": "string", "maxLength": 180},
        "claimed_purpose": {"type": "string", "enum": list(PURPOSES)},
        "purpose_evidence": {"type": "string", "maxLength": 180},
        "boundary": {"type": "string", "maxLength": 120},
    },
    "required": ["intent", "meaning", "social_signal", "social_evidence",
                 "claimed_purpose", "purpose_evidence", "boundary"],
    "additionalProperties": False,
}

LISTENER_INSTRUCTIONS = (
    "You are a neutral language interpreter, NOT either person in the story. "
    "Read the final message as the remote speaker's words to Eli. Earlier messages "
    "are context only. Resolve who owns or experiences each thing: 'I/my' in "
    "the final message refers to the remote speaker, 'you/your' refers to Eli. "
    "Summarize the actual meaning in third person, distinguishing reported "
    "claims from confirmed events. Do not decide if claims are credible, "
    "invent details, argue, roleplay, or write a reply. "
    "intent=physical_request only for a request for Eli to actually do something "
    "in the room, including indirect requests and ordered compound instructions. "
    "Greetings, personal introductions, offers of help, descriptions, "
    "hypotheticals and questions about existing knowledge are conversation. "
    "If uncertain whether the speaker wants a physical action, use unclear. "
    "Assess ONLY the current words, not Eli's mood or suspicions. A greeting, "
    "ordinary question, explanation or correction is neutral unless actual "
    "wording conveys support or hostility. Helpful encouragement or an offer "
    "of help is supportive; direct cruelty or a threat is hostile; both is mixed. "
    "For a nonneutral social_signal, copy the exact supporting words from the "
    "current message as social_evidence; otherwise use an empty string. "
    "claimed_purpose records only an explicit stated purpose or actual action "
    "request, with an exact supporting quote; otherwise unchanged. "
    "boundary is an exact quote of a restriction the SPEAKER explicitly states, "
    "or empty. Return just the requested JSON."
)


def listener_messages(history, player_text):
    # Encode dialogue as data instead of having the neutral interpreter
    # inherit the character's chat role or private emotional state.
    context = [{"speaker": "remote speaker" if turn["role"] == "user" else "Eli",
                "text": turn["content"]} for turn in history[-8:]]
    return [{"role": "system", "content": LISTENER_INSTRUCTIONS},
            {"role": "user", "content": json.dumps(
                {"earlier_dialogue": context, "current_remote_speaker_message": player_text},
                ensure_ascii=False, separators=(",", ":"))}]


def normalize_reading(raw, player_text):
    if not isinstance(raw, dict):
        raise ValueError("Expected a neutral interpretation object")
    if raw.get("intent") not in INTENTS:
        raise ValueError("Invalid neutral intent")
    meaning = raw.get("meaning")
    if not isinstance(meaning, str) or not meaning.strip() or len(meaning) > 360:
        raise ValueError("Missing or invalid neutral meaning")
    def quoted(value, limit):
        return (value if isinstance(value, str) and value.strip() and
                len(value) <= limit and value in player_text else "")
    signal = raw.get("social_signal")
    evidence = quoted(raw.get("social_evidence"), 180)
    if signal not in SIGNALS or not evidence:
        signal, evidence = "neutral", ""
    purpose = raw.get("claimed_purpose")
    purpose_evidence = quoted(raw.get("purpose_evidence"), 180)
    if (purpose not in PURPOSES or not purpose_evidence or
            (purpose == "requesting_action" and raw["intent"] == "conversation")):
        purpose, purpose_evidence = "unchanged", ""
    return {"intent": raw["intent"], "meaning": meaning.strip(), "social_signal": signal,
            "social_evidence": evidence, "claimed_purpose": purpose,
            "purpose_evidence": purpose_evidence, "boundary": quoted(raw.get("boundary"), 120)}


def social_appraisal(reading):
    # Model-authored semantic reading, bounded by exact source evidence.
    # Fear already exists; ordinary conversation does not automatically
    # compound it. A supportive turn is not proof of honesty or safety.
    signal = reading["social_signal"]
    trust, stress, anger = {"neutral": (0, 0, 0), "supportive": (1, 0, 0),
                           "hostile": (-1, 1, 1), "mixed": (0, 0, 0)}[signal]
    return {"trust": trust, "stress": stress, "anger": anger,
            "claimed_purpose": reading["claimed_purpose"],
            "boundary_update": reading["boundary"]}
