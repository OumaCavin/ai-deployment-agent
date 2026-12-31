"""The live progress of a deployment.

A deployment takes time, and the reader of the portal watches it while
it happens: the phase it is in, how long the phase took, and what the
commands printed. The progress is a small record of its own, and it
travels with the job, so the portal can read the deployment as it
happens without asking the agent to run anything again.

The record is written by the thread that runs the deployment and read by
the thread that answers the portal, so it keeps a lock around every
change it makes.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# The states of a phase. A phase that is pending has not started, a
# phase that is running is under way, a phase that is done worked, and a
# phase that failed did not. The portal paints every state with the
# colour of the decision it is.
PENDING = "pending"
RUNNING = "running"
DONE = "done"
FAILED = "failed"

# The log of a deployment is bounded. A build that prints for an hour
# must not fill the memory of the agent, so the oldest lines go first.
MAX_LOG_LINES = 500


def moment() -> datetime:
    """Return the moment of now, in UTC."""
    return datetime.now(timezone.utc)


def stamp(value: datetime) -> str:
    """Return a moment of time the way the records carry it."""
    return value.astimezone(timezone.utc).isoformat()


def clock(value: datetime) -> str:
    """Return the time of a moment the way a build log writes it."""
    return value.strftime("%H:%M:%S.") + f"{value.microsecond // 1000:03d}"


@dataclass
class Phase:
    """One phase of a deployment."""

    name: str
    command: str = ""
    state: str = PENDING
    started_at: str = ""
    finished_at: str = ""
    duration_ms: int = 0
    detail: str = ""
    began: datetime | None = None
    ended: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the phase as the portal reads it.

        A phase that is under way shows how long it has been running, so
        the clock of the agent is the only clock the reader needs.
        """
        duration = self.duration_ms
        if self.state == RUNNING and self.began:
            duration = int((moment() - self.began).total_seconds() * 1000)
        return {
            "name": self.name,
            "command": self.command,
            "state": self.state,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": duration,
            "detail": self.detail,
            "clock": clock(self.began) if self.began else "",
        }


@dataclass
class Progress:
    """The progress of a deployment, as the reader watches it."""

    state: str = RUNNING
    started_at: str = ""
    finished_at: str = ""
    phases: list[Phase] = field(default_factory=list)
    log: list[dict[str, str]] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    began: datetime | None = None

    def __post_init__(self) -> None:
        if self.began is None:
            self.began = moment()
        if not self.started_at:
            self.started_at = stamp(self.began)

    # -- the phases -------------------------------------------------------

    def add_phase(self, name: str, command: str = "") -> Phase:
        """Name a phase that will run, and return it."""
        with self.lock:
            phase = Phase(name=name, command=command)
            self.phases.append(phase)
            return phase

    def start(self, name: str, command: str = "") -> Phase:
        """Mark a phase as under way."""
        with self.lock:
            phase = self._phase(name)
            phase.state = RUNNING
            phase.began = moment()
            phase.started_at = stamp(phase.began)
            if command:
                phase.command = command
            self._write(f"{phase.name}...")
            return phase

    def finish(self, name: str, state: str = DONE, detail: str = "") -> Phase:
        """Mark a phase as done, or as failed."""
        with self.lock:
            phase = self._phase(name)
            phase.state = state
            phase.ended = moment()
            phase.finished_at = stamp(phase.ended)
            phase.detail = detail
            if phase.began:
                phase.duration_ms = int(
                    (phase.ended - phase.began).total_seconds() * 1000
                )
            if state == FAILED:
                reason = detail or "the command failed"
                self._write(f"Failure: {phase.name}: {reason}", "error")
            else:
                self._write(f"Success: {phase.name}")
            return phase

    def _phase(self, name: str) -> Phase:
        """Return the phase of the name, and make it when it is new."""
        for phase in self.phases:
            if phase.name == name:
                return phase
        phase = Phase(name=name)
        self.phases.append(phase)
        return phase

    # -- the log ----------------------------------------------------------

    def note(self, text: str, level: str = "info") -> None:
        """Write one line in the log of the deployment."""
        with self.lock:
            self._write(text, level)

    def command(self, command: str) -> None:
        """Write the command that runs, the way a shell writes it."""
        self.note(f"$ {command}")

    def output(self, text: str) -> None:
        """Write what a command printed, one line at a time."""
        for line in (text or "").splitlines():
            line = line.rstrip()
            if line:
                self.note(line, "output")

    def _write(self, text: str, level: str = "info") -> None:
        """Append one line to the log, and keep the log bounded."""
        now = moment()
        self.log.append(
            {
                "at": stamp(now),
                "clock": clock(now),
                "text": str(text),
                "level": level,
            }
        )
        while len(self.log) > MAX_LOG_LINES:
            self.log.pop(0)

    # -- the whole of it --------------------------------------------------

    def fail_running(self, detail: str = "") -> None:
        """Mark every phase that is under way as failed.

        A deployment that stopped in the middle of a phase leaves that
        phase behind, and a phase that never ends is a phase that never
        worked.
        """
        with self.lock:
            for phase in self.phases:
                if phase.state != RUNNING:
                    continue
                phase.state = FAILED
                phase.ended = moment()
                phase.finished_at = stamp(phase.ended)
                phase.detail = detail or phase.detail
                if phase.began:
                    phase.duration_ms = int(
                        (phase.ended - phase.began).total_seconds() * 1000
                    )

    def finish_deployment(self, state: str = DONE) -> None:
        """Mark the deployment as over, and say how it ended."""
        with self.lock:
            self.state = state
            self.finished_at = stamp(moment())

    def elapsed_ms(self) -> int:
        """Return how long the deployment has been running, in milliseconds."""
        with self.lock:
            if self.began is None:
                return 0
            if self.state == RUNNING:
                return int((moment() - self.began).total_seconds() * 1000)
            # The deployment is over: the time it took is the time
            # between its first phase and its last one.
            ends = [phase.ended for phase in self.phases if phase.ended]
            if ends:
                return int((max(ends) - self.began).total_seconds() * 1000)
            return int((moment() - self.began).total_seconds() * 1000)

    def as_dict(self) -> dict[str, Any]:
        """Return the progress as the portal reads it."""
        with self.lock:
            return {
                "state": self.state,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "elapsed_ms": self.elapsed_ms(),
                "phases": [phase.as_dict() for phase in self.phases],
                "log": list(self.log),
            }
