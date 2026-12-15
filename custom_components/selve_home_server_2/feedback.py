"""Conservative position feedback for Commeo receivers and their groups."""

from typing import Any

from .server import SelveStates

MOTOR_ETYPES = frozenset(range(8))


def is_motor(device):
    return (
        device["type"] == "CM"
        and device["deviceType"] == "00"
        and device["eType"] in MOTOR_ETYPES
    )


def members_of(states, sid):
    """The gateway concatenates two-digit group IDs, including overlaps."""
    for dev in states.values():
        groups = dev.get("group")
        if (
            is_motor(dev)
            and isinstance(groups, str)
            and len(groups) % 2 == 0
            and sid in (groups[i : i + 2] for i in range(0, len(groups), 2))
        ):
            yield dev


def position_issue(state: dict[str, Any]) -> str | None:
    """Reject malformed values before applying the SELVE-to-HA inversion."""
    flags = state.get("parsed_flags")
    if (
        state.get("timeout") != 0
        or flags is None
        or flags["timeout"]
        or flags["cc_timeout"]
    ):
        return "missing_feedback"
    if state.get("run_state") in (1, 2):
        return "moving"
    if state.get("run_state") != 0:
        return "missing_feedback"
    position = state.get("position")
    if type(position) is not int or not 0 <= position <= 100:
        return "missing_feedback"
    return state.get("uncertain")


def position(state):
    return None if position_issue(state) else 100 - state["position"]


class Feedback:
    """Per-gateway evidence. Never turn a requested position into feedback."""

    def __init__(self):
        self.last: dict[str, int] = {}
        self.uncertain: set[str] = set()
        self.moving: set[str] = set()

    def lost(self, sid: str):
        self.uncertain.add(sid)
        self.moving.discard(sid)

    def poll(self, states: SelveStates, conflicts: set[str]):
        for sid in self.last.keys() - states.keys():
            self.lost(sid)
        for sid, device in states.items():
            if is_motor(device):
                self.observe(sid, device["state"], conflict=sid in conflicts)

    def observe(
        self, sid, state, *, fresh_position=False, conflict=False, partial=False
    ):
        state.pop("uncertain", None)
        issue = position_issue(state)
        if issue == "moving":
            self.moving.add(sid)
            return
        if issue:
            self.lost(sid)
            return
        # A stop, timeout clear or flags-only packet contains no new
        # evidence for the position cached before movement or an outage.
        if (
            partial
            and not fresh_position
            and (sid in self.moving or sid in self.uncertain)
        ):
            state["uncertain"] = "awaiting_confirmation"
            return
        value = state["position"]
        if conflict:
            self.lost(sid)
            state["uncertain"] = "conflicting_reports"
            return
        # Repeated apparent fully-open reset values after an outage are not
        # independent evidence. Wait for a position event or observed motion.
        if (
            sid in self.uncertain
            and not fresh_position
            and sid not in self.moving
            and (value != self.last.get(sid) or value == 0)
        ):
            state["uncertain"] = "awaiting_confirmation"
            return
        self.last[sid] = value
        self.uncertain.discard(sid)
        self.moving.discard(sid)
