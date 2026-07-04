from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.enums import MembershipRole
from app.schemas.auth import UserSummary


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)


class ProjectUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)


class InviteMemberRequest(BaseModel):
    email: EmailStr


class MembershipResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: MembershipRole
    joined_at: datetime
    user: UserSummary


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str | None
    owner_id: str
    created_at: datetime
    updated_at: datetime
    role: MembershipRole
    members_count: int


class ProjectDetailResponse(ProjectResponse):
    memberships: list[MembershipResponse]
