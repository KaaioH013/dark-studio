import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_create_project(client: AsyncClient):
    resp = await client.post(
        "/api/v1/projects",
        json={"name": "Test Project", "topic": "Testing", "content_mode": "factual"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Test Project"
    assert data["topic"] == "Testing"
    assert data["content_mode"] == "factual"
    assert data["status"] == "draft"
    assert "id" in data


@pytest.mark.asyncio
async def test_create_project_minimal(client: AsyncClient):
    resp = await client.post("/api/v1/projects", json={"name": "Minimal"})
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Minimal"
    assert data["content_mode"] == "commentary"
    assert data["language"] == "pt-BR"
    assert data["aspect_ratio"] == "16:9"


@pytest.mark.asyncio
async def test_create_project_invalid_name(client: AsyncClient):
    resp = await client.post("/api/v1/projects", json={"name": ""})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_project_invalid_content_mode(client: AsyncClient):
    resp = await client.post(
        "/api/v1/projects",
        json={"name": "Test", "content_mode": "invalid_mode"},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_project_max_cost_usd_valid(client: AsyncClient):
    resp = await client.post(
        "/api/v1/projects",
        json={"name": "Test", "max_cost_usd": 10.50},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["max_cost_usd"] == "10.5000"


@pytest.mark.asyncio
async def test_create_project_max_cost_usd_negative(client: AsyncClient):
    resp = await client.post(
        "/api/v1/projects",
        json={"name": "Test", "max_cost_usd": -1},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_list_projects(client: AsyncClient):
    await client.post("/api/v1/projects", json={"name": "P1"})
    await client.post("/api/v1/projects", json={"name": "P2"})
    resp = await client.get("/api/v1/projects")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) >= 2


@pytest.mark.asyncio
async def test_get_project(client: AsyncClient):
    resp = await client.post("/api/v1/projects", json={"name": "Get Me"})
    pid = resp.json()["id"]
    resp = await client.get(f"/api/v1/projects/{pid}")
    assert resp.status_code == 200
    assert resp.json()["name"] == "Get Me"


@pytest.mark.asyncio
async def test_get_project_not_found(client: AsyncClient):
    resp = await client.get("/api/v1/projects/nonexistent")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_update_project(client: AsyncClient):
    resp = await client.post("/api/v1/projects", json={"name": "Original"})
    pid = resp.json()["id"]
    resp = await client.patch(
        f"/api/v1/projects/{pid}",
        json={"name": "Updated", "topic": "New Topic"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Updated"
    assert data["topic"] == "New Topic"


@pytest.mark.asyncio
async def test_update_project_not_found(client: AsyncClient):
    resp = await client.patch(
        "/api/v1/projects/nonexistent",
        json={"name": "Update"},
    )
    assert resp.status_code == 404
