"""model 对其他模块开放的接口。其他模块不能直接使用 model.models 和 model.service。"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest
from app.modules.model import params, service
from app.modules.model.models import ModelDeployment, ModelRoute
from app.modules.model.protocols import runtime_for
from app.modules.model.service import (
    Pin,
    ResolvedModel,
    RouteHealth,
    RouteOption,
    check_pinned,
    lock_deployment,
    lock_route,
    missing_capability,
    missing_grants,
    pin_route,
    pinned_health,
    resolve_pinned,
    route_health,
    route_options,
)

__all__ = [
    "ModelInfo",
    "params",
    "route_param_support",
    "Pin",
    "ResolvedModel",
    "RouteHealth",
    "RouteOption",
    "route_options",
    "check_pinned",
    "info_of_route",
    "lock_deployment",
    "lock_route",
    "missing_capability",
    "missing_grants",
    "names",
    "pin_route",
    "pinned_health",
    "require_granted",
    "resolve_for_runtime",
    "resolve_pinned",
    "resolve_route",
    "route_health",
    "route_model_names",
]


@dataclass(frozen=True)
class ModelInfo:
    """模型的公开信息，不含地址和密钥。"""

    deployment_id: uuid.UUID
    name: str
    model_name: str
    provider_type: str
    api_protocol: str
    runtime_type: str
    capabilities: tuple[str, ...]
    enabled: bool
    scope: str


async def info_of_route(db: AsyncSession, route_id: uuid.UUID) -> ModelInfo:
    r, d, p = await service.load_route(db, route_id)
    return ModelInfo(
        d.id,
        d.name,
        d.model_name,
        p.provider_type,
        p.api_protocol,
        runtime_for(p.provider_type, p.api_protocol),
        tuple(d.capabilities),
        all(x.status == "enabled" for x in (r, d, p)),
        d.scope,
    )


async def route_param_support(db: AsyncSession, route_id: uuid.UUID) -> params.ParamSupport:
    """路由现在指向的模型能接受哪些 Agent 级参数。"""
    _, d, p = await service.load_route(db, route_id)
    return params.support(p.api_protocol, d.model_type, d.max_output_tokens)


async def require_granted(db: AsyncSession, route_id: uuid.UUID, team_id: uuid.UUID) -> None:
    """团队有没有这个模型的授权。"""
    await service.require_granted(db, (await info_of_route(db, route_id)).deployment_id, team_id)


async def resolve_route(db: AsyncSession, route_id: uuid.UUID, team_id: uuid.UUID) -> ModelInfo:
    """路由 → 现在可用的模型。任何一层停用，或团队没有授权，都不能运行。"""
    info = await info_of_route(db, route_id)
    if not info.enabled:
        raise BadRequest("Agent 绑定的模型已停用", code="MODEL_DISABLED")
    await service.require_granted(db, info.deployment_id, team_id)
    return info


async def resolve_for_runtime(db: AsyncSession, deployment_id: uuid.UUID, team_id: uuid.UUID) -> ResolvedModel:
    """真正调用前用：再查一遍状态和授权，并解密密钥。结果只能留在 Worker 内存里。"""
    return await service.resolve_for_runtime(db, deployment_id, team_id)


async def names(db: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    stmt = select(ModelDeployment.id, ModelDeployment.name).where(ModelDeployment.id.in_(set(ids)))
    return dict((await db.execute(stmt)).all())


async def route_model_names(db: AsyncSession, route_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    stmt = (
        select(ModelRoute.id, ModelDeployment.name)
        .join(ModelDeployment, ModelDeployment.id == ModelRoute.deployment_id)
        .where(ModelRoute.id.in_(set(route_ids)))
    )
    return dict((await db.execute(stmt)).all())
