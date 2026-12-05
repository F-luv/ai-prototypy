import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field

from app.core.response import InputSchema, Schema

ProviderType = Literal["anthropic", "openai", "deepseek", "openai_compatible", "local"]
Status = Literal["enabled", "disabled"]
ModelType = Literal["chat", "reasoning"]
Capability = Literal["tools", "vision", "streaming", "structured_output", "long_context", "reasoning"]
Protocol = Literal["anthropic_messages", "openai_chat"]
Scope = Literal["global", "team"]
# 密钥会放进请求头，只能是没有空格的可见字符
ApiKey = Annotated[str, Field(min_length=1, max_length=2000, pattern=r"^[\x21-\x7e]+$")]
MaxTokens = Annotated[int, Field(ge=16, le=200_000)]
Temperature = Annotated[float, Field(ge=0, le=2)]
Timeout = Annotated[int, Field(ge=10, le=1800)]


class ProviderIn(InputSchema):
    name: str = Field(min_length=1, max_length=100)
    provider_type: ProviderType
    # 不传就用这类供应商的默认协议
    api_protocol: Protocol | None = None
    base_url: str = Field(max_length=500)
    api_key: ApiKey | None = None


class ProviderUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    base_url: str | None = Field(None, max_length=500)
    # 不传或 null 都表示保留原密钥。清除要用单独的接口
    api_key: ApiKey | None = None
    status: Status | None = None
    # 改动会影响锁定了旧配置的版本时，服务器先返回影响清单和确认凭证；确认后带上它再提交
    confirm_token: str | None = Field(None, max_length=2000)


class ProviderOut(Schema):
    id: uuid.UUID
    name: str
    provider_type: str
    api_protocol: str
    base_url: str
    status: str
    created_at: datetime
    has_credential: bool = False
    api_key_masked: str | None = None


class DeploymentIn(InputSchema):
    provider_id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    model_name: str = Field(min_length=1, max_length=200)
    model_type: ModelType = "chat"
    capabilities: list[Capability] = []
    max_output_tokens: MaxTokens | None = None
    temperature: Temperature | None = None
    timeout_seconds: Timeout | None = None
    scope: Scope = "team"
    team_ids: list[uuid.UUID] = Field([], max_length=500)


class DeploymentUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    model_name: str | None = Field(None, min_length=1, max_length=200)
    model_type: ModelType | None = None
    capabilities: list[Capability] | None = None
    status: Status | None = None
    # 这三项传 null 表示清空，恢复供应商默认值
    max_output_tokens: MaxTokens | None = None
    temperature: Temperature | None = None
    timeout_seconds: Timeout | None = None
    scope: Scope | None = None
    team_ids: list[uuid.UUID] | None = Field(None, max_length=500)
    confirm_token: str | None = Field(None, max_length=2000)


class DeploymentOut(Schema):
    id: uuid.UUID
    provider_id: uuid.UUID
    provider_name: str = ""
    provider_type: str = ""
    api_protocol: str = ""
    # 能在哪个 Runtime 里运行
    runtime_type: str = ""
    name: str
    model_name: str
    model_type: str
    capabilities: list[str]
    status: str
    max_output_tokens: int | None
    temperature: float | None
    timeout_seconds: int | None
    scope: str
    team_ids: list[uuid.UUID] = []
    # untested 没测过，passed 成功，failed 失败，stale 改过配置要重测
    test_state: str = "untested"
    verified_capabilities: dict[str, bool] = {}
    last_test_at: datetime | None
    last_test_ok: bool | None
    last_test_message: str | None
    last_test_code: str | None
    last_test_latency_ms: int | None


class RouteIn(InputSchema):
    code: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,49}$")
    name: str = Field(min_length=1, max_length=100)
    deployment_id: uuid.UUID
    is_default: bool = False


class RouteUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    deployment_id: uuid.UUID | None = None
    is_default: bool | None = None
    status: Status | None = None


class RouteOut(Schema):
    id: uuid.UUID
    code: str
    name: str
    deployment_id: uuid.UUID
    deployment_name: str = ""
    provider_type: str = ""
    runtime_type: str = ""
    is_default: bool
    status: str


class TestResult(Schema):
    ok: bool
    code: str
    message: str
    latency_ms: int
    verified: dict[str, bool] = {}
