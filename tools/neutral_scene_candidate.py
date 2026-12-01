"""Compatibility import for the isolated real-GGUF experiment and replay tool.

The shipped runtime implementation lives in ai_bridge.neutral_scene.
"""
from ai_bridge.neutral_scene import (
    ACTION_ONLY_CONTRACT,
    SCENE_CONTRACT,
    NeutralSceneAgent,
    NeutralSceneBackend,
    NeutralSceneCandidate,
    is_explicit_physical_request,
    requested_flashlight_state,
    remove_unrequested_flashlight_state_claim,
)

__all__ = [
    "ACTION_ONLY_CONTRACT",
    "SCENE_CONTRACT",
    "NeutralSceneAgent",
    "NeutralSceneBackend",
    "NeutralSceneCandidate",
    "is_explicit_physical_request",
    "requested_flashlight_state",
    "remove_unrequested_flashlight_state_claim",
]
