"""Dedicated portable PostgreSQL and local process lifecycle; never a Windows service."""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import webbrowser
from pathlib import Path

import psycopg
from psycopg import sql

from .config import Settings


def flags():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def run(command):
    # Detached server children can inherit pipe handles on Windows. A file avoids
    # waiting forever for those handles to close after pg_ctl has already exited.
    with tempfile.TemporaryFile(mode="w+t") as log:
        result = subprocess.run(
            [str(x) for x in command], stdout=log, stderr=subprocess.STDOUT, timeout=60, **flags()
        )
        if result.returncode:
            log.seek(0)
            raise RuntimeError(log.read()[-4000:])
        return result


def initialize(pg_bin: Path, root: Path):
    pg_bin, root = pg_bin.resolve(), root.resolve()
    if not (pg_bin / ("initdb.exe" if os.name == "nt" else "initdb")).is_file():
        raise ValueError("pg-bin must name an existing PostgreSQL binary directory.")
    root.mkdir(parents=True, exist_ok=True)
    config = root / "runtime.json"
    if config.exists():
        start_database(root)
        if (root / "postgres-password.txt").exists():
            provision(root)
        return
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 5433))
        except OSError:
            raise RuntimeError(
                "Port 5433 is already occupied; no existing instance was changed."
            ) from None
    data = root / "postgres"
    if data.exists():
        raise RuntimeError("An incomplete cluster exists. Inspect it rather than overwriting it.")
    admin_password = secrets.token_urlsafe(32)
    password = secrets.token_urlsafe(32)
    pwfile = root / "postgres-password.txt"
    pwfile.write_text(admin_password)
    run(
        [
            pg_bin / "initdb",
            "-D",
            data,
            "-U",
            "queuepilot_admin",
            "--auth=scram-sha-256",
            "--encoding=UTF8",
            "--locale=C",
            "--pwfile",
            pwfile,
        ]
    )
    info = {
        "pg_bin": str(pg_bin),
        "pg_data": str(data),
        "dsn": f"postgresql://queuepilot:{password}@127.0.0.1:5433/queuepilot",
    }
    # Local runtime secrets never belong in Git or a distributable archive.
    config.write_text(json.dumps(info, indent=2))
    start_database(root)
    provision(root)


def provision(root):
    from urllib.parse import urlparse

    info = json.loads((root / "runtime.json").read_text())
    pwfile = root / "postgres-password.txt"
    admin_password = pwfile.read_text()
    password = urlparse(info["dsn"]).password
    admin_dsn = f"postgresql://queuepilot_admin:{admin_password}@127.0.0.1:5433/postgres"
    with psycopg.connect(admin_dsn, autocommit=True) as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='queuepilot'").fetchone():
            db.execute(
                sql.SQL(
                    "CREATE ROLE queuepilot LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE"
                ).format(sql.Literal(password))
            )
        if not db.execute("SELECT 1 FROM pg_database WHERE datname='queuepilot'").fetchone():
            db.execute("CREATE DATABASE queuepilot OWNER queuepilot")
    pwfile.unlink()
    from .db import Store

    Store(Settings(root, info["dsn"])).initialize()


def start_database(root: Path):
    config = json.loads((root / "runtime.json").read_text())
    binary, data = Path(config["pg_bin"]) / "pg_ctl", Path(config["pg_data"])
    status = subprocess.run(
        [str(binary), "-D", str(data), "status"], capture_output=True, **flags()
    )
    if status.returncode == 0:
        return
    (root / "logs").mkdir(exist_ok=True)
    run(
        [
            binary,
            "-D",
            data,
            "-l",
            root / "logs/postgres.log",
            "-o",
            "-h 127.0.0.1 -p 5433",
            "-w",
            "start",
        ]
    )


def stop_database(root):
    config = json.loads((root / "runtime.json").read_text())
    run([Path(config["pg_bin"]) / "pg_ctl", "-D", config["pg_data"], "-m", "fast", "-w", "stop"])


