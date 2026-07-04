from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.activity import ActivityLog
from app.models.comment import Comment
from app.models.enums import ActivityAction, MembershipRole, TaskPriority, TaskStatus
from app.models.project import ProjectMembership
from app.models.task import Task
from app.models.user import User
from app.schemas.auth import MessageResponse, UserSummary
from app.schemas.task import (
    CommentCreate,
    CommentResponse,
    TaskCreate,
    TaskDetailResponse,
    TaskListResponse,
    TaskResponse,
    TaskUpdate,
)
from app.services.activity import log_activity
from app.services.project import ensure_project_member_user, require_project_membership
from app.services.socket_manager import emit_project_event, emit_user_event

router = APIRouter(tags=["tasks"])


def _serialize_comment(comment: Comment) -> CommentResponse:
    return CommentResponse(
        id=str(comment.id),
        body=comment.body,
        created_at=comment.created_at,
        author=UserSummary.model_validate(comment.author),
    )


def _serialize_task(task: Task) -> TaskResponse:
    return TaskResponse(
        id=str(task.id),
        project_id=str(task.project_id),
        title=task.title,
        description=task.description,
        status=task.status,
        priority=task.priority,
        due_date=task.due_date,
        completed_at=task.completed_at,
        created_at=task.created_at,
        updated_at=task.updated_at,
        creator=UserSummary.model_validate(task.creator),
        assignee=UserSummary.model_validate(task.assignee) if task.assignee else None,
        comments_count=len(task.comments),
    )


def _serialize_task_detail(task: Task) -> TaskDetailResponse:
    return TaskDetailResponse(
        **_serialize_task(task).model_dump(),
        comments=[_serialize_comment(comment) for comment in task.comments],
    )


async def _load_task_or_404(
    db: AsyncSession,
    *,
    project_id: UUID,
    task_id: UUID,
) -> Task:
    result = await db.execute(
        select(Task)
        .where(Task.project_id == project_id, Task.id == task_id)
        .options(
            selectinload(Task.creator),
            selectinload(Task.assignee),
            selectinload(Task.comments).selectinload(Comment.author),
        )
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


def _sort_expression(sort_by: str):
    if sort_by == "priority":
        return case(
            (Task.priority == TaskPriority.HIGH, 3),
            (Task.priority == TaskPriority.MEDIUM, 2),
            else_=1,
        )
    if sort_by == "due_date":
        return Task.due_date
    return Task.created_at


def _task_payload(task: Task) -> dict:
    return _serialize_task(task).model_dump(mode="json")


async def _validate_done_permission(
    *,
    membership: ProjectMembership,
    current_user: User,
    assignee_id: UUID | None,
) -> None:
    if membership.role == MembershipRole.OWNER:
        return
    if assignee_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the task assignee or the project owner can mark a task done",
        )


