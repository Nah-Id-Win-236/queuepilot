from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from queuepilot.db import Store
from queuepilot.worker import Worker


def expire(store, identifier):
    with store.connect() as db:
        db.execute(
            "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
            (identifier,),
        )


def test_simultaneous_claims_never_share_attempt(store, submit):
    for _ in range(10):
        submit()
    workers = [uuid4() for _ in range(10)]
    for worker in workers:
        store.register(worker)
    with ThreadPoolExecutor(max_workers=10) as executor:
        claimed = list(executor.map(store.claim, workers))
    assert len({row["id"] for row in claimed}) == 10
    assert len({row["lease_token"] for row in claimed}) == 10
    assert store.claim(workers[0]) is None


def test_expired_worker_recovery_blocks_stale_completion(store, submit, settings):
    job = submit()
    first, second = uuid4(), uuid4()
    store.register(first)
    store.register(second)
    old = store.claim(first)
    expire(store, job["id"])
    assert store.recover() == 1
    new = store.claim(second)
    assert new["lease_token"] != old["lease_token"]
    assert not store.finish(job["id"], old["lease_token"], result_dir=settings.root)
    assert store.finish(job["id"], new["lease_token"], result_dir=settings.root, duration=1)
    assert store.get(job["id"])["attempts"] == 2
    assert store.attempts(job["id"])[0]["state"] == "abandoned"


def test_expired_lease_cannot_be_resurrected(store, submit):
    job = submit()
    worker = uuid4()
    store.register(worker)
    attempt = store.claim(worker)
    expire(store, job["id"])
    assert not store.heartbeat(worker, job["id"], attempt["lease_token"])
    assert not store.finish(job["id"], attempt["lease_token"])


def test_transient_retry_bound_and_manual_retry(store, submit):
    job = submit()
    worker = uuid4()
    store.register(worker)
    for expected in range(1, 4):
        row = store.claim(worker)
        assert row["attempts"] == expected
        store.finish(row["id"], row["lease_token"], error="Temporary failure", transient=True)
    assert store.get(job["id"])["state"] == "failed"
    assert store.claim(worker) is None
    assert store.retry(job["id"])["max_attempts"] == 6


def test_cancel_queued_running_and_expired(store, submit):
    queued = submit()
    assert store.cancel(queued["id"])["state"] == "cancelled"
    job = submit()
    worker = uuid4()
    store.register(worker)
    claimed = store.claim(worker)
    store.cancel(job["id"])
    assert not store.heartbeat(worker, job["id"], claimed["lease_token"])
    assert store.finish(job["id"], claimed["lease_token"])
    assert store.get(job["id"])["state"] == "cancelled"
    job = submit()
    store.claim(worker)
    store.cancel(job["id"])
    expire(store, job["id"])
    store.recover()
    assert store.get(job["id"])["state"] == "cancelled"


def test_shortest_and_ageing_order(store, submit):
    long = submit(prediction=20)
    short = submit(prediction=1)
    worker = uuid4()
    store.register(worker)
    store.policy("shortest")
    assert store.claim(worker)["id"] == short["id"]
    with store.connect() as db:
        db.execute(
            "UPDATE jobs SET queued_at=clock_timestamp()-interval '70 seconds' WHERE id=%s",
            (long["id"],),
        )
    submit(prediction=0.1)
    store.policy("ageing")
    assert store.claim(worker)["id"] == long["id"]


def test_worker_executes_and_survives_reopened_store(settings, store, submit):
    job = submit(operation="clean")
    assert Worker(settings).run_one()
    saved = Store(settings).get(job["id"])
    assert saved["state"] == "succeeded"
    assert saved["rows_count"] == 3
    assert len(store.samples()) == 1
    assert len(store.attempts(job["id"])) == 1


def test_bad_input_has_no_automatic_retry(settings, store, submit):
    job = submit(content="a,b\n1\n")
    Worker(settings).run_one()
    saved = store.get(job["id"])
    assert saved["state"] == "failed" and saved["attempts"] == 1
    assert not Worker(settings).run_one()


def test_real_subprocess_timeout_is_bounded(settings, store, submit):
    job = submit()
    settings.attempt_timeout = 0.01
    Worker(settings).run_one()
    result = store.get(job["id"])
    assert result["state"] == "failed"
    assert "time limit" in result["error"]


def test_live_cancellation_terminates_child(settings, store, submit):
    import time

    job = submit()
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(Worker(settings).run_one)
        deadline = time.monotonic() + 10
        while store.get(job["id"])["state"] != "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        store.cancel(job["id"])
        future.result(timeout=10)
    assert store.get(job["id"])["state"] == "cancelled"


def test_prune_is_dry_run_and_preserves_queued_jobs(store, submit, settings):
    from queuepilot.maintenance import prune

    finished = submit()
    store.cancel(finished["id"])
    queued = submit()
    assert prune(store, 0)["eligible_jobs"] == 1
    assert store.get(finished["id"]) is not None
    assert prune(store, 0, True)["removed_jobs"] == 1
    assert store.get(finished["id"]) is None
    assert store.get(queued["id"])["state"] == "queued"


def test_abandoned_attempts_are_bounded(store, submit):
    job = submit()
    worker = uuid4()
    store.register(worker)
    for _ in range(3):
        assert store.claim(worker)
        expire(store, job["id"])
        store.recover()
    assert store.get(job["id"])["state"] == "failed"
    assert len(store.attempts(job["id"])) == 3


def test_actual_worker_supervisor_crash_is_recoverable(store, settings, submit):
    import os
    import subprocess
    import sys
    import time

    import psutil

    job = submit()
    env = os.environ.copy()
    env["QUEUEPILOT_HOME"] = str(settings.root)
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    with (settings.root / "crash-test.log").open("w") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "queuepilot", "worker", "--once"],
            env=env,
            stdout=log,
            stderr=log,
            **flags,
        )
        owned = []
        try:
            deadline = time.monotonic() + 10
            while store.get(job["id"])["state"] != "running" and time.monotonic() < deadline:
                time.sleep(0.01)
            assert store.get(job["id"])["state"] == "running"
            parent = psutil.Process(process.pid)
            owned = parent.children(recursive=True) + [parent]
            for child in reversed(owned):
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    pass
            psutil.wait_procs(owned, timeout=5)
            # Advance the lease in SQL instead of making a test sleep for 30 seconds.
            expire(store, job["id"])
            assert Worker(settings).run_one()
            result = store.get(job["id"])
            assert result["state"] == "succeeded" and result["attempts"] == 2
            assert store.attempts(job["id"])[0]["state"] == "abandoned"
        finally:
            for child in owned:
                try:
                    if child.is_running():
                        child.kill()
                except psutil.NoSuchProcess:
                    pass
            process.wait(timeout=5)
