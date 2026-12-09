import csv
import hashlib
import io
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .config import DISK_BUDGET, MAX_BYTES, MAX_COLUMNS, Settings, disk_usage
from .db import Conflict, Store, public
from .prediction import Predictor, train


class PolicyRequest(BaseModel):
    policy: Literal["fifo", "shortest", "ageing"]


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        messages, size = [], 0
        while True:
            event = await receive()
            size += len(event.get("body", b""))
            if size > MAX_BYTES + 1024 * 1024:
                return await JSONResponse({"detail": "Request exceeds the upload limit."}, 413)(
                    scope, receive, send
                )
            messages.append(event)
            if not event.get("more_body", False):
                break
        position = 0

        async def replay_receive():
            nonlocal position
            if position < len(messages):
                event = messages[position]
                position += 1
                return event
            return await receive()

        await self.app(scope, replay_receive, send)


def create_app(settings=None):
    configured = settings

    @asynccontextmanager
    async def lifespan(app):
        active = configured or Settings.load()
        app.state.settings = active
        app.state.store = Store(active)
        app.state.store.initialize()
        app.state.predictor = Predictor(active.root)
        yield

    app = FastAPI(
        title="QueuePilot", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None
    )
    app.add_middleware(BodyLimit)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    @app.middleware("http")
    async def boundaries(request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "Cross-origin requests are disabled."}, 403)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            length = request.headers.get("content-length")
            try:
                if length is not None and int(length) > MAX_BYTES + 1024 * 1024:
                    return JSONResponse({"detail": "Request exceeds the upload limit."}, 413)
            except ValueError:
                return JSONResponse({"detail": "Invalid content length"}, 400)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith("/docs"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
            )
        return response

    @app.get("/api/health")
    def health():
        store = app.state.store
        with store.connect() as db:
            db.execute("SELECT 1")
        return {
            "ok": True,
            "application": "queuepilot",
            "version": __version__,
            "policy": store.policy(),
            "storage_bytes": disk_usage(app.state.settings.root),
            "storage_budget_bytes": DISK_BUDGET,
        }

    @app.post("/api/jobs", status_code=201)
    async def submit(
        file: UploadFile = File(...),
        operation: Literal["profile", "clean"] = Form("profile"),
        trim: bool = Form(False),
        deduplicate: bool = Form(False),
        idempotency_key: str | None = Header(None, max_length=100),
    ):
        if not file.filename or not file.filename.lower().endswith(".csv"):
            raise HTTPException(422, "Upload a .csv file.")
        body = await file.read(MAX_BYTES + 1)
        await file.close()
        if b"\x00" in body:
            raise HTTPException(422, "Binary/NUL-containing files are not supported.")
        if not body or len(body) > MAX_BYTES:
            raise HTTPException(413, "Use a non-empty CSV no larger than 25 MB.")
        try:
            header = next(csv.reader(io.StringIO(body.decode("utf-8-sig")), strict=True))
            if (
                not header
                or len(header) > MAX_COLUMNS
                or len(set(header)) != len(header)
                or any(not name.strip() for name in header)
            ):
                raise ValueError()
        except (ValueError, csv.Error, StopIteration, UnicodeError):
            raise HTTPException(
                422, "Use UTF-8 CSV with 1-100 unique, non-empty column names."
            ) from None
        options = {
            "trim": trim if operation == "clean" else False,
            "deduplicate": deduplicate if operation == "clean" else False,
        }
        input_hash = hashlib.sha256(body).hexdigest()
        request_hash = hashlib.sha256(
            (input_hash + operation + json.dumps(options, sort_keys=True)).encode()
        ).hexdigest()
        settings = app.state.settings
        store = app.state.store
        job_id = uuid4()
        path = settings.root / "inputs" / f"{job_id}.csv"
        prediction, source = app.state.predictor.predict(
            {
                "input_bytes": len(body),
                "columns_count": len(header),
                "operation": operation,
                "options": options,
            },
            store.samples(),
        )
        try:
            # Serialise admission, reserving headroom for each queued/running output.
            with store.connect() as db:
                db.execute("SELECT pg_advisory_xact_lock(8770001)")
                reserved = db.execute(
                    "SELECT coalesce(sum(input_bytes*2),0) AS bytes FROM jobs WHERE state IN ('queued','running')"
                ).fetchone()["bytes"]
                if disk_usage(settings.root) + reserved + len(body) * 3 + 1024 * 1024 > DISK_BUDGET:
                    raise HTTPException(
                        507,
                        "The 2 GB local data allowance is full. Remove old runs with the maintenance command.",
                    )
                path.write_bytes(body)
                row, created = store.submit(
                    job_id=job_id,
                    filename=file.filename.replace("\\", "/").split("/")[-1][:150],
                    operation=operation,
                    options=options,
                    input_path=path,
                    input_hash=input_hash,
                    input_bytes=len(body),
                    columns_count=len(header),
                    request_hash=request_hash,
                    idempotency_key=idempotency_key,
                    predicted_seconds=prediction,
                    prediction_source=source,
                )
            if not created:
                path.unlink(missing_ok=True)
            return public(row)
        except Conflict as exc:
            path.unlink(missing_ok=True)
            raise HTTPException(409, str(exc)) from None
        except Exception:
            if not store.get(job_id):
                path.unlink(missing_ok=True)
            raise

    @app.get("/api/jobs")
    def jobs():
        return [public(row) for row in app.state.store.list()]

    def require_job(job_id):
        row = app.state.store.get(job_id)
        if not row:
            raise HTTPException(404, "Job not found")
        return row

    @app.get("/api/jobs/{job_id}")
    def job(job_id: UUID):
        row = require_job(job_id)
        result = public(row)
        result["attempt_history"] = [public(a) for a in app.state.store.attempts(job_id)]
        if row["state"] == "succeeded":
            result["summary"] = json.loads((Path(row["result_dir"]) / "summary.json").read_text())
        return result

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: UUID):
        require_job(job_id)
        result = app.state.store.cancel(job_id)
        if not result:
            raise HTTPException(409, "Only queued/running jobs can be cancelled.")
        return public(result)

    @app.post("/api/jobs/{job_id}/retry")
    def retry(job_id: UUID):
        require_job(job_id)
        result = app.state.store.retry(job_id)
        if not result:
            raise HTTPException(409, "Only failed/cancelled jobs can be retried.")
        return public(result)

    @app.get("/api/jobs/{job_id}/results/{artifact}")
    def download(job_id: UUID, artifact: Literal["summary.json", "cleaned.csv"]):
        row = require_job(job_id)
        if row["state"] != "succeeded":
            raise HTTPException(409, "Results are available only after a successful attempt.")
        directory = Path(row["result_dir"]).resolve()
        root = (app.state.settings.root / "attempts").resolve()
        if not directory.is_relative_to(root):
            raise HTTPException(404, "Result not available")
        path = directory / artifact
        if not path.is_file():
            raise HTTPException(404, "This job did not produce that artifact.")
        return FileResponse(
            path,
            filename=f"queuepilot-{str(job_id)[:8]}-{artifact}",
            media_type="text/csv" if artifact.endswith("csv") else "application/json",
        )

    @app.get("/api/workers")
    def workers():
        return [public(row) for row in app.state.store.workers()]

    @app.get("/api/policy")
    def policy():
        return {"policy": app.state.store.policy()}

    @app.put("/api/policy")
    def set_policy(request: PolicyRequest):
        return {"policy": app.state.store.policy(request.policy)}

    @app.get("/api/model")
    def model():
        artifact = app.state.predictor.load()
        return {
            "trained": bool(artifact),
            "metrics": artifact["metrics"] if artifact else None,
            "successful_samples": len(app.state.store.samples()),
        }

    @app.post("/api/model/train")
    async def train_model():
        try:
            artifact, *_ = await run_in_threadpool(train, app.state.store.samples())
            app.state.predictor.save(artifact)
            return artifact["metrics"]
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/experiments")
    def experiments():
        path = app.state.settings.root / "evaluation.json"
        return (
            json.loads(path.read_text())
            if path.exists()
            else {
                "status": "not_run",
                "detail": "Run queuepilot benchmark locally to collect an evaluation.",
            }
        )

    @app.get("/docs", include_in_schema=False)
    def docs():
        return FileResponse(Path(__file__).parent / "static/docs.html")

    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="ui")
    return app


app = create_app()
