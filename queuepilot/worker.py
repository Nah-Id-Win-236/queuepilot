import json
import logging
import subprocess
import sys
import time
from uuid import uuid4

from .db import Store
from .tasks import atomic_json

logger = logging.getLogger(__name__)


class Worker:
    def __init__(self, settings):
        self.settings = settings
        self.store = Store(settings)
        self.id = uuid4()
        self.store.register(self.id)

    def run_one(self):
        self.store.recover()
        job = self.store.claim(self.id)
        if not job:
            self.store.heartbeat(self.id)
            return False
        output = self.settings.root / "attempts" / str(job["id"]) / str(job["lease_token"])
        output.mkdir(parents=True, exist_ok=True)
        atomic_json(
            output / "request.json",
            {
                "input_path": job["input_path"],
                "operation": job["operation"],
                "options": job["options"],
            },
        )
        started = time.monotonic()
        last_heartbeat = started - self.settings.heartbeat_seconds
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        with (output / "worker.log").open("w") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "queuepilot.task_runner", str(output)],
                stdout=log,
                stderr=log,
                **flags,
            )
            try:
                while process.poll() is None:
                    progress = 0
                    try:
                        progress = json.loads((output / "progress.json").read_text())["percent"]
                    except (OSError, ValueError, KeyError):
                        pass
                    live = True
                    if time.monotonic() - last_heartbeat >= self.settings.heartbeat_seconds:
                        live = self.store.heartbeat(
                            self.id, job["id"], job["lease_token"], progress
                        )
                        last_heartbeat = time.monotonic()
                    if not live:
                        process.terminate()
                        process.wait(timeout=10)
                        self.store.finish(
                            job["id"],
                            job["lease_token"],
                            cancelled=True,
                            duration=time.monotonic() - started,
                        )
                        return True
                    if time.monotonic() - started > self.settings.attempt_timeout:
                        process.kill()
                        process.wait(timeout=10)
                        self.store.finish(
                            job["id"],
                            job["lease_token"],
                            error="Attempt exceeded the five-minute time limit.",
                            transient=False,
                            duration=time.monotonic() - started,
                        )
                        return True
                    time.sleep(min(self.settings.heartbeat_seconds, 0.25))
                duration = time.monotonic() - started
                if process.returncode == 0:
                    summary = json.loads((output / "summary.json").read_text())
                    self.store.finish(
                        job["id"],
                        job["lease_token"],
                        result_dir=output,
                        duration=duration,
                        rows=summary["rows"],
                    )
                else:
                    failure = {
                        "error": "Processing subprocess failed unexpectedly.",
                        "transient": True,
                    }
                    try:
                        failure = json.loads((output / "failure.json").read_text())
                    except (OSError, ValueError):
                        pass
                    self.store.finish(
                        job["id"],
                        job["lease_token"],
                        error=failure["error"],
                        transient=failure["transient"],
                        duration=duration,
                    )
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
        return True

    def run(self):
        while True:
            try:
                if not self.run_one():
                    time.sleep(0.5)
            except KeyboardInterrupt:
                return
            except Exception:
                logger.exception("Worker interrupted; an expired lease will be recovered")
                time.sleep(2)
