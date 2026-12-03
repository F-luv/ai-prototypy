import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.response import InputSchema, Schema

ProviderType = Literal["anthropic", "openai", "deepseek", "openai_compatible", "local"]
Status = Literal["enabled", "disabled"]
ModelType = Literal["chat", "reasoning"]
Capability = Literal["tools", "vision", "streaming", "long_context", "reasoning"]


class ProviderIn(InputSchema):
    name: str = Field(min_length=1, max_length=100)
    provider_type: ProviderType
    base_url: str = Field(max_length=500)
    api_key: str | None = Field(None, min_length=1, max_length=500)


class ProviderUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    base_url: str | None = Field(None, max_length=500)
    # 不传表示保留原密钥
    api_key: str | None = Field(None, min_length=1, max_length=500)
    status: Status | None = None


class ProviderOut(Schema):
    id: uuid.UUID
    name: str
    provider_type: str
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


class DeploymentUpdate(InputSchema):
    name: str | None = Field(None, min_length=1, max_length=100)
    model_name: str | None = Field(None, min_length=1, max_length=200)
    model_type: ModelType | None = None
    capabilities: list[Capability] | None = None
    status: Status | None = None


class DeploymentOut(Schema):
    id: uuid.UUID
    provider_id: uuid.UUID
    provider_name: str = ""
    provider_type: str = ""
    name: str
    model_name: str
    model_type: str
    capabilities: list[str]
    status: str
    last_test_at: datetime | None
    last_test_ok: bool | None
    last_test_message: str | None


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
    is_default: bool
    status: str


class TestResult(Schema):
    ok: bool
    message: str
    latency_ms: int
