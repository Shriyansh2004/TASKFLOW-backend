import asyncio
import os
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

os.environ.setdefault("APP_NAME", "TaskFlow API")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_PREFIX", "/api")
os.environ.setdefault("FRONTEND_URL", "http://localhost:3000")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test_taskflow.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "15")
os.environ.setdefault("REFRESH_TOKEN_EXPIRE_DAYS", "7")
os.environ.setdefault("ACCESS_TOKEN_AUDIENCE", "taskflow-access")
os.environ.setdefault("REFRESH_TOKEN_AUDIENCE", "taskflow-refresh")
os.environ.setdefault("PASSWORD_MIN_LENGTH", "8")
os.environ.setdefault("SECURE_COOKIES", "false")
os.environ.setdefault("SOCKET_PATH", "/socket.io")

from app.api.deps import get_db
from app.db.base import Base
from app.main import fastapi_app

TEST_DATABASE_URL = os.environ["DATABASE_URL"]

engine = create_async_engine(
    TEST_DATABASE_URL,
    future=True,
)
TestingSessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False)


async def override_get_db():
    async with TestingSessionLocal() as session:
        yield session


async def reset_database():
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)


@pytest.fixture(autouse=True)
def setup_database():
    asyncio.run(reset_database())
    fastapi_app.dependency_overrides[get_db] = override_get_db
    yield
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def client():
    with TestClient(fastapi_app) as test_client:
        yield test_client


def signup_and_get_token(client: TestClient, *, name: str, email: str, password: str):
    response = client.post(
        "/api/auth/signup",
        json={"name": name, "email": email, "password": password},
    )
    assert response.status_code == 201, response.text
    return response.json()["access_token"]


def login_and_get_token(client: TestClient, *, email: str, password: str):
    response = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def auth_headers(token: str):
    return {"Authorization": f"Bearer {token}"}


