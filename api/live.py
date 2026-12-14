"""The live run the UI watches: the simulator and the agents stepping hour by hour in a thread.

Proposals that need approval wait for a person to approve them in the UI; nothing is approved
automatically here.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from agent.email_relay import EmailRelay
from agent.orchestrator import Orchestrator
from agent.tools import Tools
from db.connection import connect
from evals.catalog import shuffled
from sim.counterparts import Counterparts
from sim.scenario import Scenario, load
from sim.world import World

SCENARIOS_DIR = Path(__file__).parent.parent / "sim" / "scenarios"
MAX_SPEED = 24.0  # simulated hours per real second
SHUFFLE = "shuffle"  # a random problem, its answer kept here until a person reveals it


def scenarios() -> dict[str, Scenario]:
    return {p.stem: load(p) for p in sorted(SCENARIOS_DIR.glob("*.yaml"))}


def default_jump(scenario: Scenario) -> int:
    """Start a couple of hours before the last cause begins, so the demo opens on the action."""
    if not scenario.injections:
        return 24
    return max(0, max(i.start_hour for i in scenario.injections) - 2)


@dataclass
class LiveState:
    run_id: int | None
    scenario: str | None
    paused: bool
    speed: float
    finished: bool
    version: int
    error: str | None
    # A shuffled run's answer, given only once a person asks for it or the run ends.
    answer: str | None = None


class LiveRun:
    def __init__(self, test_db: bool = False):
        self.test_db = test_db
        self._lock = threading.Lock()
        self._step_lock = threading.Lock()  # held while an hour is being simulated
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.run_id: int | None = None
        self.scenario: str | None = None
        self.paused = False
        self.speed = 1.0
        self.finished = False
        self.version = 0
        self.error: str | None = None
        self._answer: str | None = None
        self.revealed = False

    def state(self) -> LiveState:
        with self._lock:
            answer = self._answer if (self.revealed or self.finished) else None
            return LiveState(
                self.run_id, self.scenario, self.paused, self.speed, self.finished,
                self.version, self.error, answer,
            )  # fmt: skip

    def start(self, name: str, speed: float, jump_to_hour: int | None) -> int:
        if name == SHUFFLE:
            scenario, answer = shuffled(secrets.randbelow(10**9))
        else:
            scenario, answer = scenarios()[name], None
        self.stop()
        ready = threading.Event()
        with self._lock:
            self.run_id, self.scenario, self.error = None, name, None
            self._answer, self.revealed = answer, False
            self.paused, self.finished = False, False
            self.speed = min(max(speed, 0.1), MAX_SPEED)
        jump = default_jump(scenario) if jump_to_hour is None else jump_to_hour
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, args=(scenario, jump, self._stop, ready), daemon=True
        )
        self._thread.start()
        ready.wait(timeout=120)
        if self.run_id is None:
            raise RuntimeError(self.error or "live run did not start")
        return self.run_id

    def reveal(self) -> None:
        """A person asked for a shuffled run's answer (the agents never read live state)."""
        with self._lock:
            self.revealed = True
            self.version += 1

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10)

    def control(self, paused: bool | None = None, speed: float | None = None) -> None:
        """Pause, resume or change speed. Pausing returns only once no hour is mid-step."""
        with self._lock:
            if paused is not None:
                self.paused = paused
            if speed is not None:
                self.speed = min(max(speed, 0.1), MAX_SPEED)
            self.version += 1
        if paused:
            with self._step_lock:
                pass

    def nudge(self) -> None:
        """Something changed outside the loop (an approval): tell the UI to refetch."""
        self._bump()

    def _bump(self) -> None:
        with self._lock:
            self.version += 1

    def _loop(self, scenario: Scenario, jump: int, stop: threading.Event, ready: threading.Event):
        try:
            with connect(test=self.test_db) as conn:
                world = World(scenario, conn)
                counterparts = Counterparts(conn, world, llm=True)
                tools = Tools(conn, world.run_id, world, counterparts, EmailRelay.from_env())
                orch = Orchestrator(conn, world.run_id, tools)
                if jump:
                    world.step(jump)
                counterparts.tick()
                orch.tick()
                with self._lock:
                    self.run_id = world.run_id
                    self.version += 1
                ready.set()
                while not world.done and not stop.is_set():
                    started = time.monotonic()
                    with self._step_lock:
                        if self.paused:
                            stepped = False
                        else:
                            world.step(1)
                            counterparts.tick()
                            orch.tick()
                            stepped = True
                    if not stepped:
                        time.sleep(0.1)
                        continue
                    self._bump()
                    wait = 1 / self.speed - (time.monotonic() - started)
                    if wait > 0:
                        stop.wait(wait)
                with self._lock:
                    self.finished = world.done
                    self.version += 1
        except Exception as e:  # surface the failure to the UI instead of dying silently
            with self._lock:
                self.error = f"{type(e).__name__}: {e}"
                self.version += 1
            ready.set()
