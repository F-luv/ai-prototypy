import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.core.response import InputSchema, Schema

RuntimeType = Literal["claude", "generic"]
# tool_default 按工具自己的策略；confirm_all 每次都要人工确认；no_tools 禁用全部工具
PermissionPolicy = Literal["tool_default", "confirm_all", "no_tools"]


class AgentConfig(InputSchema):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=2000)
    runtime_type: RuntimeType
    model_route_id: uuid.UUID
    system_prompt: str = Field("", max_length=50_000)
    max_turns: int = Field(10, ge=1, le=50)
    permission_policy: PermissionPolicy = "tool_default"
    tool_ids: list[uuid.UUID] = Field([], max_length=100)
    skill_ids: list[uuid.UUID] = Field([], max_length=20)
    grant_team_ids: list[uuid.UUID] = []


class AgentUpdate(AgentConfig):
    # 打开编辑时看到的 revision。对不上说明别人改过，返回 409 AGENT_EDIT_CONFLICT
    expected_revision: int = Field(ge=0)


class AgentIn(AgentConfig):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,49}$")
    team_id: uuid.UUID


class PublishIn(InputSchema):
    release_note: str = Field("", max_length=2000)
    expected_revision: int = Field(ge=0)


class RestoreIn(InputSchema):
    expected_revision: int = Field(ge=0)
    # 预览返回的摘要。预览之后有变化就拒绝
    digest: str = Field(min_length=64, max_length=64)


class AgentOut(Schema):
    id: uuid.UUID
    team_id: uuid.UUID
    team_name: str = ""
    code: str
    name: str
    description: str
    runtime_type: str
    system_prompt: str
    max_turns: int
    permission_policy: str
    status: str
    current_version_id: uuid.UUID | None
    current_version_no: int | None = None
    archived_at: datetime | None = None
    revision: int = 0
    has_unpublished_changes: bool = False
    # 线上版本锁定的模型配置改过，或者查不到：要重新发布才能用
    model_changed: bool = False
    created_at: datetime
    updated_at: datetime
    model_route_id: uuid.UUID | None = None
    tool_ids: list[uuid.UUID] = []
    skill_ids: list[uuid.UUID] = []
    grant_team_ids: list[uuid.UUID] = []


class VersionOut(Schema):
    id: uuid.UUID
    version_no: int
    runtime_type: str
    model_route_id: uuid.UUID
    system_prompt: str
    max_turns: int
    permission_policy: str
    tools: list[dict[str, Any]]
    skills: list[dict[str, Any]]
    release_note: str
    created_at: datetime
    created_by: uuid.UUID | None
    # 锁定的模型。接口地址只给能管理模型的人
    model: dict[str, Any] | None = None


class UsableAgent(Schema):
    """普通用户看到的 Agent。不含 System Prompt。"""

    id: uuid.UUID
    name: str
    description: str
    runtime_type: str
    version_no: int
    model_name: str
    tool_names: list[str]
    # 用户可以以哪些团队的身份使用它
    team_ids: list[uuid.UUID]