def create_project(client: TestClient, token: str, name: str = "Project Alpha"):
    response = client.post(
        "/api/projects",
        headers=auth_headers(token),
        json={"name": name, "description": "Shared project"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def me_id(client: TestClient, token: str):
    response = client.get("/api/auth/me", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return response.json()["id"]


def invite_member(client: TestClient, token: str, project_id: str, email: str):
    response = client.post(
        f"/api/projects/{project_id}/invite",
        headers=auth_headers(token),
        json={"email": email},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_refresh_flow_rotates_and_logout_revokes_cookie(client: TestClient):
    signup_response = client.post(
        "/api/auth/signup",
        json={
            "name": "Alice",
            "email": "alice@example.com",
            "password": "StrongPass1",
        },
    )
    assert signup_response.status_code == 201, signup_response.text
    first_token = signup_response.json()["access_token"]
    assert client.cookies.get("taskflow_refresh_token")

    refresh_response = client.post("/api/auth/refresh")
    assert refresh_response.status_code == 200, refresh_response.text
    refreshed_token = refresh_response.json()["access_token"]
    assert refreshed_token != first_token

    me_response = client.get("/api/auth/me", headers=auth_headers(refreshed_token))
    assert me_response.status_code == 200, me_response.text
    assert me_response.json()["email"] == "alice@example.com"

    logout_response = client.post("/api/auth/logout")
    assert logout_response.status_code == 200, logout_response.text

    refresh_after_logout = client.post("/api/auth/refresh")
    assert refresh_after_logout.status_code == 401


def test_new_signup_can_load_empty_dashboard(client: TestClient):
    token = signup_and_get_token(
        client,
        name="Fresh User",
        email="fresh@example.com",
        password="StrongPass1",
    )

    dashboard_response = client.get("/api/dashboard", headers=auth_headers(token))
    assert dashboard_response.status_code == 200, dashboard_response.text
    assert dashboard_response.json() == {
        "projects_count": 0,
        "assigned_by_status": [
            {"status": "todo", "count": 0},
            {"status": "in_progress", "count": 0},
            {"status": "done", "count": 0},
        ],
        "completed_this_week": 0,
        "busiest_project": None,
        "recent_activity": [],
    }


def test_non_assignee_member_cannot_mark_task_done(client: TestClient):
    owner_token = signup_and_get_token(
        client,
        name="Owner",
        email="owner@example.com",
        password="StrongPass1",
    )
    member_token = signup_and_get_token(
        client,
        name="Member One",
        email="member1@example.com",
        password="StrongPass1",
    )
    other_member_token = signup_and_get_token(
        client,
        name="Member Two",
        email="member2@example.com",
        password="StrongPass1",
    )

    project = create_project(client, owner_token)
    invite_member(client, owner_token, project["id"], "member1@example.com")
    invite_member(client, owner_token, project["id"], "member2@example.com")
    member_id = me_id(client, member_token)

    task_response = client.post(
        f"/api/projects/{project['id']}/tasks",
        headers=auth_headers(owner_token),
        json={
            "title": "Ship release",
            "description": "Coordinate the launch",
            "status": "todo",
            "priority": "high",
            "due_date": str(date.today() + timedelta(days=2)),
            "assignee_id": member_id,
        },
    )
    assert task_response.status_code == 201, task_response.text
    task_id = task_response.json()["id"]

    other_member_id = me_id(client, other_member_token)
    assert other_member_id

    forbidden_response = client.patch(
        f"/api/projects/{project['id']}/tasks/{task_id}",
        headers=auth_headers(other_member_token),
        json={"status": "done"},
    )
    assert forbidden_response.status_code == 403, forbidden_response.text
    assert "Only the task assignee or the project owner can mark a task done" in forbidden_response.text


def test_cannot_assign_task_to_non_member(client: TestClient):
    owner_token = signup_and_get_token(
        client,
        name="Owner Three",
        email="owner3@example.com",
        password="StrongPass1",
    )
    outsider_token = signup_and_get_token(
        client,
        name="Outsider",
        email="outsider@example.com",
        password="StrongPass1",
    )
    outsider_id = me_id(client, outsider_token)
    project = create_project(client, owner_token, "Project Gamma")

    task_response = client.post(
        f"/api/projects/{project['id']}/tasks",
        headers=auth_headers(owner_token),
        json={
            "title": "Restricted task",
            "description": "Should reject non-member assignee",
            "status": "todo",
            "priority": "medium",
            "assignee_id": outsider_id,
        },
    )
    assert task_response.status_code == 422, task_response.text
    assert "Assignee must be a member of this project" in task_response.text


def test_removing_member_revokes_access_and_unassigns_tasks(client: TestClient):
    owner_token = signup_and_get_token(
        client,
        name="Owner",
        email="owner2@example.com",
        password="StrongPass1",
    )
    member_token = signup_and_get_token(
        client,
        name="Member",
        email="member3@example.com",
        password="StrongPass1",
    )
    member_id = me_id(client, member_token)

    project = create_project(client, owner_token, "Project Beta")
    invite_member(client, owner_token, project["id"], "member3@example.com")

    task_response = client.post(
        f"/api/projects/{project['id']}/tasks",
        headers=auth_headers(owner_token),
        json={
            "title": "Handle support inbox",
            "description": "Watch incoming issues",
            "status": "todo",
            "priority": "medium",
            "assignee_id": member_id,
        },
    )
    assert task_response.status_code == 201, task_response.text
    task_id = task_response.json()["id"]

    removal_response = client.delete(
        f"/api/projects/{project['id']}/members/{member_id}",
        headers=auth_headers(owner_token),
    )
    assert removal_response.status_code == 200, removal_response.text

    member_project_response = client.get(
        f"/api/projects/{project['id']}",
        headers=auth_headers(member_token),
    )
    assert member_project_response.status_code == 404

    task_detail_response = client.get(
        f"/api/projects/{project['id']}/tasks/{task_id}",
        headers=auth_headers(owner_token),
    )
    assert task_detail_response.status_code == 200, task_detail_response.text
    assert task_detail_response.json()["assignee"] is None
