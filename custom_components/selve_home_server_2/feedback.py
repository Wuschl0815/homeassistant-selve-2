"""Conservative position feedback for Commeo receivers and their groups."""

from typing import Any

from .server import SelveStates

MOTOR_ETYPES = frozenset(range(8))

# Polls without any data a confirmed position survives, about five minutes.
MAX_BLANKS = 10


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
    if state.get("refreshing"):
        return None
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


def is_blank(state) -> bool:
    """The gateway answers like this while it collects its states again."""
    return state.get("timeout") == 0 and all(
        state.get(key) == "-" for key in ("position", "run_state", "flags")
    )


def direction(state) -> str | None:
    """Return the reported movement. SELVE uses 1 for up and 2 for down."""
    if position_issue(state) != "moving":
        return None
    return "opening" if state["run_state"] == 1 else "closing"


def position(state):
    return None if position_issue(state) else 100 - state["position"]


class Feedback:
    """Per-gateway evidence. Never turn a requested position into feedback.

    After losing its states the gateway reports every receiver as fully open (zero)
    until it hears from the motor again, and may keep that value for good.
    A zero is therefore checked against what was known before.
    """

    def __init__(self):
        self.last: dict[str, int] = {}
        self.uncertain: set[str] = set()
        self.moving: set[str] = set()
        self.pending: set[str] = set()
        # Receivers the gateway has reset to its default since the last evidence.
        self.resets: set[str] = set()
        # Receivers keeping their confirmed position despite a default zero.
        self.held: set[str] = set()
        # Polls without any data since the last evidence.
        self.blanks: dict[str, int] = {}
        # Matching polls after a zero that arrived without any movement.
        self.doubted: dict[str, int] = {}
        # Last observed movement, 1 for up and 2 for down.
        self.heading: dict[str, int] = {}
        # End position measured by the latest report of the current movement.
        self.arrived: dict[str, int] = {}
        # Expected position after a loss and the reports that fit so far.
        self.baseline: dict[str, tuple[int, int]] = {}
        # Last nonzero position reported while uncertain.
        self.settled: dict[str, int] = {}

    def command_started(self, states: SelveStates, sid: str):
        """A command may reach the motor even if the gateway never replies."""
        device = states[sid]
        if is_motor(device):
            motors = (device,)
        elif device["type"] == "SGROUP":
            motors = members_of(states, sid)
        else:
            return
        for motor in motors:
            receiver = motor["sid"]
            self.pending.add(receiver)
            self.held.discard(receiver)
            self.doubted.pop(receiver, None)
            self.arrived.pop(receiver, None)
            self.baseline.pop(receiver, None)
            self.settled.pop(receiver, None)

    def lost(self, sid: str):
        """Remember what a receiver should report if nothing has changed."""
        if sid in self.baseline:
            self.baseline[sid] = (self.baseline[sid][0], 0)
        elif sid not in self.uncertain:
            if sid in self.moving:
                # Only a rising shutter can be expected to end fully open.
                if self.heading.get(sid) == 1:
                    self.baseline[sid] = (0, 0)
            elif sid not in self.pending and sid in self.last:
                self.baseline[sid] = (self.last[sid], 0)
        self.blanks.pop(sid, None)
        self.doubted.pop(sid, None)
        self.settled.pop(sid, None)
        self.arrived.pop(sid, None)
        self.held.discard(sid)
        self.uncertain.add(sid)
        self.moving.discard(sid)

    def reset(self, sid: str):
        """The gateway announced its default instead of a measured position."""
        self.resets.add(sid)
        self.doubted.pop(sid, None)
        self.arrived.pop(sid, None)

    def doubt(self, sid: str) -> bool:
        """Let polls confirm a zero if a closed idle shutter cannot have moved."""
        if (
            self.last.get(sid, 0) == 0
            or sid in self.uncertain | self.moving | self.pending | self.held
        ):
            return False
        self.doubted.setdefault(sid, 0)
        return True

    def _unexpected_zero(self, sid):
        return (
            self.last.get(sid, 0) != 0 or sid in self.moving or sid in self.pending
        ) and sid not in self.held

    def retried(self, states: SelveStates):
        """Distrust an unconfirmed zero if the previous request had failed."""
        for sid, device in states.items():
            if (
                is_motor(device)
                and device["state"].get("position") == 0
                and self._unexpected_zero(sid)
                # An announced default is handled when it is observed.
                and not (
                    sid in self.resets
                    and sid not in self.moving
                    and sid not in self.pending
                )
            ):
                self.lost(sid)

    def poll(self, states: SelveStates, conflicts: set[str]):
        for sid in self.last.keys() - states.keys():
            self.lost(sid)
        for sid, device in states.items():
            if is_motor(device):
                self.observe(sid, device["state"], conflict=sid in conflicts)

    def _bridge(self, sid, state) -> bool:
        """Keep the confirmed position of an idle receiver for a short time."""
        if (
            not is_blank(state)
            or sid not in self.last
            or sid in self.uncertain | self.moving | self.pending
            or self.blanks.get(sid, 0) >= MAX_BLANKS
        ):
            return False
        self.blanks[sid] = self.blanks.get(sid, 0) + 1
        state.update(refreshing=True, position=self.last[sid], run_state=0)
        return True

    def _accept(self, sid, value, fresh=False):
        # A cached value does not prove that a command has been carried out.
        if fresh or sid in self.moving or value != self.last.get(sid):
            self.pending.discard(sid)
        self.blanks.pop(sid, None)
        self.doubted.pop(sid, None)
        self.baseline.pop(sid, None)
        self.settled.pop(sid, None)
        self.arrived.pop(sid, None)
        self.heading.pop(sid, None)
        self.last[sid] = value
        self.uncertain.discard(sid)
        self.moving.discard(sid)

    def _fits(self, sid, state) -> bool:
        """Count a zero that agrees with the state before the loss."""
        if any(state.get(key) not in (None, 100) for key in ("current", "target")):
            self.baseline.pop(sid, None)
        if sid not in self.baseline:
            return False
        expected, count = self.baseline[sid]
        if expected != 0 and sid not in self.resets:
            return False
        self.baseline[sid] = (expected, count + 1)
        return count + 1 >= 2

    def observe(
        self, sid, state, *, fresh=False, conflict=False, partial=False, reported=True
    ):
        """Judge a report. Only a fresh one carries a newly measured position."""
        state.pop("uncertain", None)
        state.pop("refreshing", None)
        if self._bridge(sid, state):
            return
        issue = position_issue(state)
        if issue == "moving":
            self.baseline.pop(sid, None)
            self.settled.pop(sid, None)
            self.held.discard(sid)
            self.resets.discard(sid)
            self.uncertain.discard(sid)
            self.blanks.pop(sid, None)
            self.doubted.pop(sid, None)
            self.moving.add(sid)
            self.heading[sid] = state["run_state"]
            value = state.get("position")
            if fresh and value in (0, 100):
                self.arrived[sid] = value
            elif self.arrived.get(sid) != value:
                self.arrived.pop(sid, None)
            return
        if issue:
            self.lost(sid)
            return
        # Some motors briefly turn back at the end stop. The stop report then
        # omits the position because it was already measured before.
        if (
            not conflict
            and sid in self.moving
            and self.arrived.get(sid) == state["position"]
        ):
            self._accept(sid, state["position"], True)
            return
        # A stop, timeout clear or flags-only packet contains no new
        # evidence for the position cached before movement or an outage.
        if partial and not reported and (sid in self.moving or sid in self.uncertain):
            if any(state.get(key) not in (None, 100) for key in ("current", "target")):
                self.baseline.pop(sid, None)
            state["uncertain"] = "awaiting_confirmation"
            return
        value = state["position"]
        if conflict:
            self.lost(sid)
            self.baseline.pop(sid, None)
            state["uncertain"] = "conflicting_reports"
            return
        if fresh or value != 0:
            if not fresh and sid in self.uncertain and value != self.last.get(sid):
                # A changed position counts once two reports agree on it.
                self.baseline.pop(sid, None)
                confirmed = self.settled.get(sid) == value
                self.settled[sid] = value
                if not confirmed:
                    state["uncertain"] = "awaiting_confirmation"
                    return
            self.held.discard(sid)
            self.resets.discard(sid)
            self._accept(sid, value, fresh)
            return
        self.settled.pop(sid, None)
        if sid not in self.uncertain and self._unexpected_zero(sid):
            if sid in self.moving:
                doubtful = self.heading.get(sid) != 1
            else:
                doubtful = sid in self.resets
            if doubtful and (sid in self.moving or sid in self.pending):
                self.lost(sid)
            elif not doubtful and sid in self.blanks:
                # Nothing tells a real movement from a forgotten position.
                self.lost(sid)
            elif doubtful:
                self.held.add(sid)
            elif self.doubted.get(sid) == 0:
                self.doubted[sid] = 1
                state.update(refreshing=True, position=self.last[sid])
                return
        if sid in self.uncertain:
            if not self._fits(sid, state):
                state["uncertain"] = "awaiting_confirmation"
                return
            if expected := self.baseline[sid][0]:
                self._accept(sid, expected)
                self.held.add(sid)
        if sid in self.held:
            state["position"] = self.last[sid]
            return
        self._accept(sid, 0)
