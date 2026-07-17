import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_create_job(client: AsyncClient):
    proj = await client.post("/api/v1/projects", json={"name": "Job Test"})
    pid = proj.json()["id"]

    resp = await client.post(f"/api/v1/projects/{pid}/jobs", json={})
    assert resp.status_code == 202
    data = resp.json()
    assert data["status"] == "pending"
    assert data["job_type"] == "test_job"
    assert "idempotency_key" in data
    assert data["progress_percent"] == 0


@pytest.mark.asyncio
async def test_create_job_idempotent(client: AsyncClient):
    proj = await client.post("/api/v1/projects", json={"name": "Idempotent Test"})
    pid = proj.json()["id"]

    resp1 = await client.post(f"/api/v1/projects/{pid}/jobs", json={})
    assert resp1.status_code == 202
    key = resp1.json()["idempotency_key"]
    job_id = resp1.json()["id"]

    resp2 = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={"idempotency_key": key},
    )
    assert resp2.status_code == 200
    assert resp2.json()["id"] == job_id
    assert resp2.json()["idempotency_key"] == key


@pytest.mark.asyncio
async def test_create_job_idempotent_deterministic(client: AsyncClient):
    proj = await client.post("/api/v1/projects", json={"name": "Deterministic"})
    pid = proj.json()["id"]

    resp1 = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={"input_json": {"a": 1, "b": 2}},
    )
    key1 = resp1.json()["idempotency_key"]

    resp2 = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={"input_json": {"b": 2, "a": 1}},
    )
    key2 = resp2.json()["idempotency_key"]

    assert key1 == key2, "Same input in different order should produce same key"


@pytest.mark.asyncio
async def test_create_job_nonexistent_project(client: AsyncClient):
    resp = await client.post("/api/v1/projects/nonexistent/jobs", json={})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_get_job(client: AsyncClient):
    proj = await client.post("/api/v1/projects", json={"name": "Get Job"})
    pid = proj.json()["id"]
    job = await client.post(f"/api/v1/projects/{pid}/jobs", json={})
    job_id = job.json()["id"]

    resp = await client.get(f"/api/v1/jobs/{job_id}")
    assert resp.status_code == 200
    assert resp.json()["id"] == job_id
    assert resp.json()["status"] == "pending"


@pytest.mark.asyncio
async def test_get_job_not_found(client: AsyncClient):
    resp = await client.get("/api/v1/jobs/nonexistent")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_cancel_job(client: AsyncClient):
    proj = await client.post("/api/v1/projects", json={"name": "Cancel Test"})
    pid = proj.json()["id"]
    job = await client.post(f"/api/v1/projects/{pid}/jobs", json={})
    job_id = job.json()["id"]

    resp = await client.post(f"/api/v1/jobs/{job_id}/cancel", json={})
    assert resp.status_code == 200
    assert resp.json()["cancel_requested"] is True


@pytest.mark.asyncio
async def test_cancel_job_not_found(client: AsyncClient):
    resp = await client.post("/api/v1/jobs/nonexistent/cancel", json={})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_health_check(client: AsyncClient):
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
