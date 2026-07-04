import enum

from sqlalchemy import Enum as SQLAlchemyEnum


class MembershipRole(str, enum.Enum):
    OWNER = "owner"
    MEMBER = "member"


class TaskStatus(str, enum.Enum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class TaskPriority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ActivityAction(str, enum.Enum):
    TASK_CREATED = "task_created"
    TASK_MOVED = "task_moved"
    TASK_ASSIGNED = "task_assigned"
    TASK_DELETED = "task_deleted"
    MEMBER_INVITED = "member_invited"
    MEMBER_REMOVED = "member_removed"
    COMMENT_ADDED = "comment_added"


def values_enum(enum_cls: type[enum.Enum], *, name: str) -> SQLAlchemyEnum:
    return SQLAlchemyEnum(
        enum_cls,
        name=name,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )
