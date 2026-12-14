"""Langfuse tracing for every Claude call (and one span per orchestrator hour).

Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set (LANGFUSE_HOST is optional; the
default is Langfuse Cloud). When off, every helper here is a no-op. When on, a tracing failure
(Langfuse down, bad keys, an SDK error) logs a warning and the run carries on: tracing must never
change what the agents do. Keys and tokens are never logged.

    with tracing.observation("investigator.classify", as_type="generation", model=MODEL,
                             run_id=run_id, case_id=case_id, input=prompt) as gen:
        resp = client.messages.create(...)
        gen.llm_response(resp)   # token usage, served model, stop reason

Exceptions raised inside the block are recorded on the observation (level ERROR) and re-raised.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import ExitStack, contextmanager
from typing import Any

log = logging.getLogger("klinto.tracing")

_lock = threading.Lock()
_client: Any = None
_ready = False
_warned: set[str] = set()


def configured() -> bool:
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


def _warn(what: str, exc: BaseException | None = None) -> None:
    """One warning per kind of failure, with the exception type only (messages may echo config)."""
    key = f"{what}:{type(exc).__name__ if exc else ''}"
    if key in _warned:
        return
    _warned.add(key)
    log.warning(
        "Langfuse tracing: %s%s; carrying on without it",
        what,
        f" ({type(exc).__name__})" if exc else "",
    )


def client() -> Any:
    """The shared Langfuse client, or None when tracing is off or could not start."""
    global _client, _ready
    if _ready:
        return _client
    with _lock:
        if not _ready:
            if configured():
                try:
                    from langfuse import Langfuse

                    _client = Langfuse(
                        public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
                        secret_key=os.environ["LANGFUSE_SECRET_KEY"],
                        host=os.environ.get("LANGFUSE_HOST") or None,
                    )
                except Exception as e:
                    _warn("could not start the client", e)
                    _client = None
            _ready = True
    return _client


def reset(new_client: Any = None) -> None:
    """Forget the cached client (tests, or after the environment changes)."""
    global _client, _ready
    with _lock:
        _client, _ready = new_client, new_client is not None
        _warned.clear()


def flush() -> None:
    """Send pending spans now. Call at the end of CLI runs; safe when tracing is off."""
    lf = _client if _ready else None
    if lf is None:
        return
    try:
        lf.flush()
    except Exception as e:
        _warn("flush failed", e)


class Observation:
    """A handle on one Langfuse observation. Every method is a no-op when tracing is off and never
    raises."""

    def __init__(self, inner: Any = None):
        self._inner = inner
        self._t0 = time.perf_counter()

    @property
    def active(self) -> bool:
        return self._inner is not None

    def update(self, **kw: Any) -> None:
        if self._inner is None:
            return
        try:
            self._inner.update(**kw)
        except Exception as e:
            _warn("update failed", e)

    def llm_response(self, resp: Any) -> None:
        """Record token usage, the model that served the call and the stop reason."""
        if self._inner is None:
            return
        try:
            u = getattr(resp, "usage", None)
            usage = {
                "input": getattr(u, "input_tokens", None),
                "output": getattr(u, "output_tokens", None),
                "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", None),
                "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", None),
            }
            usage = {k: int(v) for k, v in usage.items() if isinstance(v, int)}
            meta = {
                "stop_reason": getattr(resp, "stop_reason", None),
                "served_by": getattr(resp, "model", None),
            }
            self.update(
                usage_details=usage or None,
                metadata={k: v for k, v in meta.items() if isinstance(v, str)},
            )
        except Exception as e:
            _warn("could not read the response usage", e)

    def warn(self, message: str) -> None:
        self.update(level="WARNING", status_message=message[:500])

    def error(self, exc: BaseException) -> None:
        self.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}"[:500])

    def _finish(self) -> None:
        self.update(metadata={"latency_ms": round((time.perf_counter() - self._t0) * 1000)})


@contextmanager
def observation(
    name: str,
    *,
    as_type: str = "span",
    run_id: int | None = None,
    case_id: int | None = None,
    metadata: dict | None = None,
    **kw: Any,
):
    """Start a Langfuse observation (span or generation) as the current one.

    run_id becomes the Langfuse session ("run-<id>"), so all traces of one simulated run group
    together. kw goes to Langfuse as is (input, output, model, model_parameters, ...).
    """
    lf = client()
    stack = ExitStack()
    obs = Observation()
    if lf is not None:
        meta = {"run_id": run_id, "case_id": case_id, **(metadata or {})}
        meta = {k: v for k, v in meta.items() if v is not None}
        try:
            if run_id is not None:
                from langfuse import propagate_attributes

                stack.enter_context(propagate_attributes(session_id=f"run-{run_id}"))
            inner = stack.enter_context(
                lf.start_as_current_observation(name=name, as_type=as_type, metadata=meta, **kw)
            )
            obs = Observation(inner)
        except Exception as e:
            _warn("could not start an observation", e)
            _close(stack)
            stack, obs = ExitStack(), Observation()
    try:
        yield obs
    except Exception as e:
        obs.error(e)
        raise
    finally:
        obs._finish()
        _close(stack)


def _close(stack: ExitStack) -> None:
    try:
        stack.close()
    except Exception as e:
        _warn("could not end an observation", e)
