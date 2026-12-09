from queuepilot.worker import Worker


def upload(client, **kwargs):
    return client.post(
        "/api/jobs", files={"file": ("orders.csv", b"name,amount\nAlice,10\nAlice,10\n")}, **kwargs
    )


def test_submission_to_download_and_persistence(client, settings):
    result = upload(client, data={"operation": "clean", "deduplicate": "true"})
    assert result.status_code == 201
    identifier = result.json()["id"]
    assert client.get(f"/api/jobs/{identifier}/results/summary.json").status_code == 409
    Worker(settings).run_one()
    detail = client.get(f"/api/jobs/{identifier}").json()
    assert detail["state"] == "succeeded"
    assert detail["summary"]["removed_rows"] == 1
    assert "input_path" not in detail and "lease_token" not in detail
    assert (
        client.get(f"/api/jobs/{identifier}/results/cleaned.csv").text == "name,amount\nAlice,10\n"
    )
    assert client.get(f"/api/jobs/{identifier}/results/request.json").status_code == 422
    assert client.get("/api/jobs").json()[0]["id"] == identifier


def test_idempotency_and_conflict(client):
    first = upload(client, headers={"Idempotency-Key": "one"})
    same = upload(client, headers={"Idempotency-Key": "one"})
    assert first.json()["id"] == same.json()["id"]
    different = upload(client, headers={"Idempotency-Key": "one"}, data={"operation": "clean"})
    assert different.status_code == 409
    assert len(client.get("/api/jobs").json()) == 1


def test_input_and_origin_boundaries(client):
    assert client.post("/api/jobs", files={"file": ("bad.exe", b"a\n1")}).status_code == 422
    assert client.post("/api/jobs", files={"file": ("bad.csv", b"\xff")}).status_code == 422
    assert upload(client, headers={"Origin": "https://untrusted.example"}).status_code == 403
    assert client.get("/api/jobs", headers={"Host": "untrusted.example"}).status_code == 400
    assert upload(client, headers={"Content-Length": "40000000"}).status_code == 413
    assert client.get("/api/jobs/not-a-uuid").status_code == 422
    assert client.get("/api/jobs/00000000-0000-0000-0000-000000000000").status_code == 404


def test_cancel_retry_and_model_fallback(client):
    identifier = upload(client).json()["id"]
    assert client.post(f"/api/jobs/{identifier}/cancel").json()["state"] == "cancelled"
    assert client.post(f"/api/jobs/{identifier}/retry").json()["state"] == "queued"
    assert client.post(f"/api/jobs/{identifier}/retry").status_code == 409
    assert client.post("/api/model/train").status_code == 422
    assert client.get("/api/model").json()["trained"] is False
    assert client.put("/api/policy", json={"policy": "shortest"}).json()["policy"] == "shortest"
    assert client.put("/api/policy", json={"policy": "nonsense"}).status_code == 422
    assert client.get("/api/experiments").json()["status"] == "not_run"


def test_storage_allowance_returns_clear_error(client, monkeypatch):
    import queuepilot.app as app_module

    monkeypatch.setattr(app_module, "disk_usage", lambda _: 2 * 1024**3)
    assert upload(client).status_code == 507


def test_chunked_body_limit_and_offline_docs(client, monkeypatch):
    import queuepilot.app as app_module

    monkeypatch.setattr(app_module, "MAX_BYTES", 10)
    chunks = (b"x" * 1024 * 1024 for _ in range(2))
    response = client.post(
        "/api/jobs", content=chunks, headers={"Content-Type": "application/octet-stream"}
    )
    assert response.status_code == 413
    assert client.get("/docs").status_code == 200
    assert "cdn" not in client.get("/docs").text
    assert client.get("/openapi.json").json()["info"]["title"] == "QueuePilot"


def test_nul_bytes_rejected(client):
    assert client.post("/api/jobs", files={"file": ("bad.csv", b"a\n1\x00")}).status_code == 422
