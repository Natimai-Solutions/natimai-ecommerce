"""An in-memory stand-in for the ARQ Redis pool used by ``enqueue_with_dedup``.

Records every enqueued job so tests can assert *what* was queued (function,
job kwargs) without a Redis server. ``set(..., nx=True)`` honours the
dedup semantics: a second identical trigger within the window is absorbed.

``enqueue_job`` takes exactly the options of arq's own, and binds each job to
the signature of the function the worker registers under that name: arq
hands every keyword it does not know to the task, so a misspelt option (an
``_max_tries`` arq does not have) fails the job in the worker, never at the
call. Here it fails the test.
"""

from __future__ import annotations

import datetime
import inspect
from functools import cache
from types import SimpleNamespace
from typing import Any


@cache
def _worker_functions() -> dict[str, Any]:
    """The coroutines the worker runs, by the name jobs are enqueued under."""
    from arq.worker import Function

    from app.core.arq_worker import WorkerSettings

    functions: dict[str, Any] = {}
    for entry in WorkerSettings.functions:
        if isinstance(entry, Function):
            functions[entry.name] = entry.coroutine
        else:
            functions[getattr(entry, "__qualname__", repr(entry))] = entry
    return functions


def check_job_signature(
    function: str, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> None:
    """Raise when the worker would refuse this job's arguments."""
    coroutine = _worker_functions().get(function)
    if coroutine is None:
        raise AssertionError(f"No worker function is registered as {function!r}")
    try:
        inspect.signature(coroutine).bind({}, *args, **kwargs)
    except TypeError as e:
        raise AssertionError(f"Job {function!r} would fail in the worker: {e}") from e


class FakeArqRedis:
    """Minimal async double of the arq Redis pool (set/get/enqueue_job)."""

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.jobs: list[dict[str, Any]] = []

    async def set(
        self,
        key: str,
        value: str | bytes,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool:
        if nx and key in self.store:
            return False
        self.store[key] = value.encode() if isinstance(value, str) else value
        return True

    async def get(self, key: str) -> bytes | None:
        return self.store.get(key)

    async def enqueue_job(
        self,
        function: str,
        *args: Any,
        _job_id: str | None = None,
        _queue_name: str | None = None,
        _defer_until: datetime.datetime | None = None,
        _defer_by: float | datetime.timedelta | None = None,
        _expires: float | datetime.timedelta | None = None,
        _job_try: int | None = None,
        **kwargs: Any,
    ) -> Any:
        check_job_signature(function, args, kwargs)
        job_id = _job_id or f"job_{len(self.jobs)}"
        job: dict[str, Any] = {"function": function, "job_id": job_id, **kwargs}
        if args:
            job["args"] = list(args)
        self.jobs.append(job)
        return SimpleNamespace(job_id=job_id)

    def jobs_for(self, function: str) -> list[dict[str, Any]]:
        return [job for job in self.jobs if job["function"] == function]
