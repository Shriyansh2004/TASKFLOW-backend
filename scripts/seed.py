from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select

from app.core.security import hash_password
from app.db.session import AsyncSessionLocal
from app.models.activity import ActivityLog
from app.models.comment import Comment
from app.models.enums import ActivityAction, MembershipRole, TaskPriority, TaskStatus
from app.models.project import Project, ProjectMembership
from app.models.task import Task
from app.models.user import User
from app.services.activity import log_activity


async def get_or_create_user(session, *, name: str, email: str, password: str) -> User:
    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user:
        user.name = name
        user.password_hash = hash_password(password)
        return user

    user = User(
        name=name,
        email=email,
        password_hash=hash_password(password),
    )
    session.add(user)
    await session.flush()
    return user


async def seed() -> None:
    async with AsyncSessionLocal() as session:
        owner = await get_or_create_user(
            session,
            name="Alex Owner",
            email="alex@taskflow.dev",
            password="StrongPass1",
        )
        member = await get_or_create_user(
            session,
            name="Maya Member",
            email="maya@taskflow.dev",
            password="StrongPass1",
        )

        project_result = await session.execute(
            select(Project).where(Project.name == "TaskFlow Demo Project")
        )
        project = project_result.scalar_one_or_none()
        if project is None:
            project = Project(
                name="TaskFlow Demo Project",
                description="A shared seeded workspace for evaluating collaboration flows.",
                owner_id=owner.id,
            )
            session.add(project)
            await session.flush()

        membership_result = await session.execute(
            select(ProjectMembership).where(ProjectMembership.project_id == project.id)
        )
        memberships = membership_result.scalars().all()
        if not any(item.user_id == owner.id for item in memberships):
            session.add(
                ProjectMembership(
                    project_id=project.id,
                    user_id=owner.id,
                    role=MembershipRole.OWNER,
                )
            )
        if not any(item.user_id == member.id for item in memberships):
            session.add(
                ProjectMembership(
                    project_id=project.id,
                    user_id=member.id,
                    role=MembershipRole.MEMBER,
                )
            )

        await session.flush()

        await session.execute(
            delete(Comment).where(
                Comment.task_id.in_(select(Task.id).where(Task.project_id == project.id))
            )
        )
        await session.execute(delete(Task).where(Task.project_id == project.id))
        await session.execute(delete(ActivityLog).where(ActivityLog.project_id == project.id))
        await session.flush()

        assigned_task = Task(
            project_id=project.id,
            creator_id=owner.id,
            assignee_id=member.id,
            title="Prepare launch checklist",
            description="Create a go-live checklist and confirm release ownership.",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.HIGH,
            due_date=date.today() + timedelta(days=2),
        )
        done_task = Task(
            project_id=project.id,
            creator_id=member.id,
            assignee_id=member.id,
            title="Share retro notes",
            description="Post the project retrospective notes for the team.",
            status=TaskStatus.DONE,
            priority=TaskPriority.MEDIUM,
            completed_at=datetime.now(UTC) - timedelta(days=1),
        )
        todo_task = Task(
            project_id=project.id,
            creator_id=owner.id,
            assignee_id=None,
            title="Backlog triage",
            description="Review incoming work and assign initial priorities.",
            status=TaskStatus.TODO,
            priority=TaskPriority.LOW,
        )
        session.add_all([assigned_task, done_task, todo_task])
        await session.flush()

        comment = Comment(
            task_id=assigned_task.id,
            author_id=member.id,
            body="I will share the first draft in the afternoon.",
        )
        session.add(comment)
        await session.flush()

        await log_activity(
            session,
            project_id=project.id,
            actor_id=owner.id,
            entity_type="task",
            entity_id=str(assigned_task.id),
            action=ActivityAction.TASK_CREATED,
            metadata_json={"title": assigned_task.title, "status": assigned_task.status.value},
        )
        await log_activity(
            session,
            project_id=project.id,
            actor_id=owner.id,
            entity_type="task",
            entity_id=str(assigned_task.id),
            action=ActivityAction.TASK_ASSIGNED,
            metadata_json={
                "title": assigned_task.title,
                "assigneeId": str(member.id),
                "assigneeName": member.name,
            },
        )
        await log_activity(
            session,
            project_id=project.id,
            actor_id=member.id,
            entity_type="comment",
            entity_id=str(comment.id),
            action=ActivityAction.COMMENT_ADDED,
            metadata_json={"taskId": str(assigned_task.id), "taskTitle": assigned_task.title},
        )

        await session.commit()

        print("Seed complete.")
        print("Owner:", owner.email, "/ StrongPass1")
        print("Member:", member.email, "/ StrongPass1")
        print("Project:", project.name)


if __name__ == "__main__":
    asyncio.run(seed())
