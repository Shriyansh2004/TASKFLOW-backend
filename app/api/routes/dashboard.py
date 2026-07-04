from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.activity import ActivityLog
from app.models.enums import TaskStatus
from app.models.project import Project, ProjectMembership
from app.models.task import Task
from app.models.user import User
from app.schemas.activity import ActivityResponse
from app.schemas.auth import UserSummary
from app.schemas.dashboard import AssignedStatusCount, DashboardResponse, OpenProjectSummary

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _serialize_activity(activity: ActivityLog) -> ActivityResponse:
    return ActivityResponse(
        id=str(activity.id),
        project_id=str(activity.project_id),
        entity_type=activity.entity_type,
        entity_id=activity.entity_id,
        action=activity.action,
        metadata_json=activity.metadata_json,
        created_at=activity.created_at,
        actor=UserSummary.model_validate(activity.actor) if activity.actor else None,
    )


@router.get("", response_model=DashboardResponse)
async def get_dashboard(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DashboardResponse:
    projects_count_result = await db.execute(
        select(func.count(ProjectMembership.id)).where(ProjectMembership.user_id == current_user.id)
    )
    projects_count = projects_count_result.scalar_one()

    assigned_result = await db.execute(
        select(Task.status, func.count(Task.id))
        .where(Task.assignee_id == current_user.id)
        .group_by(Task.status)
    )
    assigned_counts = {
        status: count for status, count in assigned_result.all()
    }
    assigned_by_status = [
        AssignedStatusCount(status=status_value, count=assigned_counts.get(status_value, 0))
        for status_value in TaskStatus
    ]

    week_start = datetime.now(UTC) - timedelta(days=datetime.now(UTC).weekday())
    completed_result = await db.execute(
        select(func.count(Task.id)).where(
            Task.assignee_id == current_user.id,
            Task.status == TaskStatus.DONE,
            Task.completed_at.is_not(None),
            Task.completed_at >= week_start,
        )
    )
    completed_this_week = completed_result.scalar_one()

    busiest_result = await db.execute(
        select(
            Task.project_id,
            Project.name,
            func.count(Task.id).label("open_tasks"),
        )
        .join(Project, Project.id == Task.project_id)
        .join(ProjectMembership, ProjectMembership.project_id == Task.project_id)
        .where(
            ProjectMembership.user_id == current_user.id,
            Task.status != TaskStatus.DONE,
        )
        .group_by(Task.project_id, Project.name)
        .order_by(func.count(Task.id).desc())
        .limit(1)
    )
    busiest_row = busiest_result.first()
    busiest_project = None
    if busiest_row:
        busiest_project = OpenProjectSummary(
            project_id=str(busiest_row.project_id),
            project_name=busiest_row.name,
            open_tasks=busiest_row.open_tasks,
        )

    activity_result = await db.execute(
        select(ActivityLog)
        .join(ProjectMembership, ProjectMembership.project_id == ActivityLog.project_id)
        .where(ProjectMembership.user_id == current_user.id)
        .options(selectinload(ActivityLog.actor))
        .order_by(ActivityLog.created_at.desc())
        .limit(10)
    )
    activities = activity_result.scalars().all()

    return DashboardResponse(
        projects_count=projects_count,
        assigned_by_status=assigned_by_status,
        completed_this_week=completed_this_week,
        busiest_project=busiest_project,
        recent_activity=[_serialize_activity(item) for item in activities],
    )
