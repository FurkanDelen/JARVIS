"""
JARVIS CORE — Terminal State Guard
====================================
Prevents COMPLETED / READY_FOR_USE from regressing to FAILED.

Rules:
  COMPLETED    → cannot become FAILED / RUNNING / PAUSED / CANCELLED
  READY_FOR_USE → cannot become anything else (fully terminal)

Usage:
  from core.terminal_state_guard import is_transition_allowed, assert_transition

  if not is_transition_allowed(old_state, new_state):
      raise TerminalStateViolation(old_state, new_state)
"""
from __future__ import annotations

# States that can NEVER transition to any other state
_FULLY_TERMINAL = {"READY_FOR_USE"}

# States that can only transition to a subset of states
_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "IDLE":          {"RUNNING", "IDLE"},
    "RUNNING":       {"COMPLETED", "FAILED", "PAUSED", "CANCELLED"},
    "PAUSED":        {"RUNNING", "CANCELLED"},
    "COMPLETED":     {"READY_FOR_USE"},   # only forward — cannot fail after complete
    "FAILED":        {"RUNNING", "IDLE"},  # allow retry from FAILED
    "CANCELLED":     {"RUNNING", "IDLE"},
    "READY_FOR_USE": set(),               # fully terminal — no transitions
}


class TerminalStateViolation(Exception):
    """Raised when a state transition is illegal."""
    def __init__(self, from_state: str, to_state: str):
        self.from_state = from_state
        self.to_state = to_state
        super().__init__(
            f"Illegal state transition: {from_state} → {to_state}. "
            f"COMPLETED/READY_FOR_USE are terminal states and cannot regress."
        )


def is_transition_allowed(from_state: str, to_state: str) -> bool:
    """
    Returns True if transition from_state → to_state is legal.
    Unknown states are treated permissively (return True) to avoid
    breaking legacy code.
    """
    from_state = (from_state or "").upper()
    to_state   = (to_state   or "").upper()

    # Same state is always allowed (no-op)
    if from_state == to_state:
        return True

    allowed = _ALLOWED_TRANSITIONS.get(from_state)
    if allowed is None:
        # Unknown from_state — be permissive
        return True

    return to_state in allowed


def assert_transition(from_state: str, to_state: str) -> None:
    """
    Raises TerminalStateViolation if the transition is illegal.
    Call this before any state mutation.
    """
    if not is_transition_allowed(from_state, to_state):
        raise TerminalStateViolation(from_state, to_state)


def safe_transition(current_state: str, requested_state: str,
                    fallback: str = None) -> str:
    """
    Returns the new state if transition is legal, otherwise returns
    current_state (or fallback if provided). Never raises.
    """
    if is_transition_allowed(current_state, requested_state):
        return requested_state
    return fallback if fallback is not None else current_state
