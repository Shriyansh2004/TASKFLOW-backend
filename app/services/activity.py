from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.activity import ActivityLog
from app.models.enums import ActivityAction


async def log_activity(
    session: AsyncSession,
    *,
    project_id: str | UUID,
    actor_id: str | UUID | None,
    entity_type: str,
    entity_id: str,
    action: ActivityAction,
    metadata_json: dict,
) -> ActivityLog:
    activity = ActivityLog(
        project_id=UUID(project_id) if isinstance(project_id, str) else project_id,
        actor_id=UUID(actor_id) if isinstance(actor_id, str) else actor_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        metadata_json=metadata_json,
    )
    session.add(activity)
    await session.flush()
    return activity
