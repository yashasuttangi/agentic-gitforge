"""Background jobs for the app: one per project, results and errors reported."""

import threading
import time

import pytest

from gitforge.app.jobs import JobConflict, JobRunner


def wait_for(runner: JobRunner, job_id: str) -> str:
    for _ in range(200):
        job = runner.get(job_id)
        assert job is not None
        if job.status != "running":
            return job.status
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def test_jobs_run_one_at_a_time_per_project() -> None:
    runner = JobRunner()
    release = threading.Event()
    first = runner.start("shop", "Plan", lambda run: release.wait(5) and {"ok": True})
    with pytest.raises(JobConflict, match="shop is busy: Plan"):
        runner.start("shop", "Run", lambda run: None)
    other = runner.start("blog", "Plan", lambda run: 1)  # other projects are independent
    assert wait_for(runner, other.id) == "done"
    assert runner.busy("shop") is first
    release.set()
    assert wait_for(runner, first.id) == "done" and first.result == {"ok": True}
    assert runner.busy("shop") is None


def test_failed_job_reports_the_error() -> None:
    runner = JobRunner()

    def fail(run: object) -> None:
        raise ValueError("no plan yet")

    job = runner.start("shop", "Run", fail)
    assert wait_for(runner, job.id) == "failed" and job.error == "no plan yet"
    assert job.finished is not None and job.to_json()["status"] == "failed"
