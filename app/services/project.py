from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models.project import Project, ProjectMembership
from app.models.user import User


async def get_project_membership(
    session: AsyncSession,
    *,
    user_id: UUID,
    project_id: UUID,
) -> ProjectMembership | None:
    result = await session.execute(
        select(ProjectMembership)
        .where(
            ProjectMembership.user_id == user_id,
            ProjectMembership.project_id == project_id,
        )
        .options(
            joinedload(ProjectMembership.project),
            joinedload(ProjectMembership.user),
        )
    )
    return result.scalar_one_or_none()


async def require_project_membership(
    session: AsyncSession,
    *,
    user_id: UUID,
    project_id: UUID,
) -> ProjectMembership:
    membership = await get_project_membership(
        session,
        user_id=user_id,
        project_id=project_id,
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return membership


async def require_project_owner(
    session: AsyncSession,
    *,
    user_id: UUID,
    project_id: UUID,
) -> ProjectMembership:
    membership = await require_project_membership(
        session,
        user_id=user_id,
        project_id=project_id,
    )
    if membership.role.value != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the project owner can perform this action",
        )
    return membership


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    result = await session.execute(select(User).where(User.email == email.lower()))
    return result.scalar_one_or_none()


async def ensure_project_member_user(
    session: AsyncSession,
    *,
    project_id: UUID,
    user_id: UUID,
) -> User:
    result = await session.execute(
        select(User)
        .join(ProjectMembership, ProjectMembership.user_id == User.id)
        .where(
            ProjectMembership.project_id == project_id,
            ProjectMembership.user_id == user_id,
        )
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Assignee must be a member of this project",
        )
    return user


async def get_project_with_members(
    session: AsyncSession,
    project_id: UUID,
) -> Project | None:
    result = await session.execute(
        select(Project)
        .where(Project.id == project_id)
        .options(
            joinedload(Project.memberships).joinedload(ProjectMembership.user),
        )
    )
    return result.unique().scalar_one_or_none()