@router.post("/projects/{project_id}/tasks", response_model=TaskDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_task(
    project_id: UUID,
    payload: TaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TaskDetailResponse:
    membership = await require_project_membership(db, user_id=current_user.id, project_id=project_id)

    assignee_user = None
    assignee_uuid = payload.assignee_id
    if assignee_uuid:
        assignee_user = await ensure_project_member_user(
            db,
            project_id=project_id,
            user_id=assignee_uuid,
        )

    if payload.status == TaskStatus.DONE:
        await _validate_done_permission(
            membership=membership,
            current_user=current_user,
            assignee_id=assignee_uuid,
        )

    task = Task(
        project_id=project_id,
        creator_id=current_user.id,
        assignee_id=assignee_uuid,
        title=payload.title.strip(),
        description=payload.description,
        status=payload.status,
        priority=payload.priority,
        due_date=payload.due_date,
        completed_at=datetime.now(UTC) if payload.status == TaskStatus.DONE else None,
    )
    db.add(task)
    await db.flush()
    await log_activity(
        db,
        project_id=str(project_id),
        actor_id=str(current_user.id),
        entity_type="task",
        entity_id=str(task.id),
        action=ActivityAction.TASK_CREATED,
        metadata_json={"title": task.title, "status": task.status.value},
    )
    if assignee_user:
        await log_activity(
            db,
            project_id=str(project_id),
            actor_id=str(current_user.id),
            entity_type="task",
            entity_id=str(task.id),
            action=ActivityAction.TASK_ASSIGNED,
            metadata_json={
                "title": task.title,
                "assigneeId": str(assignee_user.id),
                "assigneeName": assignee_user.name,
            },
        )
    await db.commit()
    task = await _load_task_or_404(db, project_id=project_id, task_id=task.id)
    payload_data = {"projectId": str(project_id), "task": _task_payload(task)}
    await emit_project_event(str(project_id), "task:created", payload_data)
    if task.assignee_id:
        await emit_user_event(str(task.assignee_id), "assigned:changed", payload_data)
    return _serialize_task_detail(task)


@router.get("/projects/{project_id}/tasks", response_model=TaskListResponse)
async def list_tasks(
    project_id: UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    assignee_id: UUID | None = None,
    priority: TaskPriority | None = None,
    search: str | None = None,
    sort_by: str = Query(default="created_at", pattern="^(priority|due_date|created_at)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    status_filter: TaskStatus | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TaskListResponse:
    await require_project_membership(db, user_id=current_user.id, project_id=project_id)

    filters = [Task.project_id == project_id]
    if assignee_id:
        filters.append(Task.assignee_id == assignee_id)
    if priority:
        filters.append(Task.priority == priority)
    if status_filter:
        filters.append(Task.status == status_filter)
    if search:
        filters.append(Task.title.ilike(f"%{search.strip()}%"))

    total_result = await db.execute(select(func.count(Task.id)).where(*filters))
    total = total_result.scalar_one()

    ordering = _sort_expression(sort_by)
    if sort_order == "desc":
        ordering = ordering.desc().nullslast()
    else:
        ordering = ordering.asc().nullslast()

    result = await db.execute(
        select(Task)
        .where(*filters)
        .options(
            selectinload(Task.creator),
            selectinload(Task.assignee),
            selectinload(Task.comments),
        )
        .order_by(ordering, Task.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    tasks = result.scalars().all()
    return TaskListResponse(
        items=[_serialize_task(task) for task in tasks],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/projects/{project_id}/board")
async def get_board(
    project_id: UUID,
    assignee_id: UUID | None = None,
    priority: TaskPriority | None = None,
    search: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, list[dict]]:
    await require_project_membership(db, user_id=current_user.id, project_id=project_id)

    filters = [Task.project_id == project_id]
    if assignee_id:
        filters.append(Task.assignee_id == assignee_id)
    if priority:
        filters.append(Task.priority == priority)
    if search:
        filters.append(Task.title.ilike(f"%{search.strip()}%"))

    result = await db.execute(
        select(Task)
        .where(*filters)
        .options(
            selectinload(Task.creator),
            selectinload(Task.assignee),
            selectinload(Task.comments),
        )
        .order_by(Task.created_at.desc())
    )
    tasks = result.scalars().all()
    grouped = {status.value: [] for status in TaskStatus}
    for task in tasks:
        grouped[task.status.value].append(_task_payload(task))
    return grouped


@router.get("/projects/{project_id}/tasks/{task_id}", response_model=TaskDetailResponse)
async def get_task(
    project_id: UUID,
    task_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TaskDetailResponse:
    await require_project_membership(db, user_id=current_user.id, project_id=project_id)
    task = await _load_task_or_404(db, project_id=project_id, task_id=task_id)
    return _serialize_task_detail(task)


@router.patch("/projects/{project_id}/tasks/{task_id}", response_model=TaskDetailResponse)
async def update_task(
    project_id: UUID,
    task_id: UUID,
    payload: TaskUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> TaskDetailResponse:
    membership = await require_project_membership(db, user_id=current_user.id, project_id=project_id)
    task = await _load_task_or_404(db, project_id=project_id, task_id=task_id)

    original_status = task.status
    original_assignee_id = task.assignee_id

    if "assignee_id" in payload.model_fields_set:
        if payload.assignee_id is None:
            task.assignee_id = None
        else:
            await ensure_project_member_user(
                db,
                project_id=project_id,
                user_id=payload.assignee_id,
            )
            task.assignee_id = payload.assignee_id

    if payload.title is not None:
        task.title = payload.title.strip()
    if payload.description is not None:
        task.description = payload.description
    if payload.priority is not None:
        task.priority = payload.priority
    if "due_date" in payload.model_fields_set:
        task.due_date = payload.due_date

    if payload.status is not None:
        if payload.status == TaskStatus.DONE:
            await _validate_done_permission(
                membership=membership,
                current_user=current_user,
                assignee_id=task.assignee_id,
            )
            task.completed_at = datetime.now(UTC)
        elif original_status == TaskStatus.DONE and payload.status != TaskStatus.DONE:
            task.completed_at = None
        task.status = payload.status

    if payload.status is None and original_status == TaskStatus.DONE and task.status != TaskStatus.DONE:
        task.completed_at = None

    if task.status != TaskStatus.DONE:
        task.completed_at = None

    if task.status == TaskStatus.DONE and task.completed_at is None:
        task.completed_at = datetime.now(UTC)

    if original_status != task.status:
        await log_activity(
            db,
            project_id=str(project_id),
            actor_id=str(current_user.id),
            entity_type="task",
            entity_id=str(task.id),
            action=ActivityAction.TASK_MOVED,
            metadata_json={
                "title": task.title,
                "from": original_status.value,
                "to": task.status.value,
            },
        )

    if original_assignee_id != task.assignee_id:
        await log_activity(
            db,
            project_id=str(project_id),
            actor_id=str(current_user.id),
            entity_type="task",
            entity_id=str(task.id),
            action=ActivityAction.TASK_ASSIGNED,
            metadata_json={
                "title": task.title,
                "assigneeId": str(task.assignee_id) if task.assignee_id else None,
            },
        )

    await db.commit()
    task = await _load_task_or_404(db, project_id=project_id, task_id=task_id)
    event_payload = {"projectId": str(project_id), "task": _task_payload(task)}
    await emit_project_event(str(project_id), "task:updated", event_payload)

    affected_users = {
        str(user_id)
        for user_id in [original_assignee_id, task.assignee_id]
        if user_id is not None
    }
    for user_id in affected_users:
        await emit_user_event(user_id, "assigned:changed", event_payload)

    return _serialize_task_detail(task)


@router.delete("/projects/{project_id}/tasks/{task_id}", response_model=MessageResponse)
async def delete_task(
    project_id: UUID,
    task_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MessageResponse:
    await require_project_membership(db, user_id=current_user.id, project_id=project_id)
    task = await _load_task_or_404(db, project_id=project_id, task_id=task_id)
    assignee_id = task.assignee_id
    await log_activity(
        db,
        project_id=str(project_id),
        actor_id=str(current_user.id),
        entity_type="task",
        entity_id=str(task.id),
        action=ActivityAction.TASK_DELETED,
        metadata_json={"title": task.title},
    )
    await db.delete(task)
    await db.commit()
    payload = {"projectId": str(project_id), "taskId": str(task_id)}
    await emit_project_event(str(project_id), "task:deleted", payload)
    if assignee_id:
        await emit_user_event(str(assignee_id), "assigned:changed", payload)
    return MessageResponse(message="Task deleted")


@router.post("/projects/{project_id}/tasks/{task_id}/comments", response_model=CommentResponse, status_code=status.HTTP_201_CREATED)
async def add_comment(
    project_id: UUID,
    task_id: UUID,
    payload: CommentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> CommentResponse:
    await require_project_membership(db, user_id=current_user.id, project_id=project_id)
    task = await _load_task_or_404(db, project_id=project_id, task_id=task_id)
    comment = Comment(
        task_id=task.id,
        author_id=current_user.id,
        body=payload.body.strip(),
    )
    db.add(comment)
    await db.flush()
    await log_activity(
        db,
        project_id=str(project_id),
        actor_id=str(current_user.id),
        entity_type="comment",
        entity_id=str(comment.id),
        action=ActivityAction.COMMENT_ADDED,
        metadata_json={"taskId": str(task.id), "taskTitle": task.title},
    )
    await db.commit()
    result = await db.execute(
        select(Comment)
        .where(Comment.id == comment.id)
        .options(selectinload(Comment.author))
    )
    comment = result.scalar_one()
    payload_data = {
        "projectId": str(project_id),
        "taskId": str(task.id),
        "comment": _serialize_comment(comment).model_dump(mode="json"),
    }
    await emit_project_event(str(project_id), "comment:added", payload_data)
    if task.assignee_id:
        await emit_user_event(str(task.assignee_id), "assigned:changed", payload_data)
    return _serialize_comment(comment)


@router.get("/tasks/assigned-to-me", response_model=list[TaskResponse])
async def assigned_to_me(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[TaskResponse]:
    result = await db.execute(
        select(Task)
        .join(ProjectMembership, ProjectMembership.project_id == Task.project_id)
        .where(
            Task.assignee_id == current_user.id,
            ProjectMembership.user_id == current_user.id,
        )
        .options(
            selectinload(Task.creator),
            selectinload(Task.assignee),
            selectinload(Task.comments),
        )
        .order_by(
            case(
                (Task.status == TaskStatus.TODO, 1),
                (Task.status == TaskStatus.IN_PROGRESS, 2),
                else_=3,
            ),
            Task.created_at.desc(),
        )
    )
    tasks = result.scalars().all()
    return [_serialize_task(task) for task in tasks]
