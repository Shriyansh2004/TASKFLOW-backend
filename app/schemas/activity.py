from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import ActivityAction
from app.schemas.auth import UserSummary


class ActivityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    entity_type: str
    entity_id: str
    action: ActivityAction
    metadata_json: dict
    created_at: datetime
    actor: UserSummary | None
