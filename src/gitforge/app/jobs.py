"""Background jobs for the app: planning, running and other slow actions.

Each job runs in its own thread, one at a time per project (two runs in one repo would fight
over its branches and ports). Engine runs started by a job are cancellable, so closing the
app stops their agents cleanly.
"""

import asyncio
import itertools
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from gitforge.forge import Forge, RunSummary


class JobConflict(RuntimeError):
    pass


@dataclass
class Job:
    id: str
    project: str
    title: str
    status: str = "running"  # running | done | failed | cancelled
    started: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    finished: str | None = None
    result: Any = None
    error: str = ""
    runs: list[str] = field(default_factory=list)  # engine run ids, for the dashboard

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id, "project": self.project, "title": self.title, "status": self.status,
            "started": self.started, "finished": self.finished, "result": self.result,
            "error": self.error, "runs": self.runs,
        }  # fmt: skip


Work = Callable[[Callable[[Forge], RunSummary]], Any]  # gets a Forge runner, returns JSON


class JobRunner:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._busy: dict[str, str] = {}  # project -> running job id
        self._loops: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Task[Any]]] = {}
        self._threads: list[threading.Thread] = []

    def start(self, project: str, title: str, work: Work) -> Job:
        """Start ``work`` in a thread. Raises :class:`JobConflict` if the project is busy."""
        with self._lock:
            if project in self._busy:
                running = self.jobs[self._busy[project]]
                raise JobConflict(f"{project} is busy: {running.title} (job {running.id})")
            job = Job(str(next(self._ids)), project, title)
            self.jobs[job.id] = job
            self._busy[project] = job.id
        thread = threading.Thread(target=self._run, args=(job, work), daemon=True,
                                  name=f"job-{job.id}")  # fmt: skip
        self._threads.append(thread)
        thread.start()
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def busy(self, project: str) -> Job | None:
        with self._lock:
            job_id = self._busy.get(project)
        return self.jobs[job_id] if job_id else None

    def shutdown(self, timeout_s: float = 15.0) -> None:
        """Cancel engine runs in progress (agents are terminated) and wait for the threads."""
        with self._lock:
            loops = list(self._loops.values())
        for loop, task in loops:
            loop.call_soon_threadsafe(task.cancel)
        for thread in self._threads:
            thread.join(timeout_s)

    def _run(self, job: Job, work: Work) -> None:
        def run_forge(forge: Forge) -> RunSummary:
            job.runs.append(forge.run_id)
            return self._run_cancellable(job, forge)

        try:
            job.result = work(run_forge)
            job.status = "done"
        except asyncio.CancelledError:
            job.status, job.error = "cancelled", "the app was closed"
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc) or traceback.format_exc(limit=3)
        finally:
            job.finished = datetime.now(UTC).isoformat(timespec="seconds")
            with self._lock:
                self._busy.pop(job.project, None)

    def _run_cancellable(self, job: Job, forge: Forge) -> RunSummary:
        loop = asyncio.new_event_loop()
        try:
            task = loop.create_task(forge.run_async())
            with self._lock:
                self._loops[job.id] = (loop, task)
            return loop.run_until_complete(task)
        finally:
            with self._lock:
                self._loops.pop(job.id, None)
            loop.close()
