from __future__ import annotations

from collections import defaultdict
from uuid import UUID

import socketio
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings
from app.core.security import decode_token
from app.db.session import AsyncSessionLocal
from app.models.project import ProjectMembership

sio = socketio.AsyncServer(
    async_mode="asgi",
    cors_allowed_origins=settings.cors_origins,
    logger=False,
    engineio_logger=False,
)
connected_users: dict[str, set[str]] = defaultdict(set)


def project_room(project_id: str) -> str:
    return f"project:{project_id}"


def user_room(user_id: str) -> str:
    return f"user:{user_id}"


@sio.event
async def connect(sid: str, environ: dict, auth: dict | None) -> bool:
    token = (auth or {}).get("token")
    if not token:
        return False

    try:
        payload = decode_token(token, settings.access_token_audience, "access")
    except HTTPException:
        return False

    user_id = str(payload["sub"])
    await sio.save_session(sid, {"user_id": user_id})
    connected_users[user_id].add(sid)
    await sio.enter_room(sid, user_room(user_id))
    return True


@sio.event
async def disconnect(sid: str) -> None:
    session = await sio.get_session(sid)
    user_id = session.get("user_id") if session else None
    if user_id:
        connected_users[user_id].discard(sid)
        if not connected_users[user_id]:
            connected_users.pop(user_id, None)


@sio.event
async def join_project(sid: str, data: dict) -> dict:
    session_data = await sio.get_session(sid)
    if not session_data:
        return {"ok": False, "message": "Unauthorized"}

    project_id = data.get("projectId")
    if not project_id:
        return {"ok": False, "message": "Missing projectId"}

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ProjectMembership).where(
                ProjectMembership.project_id == UUID(project_id),
                ProjectMembership.user_id == UUID(session_data["user_id"]),
            )
        )
        membership = result.scalar_one_or_none()
        if membership is None:
            return {"ok": False, "message": "Project access denied"}

    await sio.enter_room(sid, project_room(project_id))
    return {"ok": True}


@sio.event
async def leave_project(sid: str, data: dict) -> None:
    project_id = data.get("projectId")
    if project_id:
        await sio.leave_room(sid, project_room(project_id))


async def emit_project_event(project_id: str, event: str, payload: dict) -> None:
    await sio.emit(event, payload, room=project_room(project_id))


async def emit_user_event(user_id: str, event: str, payload: dict) -> None:
    await sio.emit(event, payload, room=user_room(user_id))


async def remove_user_from_project_room(user_id: str, project_id: str) -> None:
    for sid in list(connected_users.get(user_id, set())):
        await sio.leave_room(sid, project_room(project_id))
