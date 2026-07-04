from pydantic import BaseModel

from app.models.enums import TaskStatus
from app.schemas.activity import ActivityResponse


class AssignedStatusCount(BaseModel):
    status: TaskStatus
    count: int


class OpenProjectSummary(BaseModel):
    project_id: str
    project_name: str
    open_tasks: int


class DashboardResponse(BaseModel):
    projects_count: int
    assigned_by_status: list[AssignedStatusCount]
    completed_this_week: int
    busiest_project: OpenProjectSummary | None
    recent_activity: list[ActivityResponse]
