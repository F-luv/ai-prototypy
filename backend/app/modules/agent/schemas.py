import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator

from app.core.response import InputSchema, Schema

RuntimeType = Literal["claude", "generic"]
# tool_default 按工具自己的策略；confirm_all 每次都要人工确认；no_tools 禁用全部工具
PermissionPolicy = Literal["tool_default", "confirm_all", "no_tools"]


class ModelParams(InputSchema):
    """Agent 级模型参数。不设置就沿用模型中心的配置，不额外发送。"""

    temperature: float | None = Field(None, ge=0, le=2)
    max_output_tokens: int | None = Field(None, ge=16, le=200_000)


class VariableDef(InputSchema):
    """输入变量：只用在系统提示词里的非敏感业务数据。不能放密码、密钥。"""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    label: str = Field("", max_length=50)
    type: Literal["text", "enum"] = "text"
    required: bool = False
    default: str | None = Field(None, max_length=2000)
    options: list[str] = Field([], max_length=50)
    max_length: int | None = Field(None, ge=1, le=2000)
    description: str = Field("", max_length=200)

    @field_validator("options")
    @classmethod
    def _options(cls, v: list[str]) -> list[str]:
        if any(not (1 <= len(x) <= 100) for x in v):
            raise ValueError("每个选项 1 到 100 个字")
        return v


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
    # 2.3.3 新增。不传（None）表示保持现在的设置，老版本的页面和接口调用不会把它们清空
    model_params: ModelParams | None = None
    variables: list[VariableDef] | None = Field(None, max_length=20)
    opening: str | None = Field(None, max_length=2000)


class AgentUpdate(AgentConfig):
    # 打开编辑时看到的 revision。对不上说明别人改过，返回 409 AGENT_EDIT_CONFLICT
    expected_revision: int = Field(ge=0)


class AgentIn(AgentConfig):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,49}$")
    team_id: uuid.UUID


class CopyIn(InputSchema):
    """复制成新草稿。source 取 draft（复制草稿）或已发布版本的编号。"""

    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,49}$")
    name: str = Field(min_length=1, max_length=100)
    team_id: uuid.UUID
    source: str = "draft"
    # 原来的模型对目标团队不能用时，要用户明确选一个；不会自动换成默认模型
    model_route_id: uuid.UUID | None = None
    # 用户确认后，去掉目标团队不能用的工具和 Skill
    drop_unusable: bool = False
    # 只预览，不创建
    dry_run: bool = False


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
    model_params: dict[str, Any] = {}
    variables: list[dict[str, Any]] = []
    opening: str = ""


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
    model_params: dict[str, Any] = {}
    variables: list[dict[str, Any]] = []
    opening: str = ""
    source_revision: int | None = None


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
    # 线上版本的输入变量定义和开场白（开场白只在界面显示，不发给模型）
    variables: list[dict[str, Any]] = []
    opening: str = ""