def launch(root: Path, *, workers=2, browser=True):
    start_database(root)
    settings = Settings.load()
    settings.prepare()
    import httpx

    already_running = False
    active_workers = 0
    try:
        existing = httpx.get("http://127.0.0.1:8770/api/health", timeout=2, trust_env=False)
        if existing.status_code == 200 and existing.json().get("application") == "queuepilot":
            already_running = True
            response = httpx.get("http://127.0.0.1:8770/api/workers", timeout=2, trust_env=False)
            response.raise_for_status()
            active_workers = sum(w["alive"] for w in response.json())
        else:
            raise RuntimeError("An unrelated service occupies port 8770.")
    except (httpx.ConnectError, httpx.ConnectTimeout):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 8770))
            except OSError:
                raise RuntimeError(
                    "Port 8770 is occupied by an unresponsive service; it was not changed."
                ) from None
    env = os.environ.copy()
    env["QUEUEPILOT_HOME"] = str(root)
    commands = ([] if already_running else [[sys.executable, "-m", "queuepilot", "serve"]]) + [
        [sys.executable, "-m", "queuepilot", "worker"]
        for _ in range(max(0, workers - active_workers))
    ]
    record_path = root / "processes.json"
    processes = json.loads(record_path.read_text()) if record_path.exists() else []
    import psutil

    for index, command in enumerate(commands):
        with (root / "logs" / f"process-{index}.log").open("a") as log:
            p = subprocess.Popen(command, env=env, stdout=log, stderr=log, **flags())
            processes.append(
                {"pid": p.pid, "command": command, "created": psutil.Process(p.pid).create_time()}
            )
    record_path.write_text(json.dumps(processes, indent=2))
    for _ in range(40):
        try:
            response = httpx.get("http://127.0.0.1:8770/api/health", timeout=2, trust_env=False)
            if response.status_code == 200:
                worker_response = httpx.get(
                    "http://127.0.0.1:8770/api/workers", timeout=2, trust_env=False
                )
                if (
                    worker_response.status_code == 200
                    and sum(w["alive"] for w in worker_response.json()) >= workers
                ):
                    # Windows venv launchers can have a second Python child. Remember
                    # matching descendants too, so the launcher itself need not survive.
                    known = {r["pid"] for r in processes}
                    for record in list(processes):
                        try:
                            for child in psutil.Process(record["pid"]).children(recursive=True):
                                command = child.cmdline()
                                if child.pid not in known and command[1:] == record["command"][1:]:
                                    processes.append(
                                        {
                                            "pid": child.pid,
                                            "command": command,
                                            "created": child.create_time(),
                                        }
                                    )
                                    known.add(child.pid)
                        except psutil.NoSuchProcess:
                            pass
                    record_path.write_text(json.dumps(processes, indent=2))
                    if browser:
                        webbrowser.open("http://127.0.0.1:8770")
                    return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise RuntimeError("The app did not start. Inspect .local/logs.")


def stop_processes(root):
    # Verify each recorded process command before terminating only our child processes.
    import psutil

    path = root / "processes.json"
    stopped = []
    if path.exists():
        for record in json.loads(path.read_text()):
            try:
                process = psutil.Process(record["pid"])
                actual = process.cmdline()
                if actual == record["command"] and (
                    "created" not in record or process.create_time() == record["created"]
                ):
                    owned = process.children(recursive=True) + [process]
                    for child in reversed(owned):
                        args = child.cmdline()
                        matching = args[1:] == record["command"][1:]
                        task = (
                            len(args) >= 4
                            and args[1:3] == ["-m", "queuepilot.task_runner"]
                            and Path(args[3])
                            .resolve()
                            .is_relative_to((root / "attempts").resolve())
                        )
                        if matching or task:
                            child.terminate()
                    gone, _ = psutil.wait_procs(owned, timeout=10)
                    stopped.extend(p.pid for p in gone)
            except psutil.NoSuchProcess:
                pass
        path.unlink()
    if stopped:
        from .db import Store

        store = Store(Settings.load())
        store.initialize()
        with store.connect() as db:
            db.execute(
                "UPDATE workers SET heartbeat_at=clock_timestamp()-interval '31 seconds',current_job=NULL WHERE process_id=ANY(%s)",
                (stopped,),
            )
    stop_database(root)
