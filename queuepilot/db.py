import json
import os
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import Settings


class Conflict(ValueError):
    pass


def serial(value):
    if isinstance(value, (datetime, UUID)):
        return str(value)
    raise TypeError(type(value).__name__)


def public(row):
    if row is None:
        return None
    return json.loads(
        json.dumps(
            {
                k: v
                for k, v in row.items()
                if k
                not in {
                    "input_path",
                    "input_hash",
                    "result_dir",
                    "lease_token",
                    "request_hash",
                    "idempotency_key",
                }
            },
            default=serial,
        )
    )


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings

    def connect(self):
        return psycopg.connect(self.settings.dsn, row_factory=dict_row, connect_timeout=5)

    def initialize(self):
        self.settings.prepare()
        with self.connect() as db:
            db.execute((Path(__file__).parent / "schema.sql").read_text())

    def get(self, job_id):
        with self.connect() as db:
            return db.execute("SELECT * FROM jobs WHERE id=%s", (job_id,)).fetchone()

    def submit(
        self,
        *,
        job_id,
        filename,
        operation,
        options,
        input_path,
        input_hash,
        input_bytes,
        columns_count,
        request_hash,
        idempotency_key=None,
        predicted_seconds=1,
        prediction_source="baseline",
    ):
        with self.connect() as db:
            row = db.execute(
                """INSERT INTO jobs(id,filename,operation,options,input_path,input_hash,input_bytes,columns_count,request_hash,idempotency_key,predicted_seconds,prediction_source)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(idempotency_key) DO NOTHING RETURNING *""",
                (
                    job_id,
                    filename,
                    operation,
                    Jsonb(options),
                    str(input_path),
                    input_hash,
                    input_bytes,
                    columns_count,
                    request_hash,
                    idempotency_key,
                    predicted_seconds,
                    prediction_source,
                ),
            ).fetchone()
            if row:
                return row, True
            row = db.execute(
                "SELECT * FROM jobs WHERE idempotency_key=%s", (idempotency_key,)
            ).fetchone()
            if row["request_hash"] != request_hash:
                raise Conflict("Idempotency key was already used for different input or options.")
            return row, False

    def list(self):
        with self.connect() as db:
            return db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100").fetchall()

    def policy(self, value=None):
        with self.connect() as db:
            if value is not None:
                if value not in {"fifo", "shortest", "ageing"}:
                    raise ValueError("Unknown scheduling policy")
                db.execute("UPDATE settings SET policy=%s", (value,))
            return db.execute("SELECT policy FROM settings").fetchone()["policy"]

    def register(self, worker):
        with self.connect() as db:
            db.execute(
                "INSERT INTO workers(id,process_id) VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET heartbeat_at=clock_timestamp(),process_id=excluded.process_id",
                (worker, os.getpid()),
            )

    def claim(self, worker):
        token = uuid4()
        with self.connect() as db:
            policy = db.execute("SELECT policy FROM settings").fetchone()["policy"]
            ordering = {
                "fifo": "queued_at,id",
                "shortest": "predicted_seconds,queued_at,id",
                "ageing": "CASE WHEN queued_at < clock_timestamp()-interval '60 seconds' THEN 0 ELSE 1 END, CASE WHEN queued_at < clock_timestamp()-interval '60 seconds' THEN extract(epoch FROM queued_at) ELSE predicted_seconds END,queued_at,id",
            }[policy]
            row = db.execute(
                f"SELECT * FROM jobs WHERE state='queued' AND cancel_requested=false ORDER BY {ordering} FOR UPDATE SKIP LOCKED LIMIT 1"
            ).fetchone()
            if not row:
                return None
            row = db.execute(
                """UPDATE jobs SET state='running',attempts=attempts+1,lease_token=%s,
                lease_until=clock_timestamp()+make_interval(secs=>%s),worker_id=%s,started_at=clock_timestamp(),completed_at=NULL,error=NULL,progress=0
                WHERE id=%s RETURNING *""",
                (token, self.settings.lease_seconds, worker, row["id"]),
            ).fetchone()
            db.execute(
                "INSERT INTO attempts(job_id,number,token,worker_id,state) VALUES(%s,%s,%s,%s,'running')",
                (row["id"], row["attempts"], token, worker),
            )
            db.execute(
                "UPDATE workers SET current_job=%s,heartbeat_at=clock_timestamp() WHERE id=%s",
                (row["id"], worker),
            )
            return row

    def heartbeat(self, worker, job=None, token=None, progress=0):
        with self.connect() as db:
            db.execute(
                "UPDATE workers SET heartbeat_at=clock_timestamp(),current_job=%s WHERE id=%s",
                (job, worker),
            )
            if job is None:
                return True
            row = db.execute(
                """UPDATE jobs SET lease_until=clock_timestamp()+make_interval(secs=>%s),progress=%s
                WHERE id=%s AND lease_token=%s AND state='running' AND lease_until>clock_timestamp() RETURNING cancel_requested""",
                (self.settings.lease_seconds, min(99, max(0, progress)), job, token),
            ).fetchone()
            return row is not None and not row["cancel_requested"]

    def finish(
        self,
        job_id,
        token,
        *,
        result_dir=None,
        duration=0,
        rows=0,
        error=None,
        transient=False,
        cancelled=False,
    ):
        with self.connect() as db:
            job = db.execute(
                "SELECT * FROM jobs WHERE id=%s AND lease_token=%s AND state='running' AND lease_until>clock_timestamp() FOR UPDATE",
                (job_id, token),
            ).fetchone()
            if not job:
                return False
            state = (
                "cancelled"
                if cancelled or job["cancel_requested"]
                else "failed"
                if error
                else "succeeded"
            )
            retry = state == "failed" and transient and job["attempts"] < job["max_attempts"]
            db.execute(
                "UPDATE attempts SET state=%s,completed_at=clock_timestamp(),error=%s,duration_seconds=%s WHERE token=%s",
                (state, error, duration, token),
            )
            db.execute(
                """UPDATE jobs SET state=%s,completed_at=CASE WHEN %s THEN NULL ELSE clock_timestamp() END,
                queued_at=CASE WHEN %s THEN clock_timestamp() ELSE queued_at END,lease_token=NULL,lease_until=NULL,
                result_dir=%s,error=%s,duration_seconds=%s,rows_count=%s,progress=%s WHERE id=%s""",
                (
                    "queued" if retry else state,
                    retry,
                    retry,
                    str(result_dir) if state == "succeeded" else None,
                    error,
                    duration,
                    rows,
                    100 if state == "succeeded" else job["progress"],
                    job_id,
                ),
            )
            db.execute("UPDATE workers SET current_job=NULL WHERE id=%s", (job["worker_id"],))
            if state == "succeeded":
                db.execute(
                    """INSERT INTO runtime_samples(job_id,input_hash,operation,input_bytes,columns_count,trim,deduplicate,duration_seconds)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(job_id) DO NOTHING""",
                    (
                        job_id,
                        job["input_hash"],
                        job["operation"],
                        job["input_bytes"],
                        job["columns_count"],
                        job["options"].get("trim", False),
                        job["options"].get("deduplicate", False),
                        duration,
                    ),
                )
            return True

    def recover(self):
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE state='running' AND lease_until<clock_timestamp() FOR UPDATE SKIP LOCKED"
            ).fetchall()
            for job in rows:
                state = (
                    "cancelled"
                    if job["cancel_requested"]
                    else "queued"
                    if job["attempts"] < job["max_attempts"]
                    else "failed"
                )
                db.execute(
                    "UPDATE attempts SET state='abandoned',completed_at=clock_timestamp(),error='Worker lease expired' WHERE token=%s",
                    (job["lease_token"],),
                )
                db.execute(
                    """UPDATE jobs SET state=%s,queued_at=clock_timestamp(),lease_token=NULL,lease_until=NULL,
                    error='Worker lease expired',completed_at=CASE WHEN %s='queued' THEN NULL ELSE clock_timestamp() END WHERE id=%s""",
                    (state, state, job["id"]),
                )
            return len(rows)

    def cancel(self, job_id):
        with self.connect() as db:
            return db.execute(
                """UPDATE jobs SET cancel_requested=true,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
                completed_at=CASE WHEN state='queued' THEN clock_timestamp() ELSE completed_at END
                WHERE id=%s AND state IN ('queued','running') RETURNING *""",
                (job_id,),
            ).fetchone()

    def retry(self, job_id):
        with self.connect() as db:
            return db.execute(
                """UPDATE jobs SET state='queued',cancel_requested=false,error=NULL,queued_at=clock_timestamp(),
                completed_at=NULL,result_dir=NULL,progress=0,max_attempts=attempts+3
                WHERE id=%s AND state IN ('failed','cancelled') RETURNING *""",
                (job_id,),
            ).fetchone()

    def attempts(self, job_id):
        with self.connect() as db:
            return db.execute(
                "SELECT number,state,started_at,completed_at,error,duration_seconds FROM attempts WHERE job_id=%s ORDER BY number",
                (job_id,),
            ).fetchall()

    def workers(self):
        with self.connect() as db:
            return db.execute(
                "SELECT *, process_id IS NOT NULL AND heartbeat_at>clock_timestamp()-interval '30 seconds' AS alive FROM workers ORDER BY started_at DESC LIMIT 20"
            ).fetchall()

    def samples(self):
        with self.connect() as db:
            return db.execute("SELECT * FROM runtime_samples ORDER BY created_at").fetchall()
