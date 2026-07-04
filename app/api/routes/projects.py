from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.activity import ActivityLog
from app.models.enums import ActivityAction, MembershipRole
from app.models.project import Project, ProjectMembership
from app.models.task import Task
from app.models.user import User
from app.schemas.activity import ActivityResponse
from app.schemas.auth import MessageResponse, UserSummary
from app.schemas.project import (
    InviteMemberRequest,
    MembershipResponse,
    ProjectCreate,
    ProjectDetailResponse,
    ProjectResponse,
)
from app.services.activity import log_activity
from app.services.project import (
    get_project_membership,
    get_project_with_members,
    get_user_by_email,
    require_project_membership,
    require_project_owner,
)
from app.services.socket_manager import emit_project_event, emit_user_event, remove_user_from_project_room

router = APIRouter(prefix="/projects", tags=["projects"])


def _serialize_membership(membership: ProjectMembership) -> MembershipResponse:
    return MembershipResponse(
        id=str(membership.id),
        role=membership.role,
        joined_at=membership.joined_at,
        user=UserSummary.model_validate(membership.user),
    )


def _serialize_project(project: Project, role: MembershipRole) -> ProjectResponse:
    members_count = len(project.memberships) if project.memberships is not None else 0
    return ProjectResponse(
        id=str(project.id),
        name=project.name,
        description=project.description,
        owner_id=str(project.owner_id),
        created_at=project.created_at,
        updated_at=project.updated_at,
        role=role,
        members_count=members_count,
    )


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


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ProjectResponse:
    project = Project(
        name=payload.name.strip(),
        description=payload.description.strip() if payload.description else None,
        owner_id=current_user.id,
    )
    db.add(project)
    await db.flush()

    membership = ProjectMembership(
        project_id=project.id,
        user_id=current_user.id,
        role=MembershipRole.OWNER,
    )
    db.add(membership)
    await db.commit()
    await db.refresh(project)
    return ProjectResponse(
        id=str(project.id),
        name=project.name,
        description=project.description,
        owner_id=str(project.owner_id),
        created_at=project.created_at,
        updated_at=project.updated_at,
        role=MembershipRole.OWNER,
        members_count=1,
    )


@router.get("", response_model=list[ProjectResponse])
async def list_projects(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ProjectResponse]:
    result = await db.execute(
        select(ProjectMembership)
        .where(ProjectMembership.user_id == current_user.id)
        .options(joinedload(ProjectMembership.project).selectinload(Project.memberships))
        .order_by(ProjectMembership.joined_at.desc())
    )
    memberships = result.unique().scalars().all()
    return [_serialize_project(row.project, row.role) for row in memberships]


@router.get("/{project_id}", response_model=ProjectDetailResponse)
async def get_project(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ProjectDetailResponse:
    membership = await require_project_membership(
        db,
        user_id=current_user.id,
        project_id=project_id,
    )
    project = await get_project_with_members(db, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    return ProjectDetailResponse(
        **_serialize_project(project, membership.role).model_dump(),
        memberships=[_serialize_membership(item) for item in project.memberships],
    )


@router.get("/{project_id}/members", response_model=list[MembershipResponse])
async def list_members(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[MembershipResponse]:
    await require_project_membership(db, user_id=current_user.id, project_id=project_id)
    project = await get_project_with_members(db, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [_serialize_membership(item) for item in project.memberships]


@router.post("/{project_id}/invite", response_model=MembershipResponse)
async def invite_member(
    project_id: UUID,
    payload: InviteMemberRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MembershipResponse:
    await require_project_owner(db, user_id=current_user.id, project_id=project_id)
    invited_user = await get_user_by_email(db, payload.email)
    if invited_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No registered user found for that email",
        )

    existing = await get_project_membership(
        db,
        user_id=invited_user.id,
        project_id=project_id,
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That user is already a member of this project",
        )

    membership = ProjectMembership(
        project_id=project_id,
        user_id=invited_user.id,
        role=MembershipRole.MEMBER,
    )
    db.add(membership)
    await db.flush()
    await log_activity(
        db,
        project_id=str(project_id),
        actor_id=str(current_user.id),
        entity_type="membership",
        entity_id=str(membership.id),
        action=ActivityAction.MEMBER_INVITED,
        metadata_json={
            "email": invited_user.email,
            "userId": str(invited_user.id),
            "name": invited_user.name,
        },
    )
    await db.commit()
    result = await db.execute(
        select(ProjectMembership)
        .where(ProjectMembership.id == membership.id)
        .options(selectinload(ProjectMembership.user))
    )
    membership = result.scalar_one()

    payload_data = {
        "projectId": str(project_id),
        "member": {
            "id": str(membership.id),
            "role": membership.role.value,
            "joinedAt": membership.joined_at.isoformat(),
            "user": UserSummary.model_validate(membership.user).model_dump(mode="json"),
        },
    }
    await emit_project_event(str(project_id), "member:invited", payload_data)
    await emit_user_event(str(invited_user.id), "project:invited", payload_data)
    return _serialize_membership(membership)


@router.delete("/{project_id}/members/{member_id}", response_model=MessageResponse)
async def remove_member(
    project_id: UUID,
    member_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MessageResponse:
    await require_project_owner(db, user_id=current_user.id, project_id=project_id)
    membership = await get_project_membership(db, user_id=member_id, project_id=project_id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    if membership.role == MembershipRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The project owner cannot be removed",
        )

    unassign_result = await db.execute(
        update(Task)
        .where(Task.project_id == project_id, Task.assignee_id == member_id)
        .values(assignee_id=None)
    )
    unassigned_count = unassign_result.rowcount or 0
    removed_user = membership.user
    await log_activity(
        db,
        project_id=str(project_id),
        actor_id=str(current_user.id),
        entity_type="membership",
        entity_id=str(membership.id),
        action=ActivityAction.MEMBER_REMOVED,
        metadata_json={
            "userId": str(removed_user.id),
            "name": removed_user.name,
            "email": removed_user.email,
            "unassignedTasks": unassigned_count,
        },
    )
    await db.delete(membership)
    await db.commit()

    await remove_user_from_project_room(str(member_id), str(project_id))
    project_payload = {
        "projectId": str(project_id),
        "userId": str(member_id),
        "unassignedTasks": unassigned_count,
    }
    await emit_project_event(str(project_id), "member:removed", project_payload)
    await emit_user_event(
        str(member_id),
        "project:access-removed",
        project_payload,
    )
    return MessageResponse(message="Member removed")


@router.get("/{project_id}/activity", response_model=list[ActivityResponse])
async def get_activity_feed(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ActivityResponse]:
    await require_project_membership(db, user_id=current_user.id, project_id=project_id)
    result = await db.execute(
        select(ActivityLog)
        .where(ActivityLog.project_id == project_id)
        .options(selectinload(ActivityLog.actor))
        .order_by(ActivityLog.created_at.desc())
        .limit(50)
    )
    activities = result.scalars().all()
    return [_serialize_activity(activity) for activity in activities]


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    await require_project_owner(db, user_id=current_user.id, project_id=project_id)
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    await db.delete(project)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
