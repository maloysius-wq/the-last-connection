"""Compatibility boundary for the exact November 23 model-facing code.

The frozen archive is deliberately unmodified. The modern engine still owns
authorization, ordered goal validation, confirmed receipts and save handling.
This is a recovery profile, not an assertion of proven model quality.
"""
from __future__ import annotations

import time
import http.client
from pathlib import Path

from .agent import Agent, LlamaCppBackend, BackendUnavailable, Decision
from .goals import validate_goals, GoalRejected, remove_satisfied_compound_goals
from .recovery_54b8 import agent as historical

RECOVERY_COMMIT = "54b8befb34d4ad806800132c8998c4acf35228c2"
RECOVERY_PROFILE = "nov23_recovery"
EXACT_PROFILE = "nov23_exact"


class GroundedHistoricalAgent(historical.Agent):
    """Keep the historical prompt builder; remove two privileged world labels.

    Only the two static system-context labels change. Player words, earlier
    dialogue, physical evidence, instructions and schema are not rewritten.
    """
    def _messages(self, *args, **kwargs):
        messages = super()._messages(*args, **kwargs)
        context = messages[0]["content"]
        context = context.replace(
            '"you_are":"Eli physically INSIDE the maintenance room shown on camera"',
            '"you_are":"Eli physically INSIDE the maintenance room"', 1)
        context = context.replace(
            '"speaker_is":"remote person speaking through surveillance terminal"',
            '"speaker_is":"unknown voice reaching your room through a speaker"', 1)
        messages[0]["content"] = context
        return messages


class RecoveryBackend(LlamaCppBackend):
    """Delegate the actual planning HTTP request to the archived backend."""
    def __init__(self, endpoint="http://127.0.0.1:8877/v1/chat/completions", model="tlc-eli",
                 *, exact_context=False):
        super().__init__(endpoint=endpoint, model=model, streaming=False,
                         compact=False, canonical_streaming=False, separate_understanding=False)
        self.original = historical.LlamaCppBackend(endpoint=endpoint, model=model)
        self.exact_context = exact_context
        self.profile = EXACT_PROFILE if exact_context else RECOVERY_PROFILE

    def plan_goals(self, messages, *, on_speech=None):
        try:
            return self.original.plan_goals(messages)
        except historical.BackendUnavailable as exc:
            raise BackendUnavailable(str(exc), category="historical_backend",
                                     detail=type(exc.__cause__).__name__) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise BackendUnavailable("Historical model connection interrupted",
                                     category="transport", detail=type(exc).__name__) from exc


class RecoveryAgent(Agent):
    """Restore the old input and model behavior, retain current engine protection."""

    def __init__(self, backend, store, personality_path: Path):
        # The byte-identical archive is still available for explicit A/B.
        # Normal gameplay uses the same planner with only the knowledge leak removed.
        persona = personality_path.with_name(
            "eli_54b8.json" if backend.exact_context else "eli_grounded.json")
        original_type = historical.Agent if backend.exact_context else GroundedHistoricalAgent
        self.original = original_type(backend.original, store, persona)
        # Both planning and modern outcome speech use the same persona.
        super().__init__(backend, store, persona)

    def _decide_goals(self, session_id, player_text, world, *, on_speech=None):
        with self._lock:
            state = self.store.load(session_id)
            state["pending_turn_events"] = []
            state["turn_goals"] = []
            state.pop("goal_start_conditions", None)
            state.pop("requested_goal_target", None)
            self.store.trace(session_id, "player_input", {
                "text": player_text, "actor_at": world.get("actor_at"),
                "inventory": world.get("inventory", []),
                "visible_objects": list(world.get("objects", {})),
                "power": world.get("lights_on"), "flashlight": world.get("flashlight_on"),
                "door_unlocked": world.get("door_unlocked"), "planner": self.backend.profile,
            })
            # Historical first-room context and one historical model call.
            # The old context assumes Eli is inside: after verified escape use
            # the modern non-goal conversation context, not a false room premise.
            messages = (self.original._messages(state, player_text, goal=True, world=world)
                        if not world.get("escaped") else
                        self._messages(state, player_text, dialogue=True, world=world))
            started = time.monotonic()
            try:
                if world.get("escaped"):
                    raw = {"kind": "conversation", "goals": [],
                           "emotion": "cautious", "speech": self.backend.converse(messages)}
                else:
                    raw = self.backend.plan_goals(messages)
            except BackendUnavailable as exc:
                self.store.trace(session_id, "goal_model_error", {
                    "category": exc.category, "detail": exc.detail,
                    "message": str(exc), "actions": [], "profile": self.backend.profile})
                raise
            elapsed = round((time.monotonic() - started) * 1000)
            self.store.trace(session_id, "goal_model_proposal", {
                "proposal": raw, "inference_ms": elapsed, "prompt_chars": sum(
                    len(message["content"]) for message in messages),
                "prompt_messages": len(messages), "wire_format": "historical_54b8",
                "streaming": False, "route": self.backend.profile,
                "source_commit": RECOVERY_COMMIT,
                "knowledge_context": "archived" if self.backend.exact_context else "firsthand_only"})
            if self.backend.profile == "neutral_scene_dualpass":
                self.store.trace(session_id, "neutral_scene_planner_trace",
                                 self.backend.last_plan_trace)
            raw = raw if isinstance(raw, dict) else {}
            kind, goals = raw.get("kind"), raw.get("goals")
            emotion = raw.get("emotion")
            if not isinstance(emotion, str) or emotion not in historical.EMOTION_SET:
                emotion = "cautious"
            candidate = raw.get("speech") if isinstance(raw.get("speech"), str) else ""
            actions = ()
            issue = ""
            if kind == "action":
                try:
                    # Current capability, clue provenance, door and terminal
                    # ordering checks; NEVER use the weaker historical validator.
                    actions = remove_satisfied_compound_goals(
                        validate_goals(goals, world, player_text, state.get("facts", [])), world)
                except GoalRejected as exc:
                    issue = str(exc)
            elif kind not in ("conversation", "clarify") or goals != []:
                issue = "The local model did not return a usable intent"
            if issue:
                result = Decision("", "wait", "", emotion, status="Goal not executed: " + issue)
            elif actions:
                intro = self._safe_live_action_acknowledgment(candidate, actions)
                first = actions[0]
                result = Decision(intro, first["action"], first["target"],
                                  emotion, first["argument"], actions)
                state["requested_goal_target"] = actions[-1]["target"]
                state["goal_start_conditions"] = self._physical_conditions(world)
                state["turn_goals"] = list(actions)
            else:
                # Retain the current physical-claim filter, but do not run a
                # second model repair, social appraisal or agency intervention.
                speech = self._ground_dialogue(candidate, world, state, player_text,
                                               allow_fallback=False)
                result = Decision(speech, "wait", "", emotion)
            prior = [clean for turn in state.get("history", [])[-22:]
                     if (clean := self._clean_turn(turn)) is not None]
            entries = [{"role": "user", "content": player_text.strip()}]
            if result.speech:
                entries.append({"role": "assistant", "content": result.speech})
            state["history"] = (prior + entries)[-24:]
            self.store.save(session_id, state)
            self.store.trace(session_id, "goal_decision", {
                "actions": list(actions), "speech": result.speech, "status": result.status,
                "validation_issue": issue, "inference_ms": elapsed,
                "model_calls": getattr(self.backend, "last_model_calls", 2 if raw.get("scene_writer") else 1),
                "profile": self.backend.profile, "source_commit": RECOVERY_COMMIT,
                "structured_social_appraisal": False,
            })
            return result
