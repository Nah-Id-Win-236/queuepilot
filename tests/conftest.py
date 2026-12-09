import json
import shutil
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from queuepilot.app import create_app
from queuepilot.config import Settings
from queuepilot.db import Store


@pytest.fixture
def settings():
    base = Settings.load()
    schema = "qp_test_" + uuid4().hex
    parent = Store(base)
    with parent.connect() as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    root = base.root / "test-data" / schema
    active = Settings(
        root, make_conninfo(base.dsn, options=f"-c search_path={schema}"), heartbeat_seconds=0.05
    )
    active.prepare()
    (root / "runtime.json").write_text(json.dumps({"dsn": active.dsn}))
    Store(active).initialize()
    yield active
    with parent.connect() as db:
        db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
    if root.resolve().is_relative_to((base.root / "test-data").resolve()) and root.name == schema:
        shutil.rmtree(root)


@pytest.fixture
def store(settings):
    return Store(settings)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as instance:
        yield instance


@pytest.fixture
def submit(store, settings):
    def create(
        content="name,amount\n Alice ,10\nBob,20\n Alice ,10\n", operation="profile", prediction=1
    ):
        import hashlib

        identifier = uuid4()
        path = settings.root / "inputs" / f"{identifier}.csv"
        path.write_text(content, encoding="utf8")
        return store.submit(
            job_id=identifier,
            filename="demo.csv",
            operation=operation,
            options={"trim": True, "deduplicate": True},
            input_path=path,
            input_hash=hashlib.sha256(content.encode()).hexdigest(),
            input_bytes=len(content.encode()),
            columns_count=len(content.splitlines()[0].split(",")),
            request_hash=str(identifier),
            predicted_seconds=prediction,
        )[0]

    return create
