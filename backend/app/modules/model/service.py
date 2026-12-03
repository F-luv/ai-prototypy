import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters import connectivity
from app.core.crypto import get_cipher, mask_secret
from app.core.egress import check_model_url
from app.core.errors import BadRequest, Conflict, NotFound
from app.db.query import like, paginate
from app.modules.agent.models import AgentModelBinding, AgentVersion
from app.modules.audit import service as audit
from app.modules.execution.models import Execution
from app.modules.model.models import ModelCredential, ModelDeployment, ModelProvider, ModelRoute
from app.modules.model.schemas import (
    DeploymentIn,
    DeploymentOut,
    DeploymentUpdate,
    ProviderIn,
    ProviderOut,
    ProviderUpdate,
    RouteIn,
    RouteOut,
    RouteUpdate,
)
from app.modules.permission.context import AccessContext


@dataclass
class ResolvedModel:
    """运行时需要的模型信息。api_key 是明文，只在 Worker 内存里存在。"""

    deployment_id: uuid.UUID
    model_name: str
    provider_type: str
    base_url: str
    api_key: str | None

    def __repr__(self) -> str:  # 防止被打进日志
        return f"ResolvedModel({self.provider_type}/{self.model_name})"


async def _get(db: AsyncSession, cls: type, id_: uuid.UUID, label: str) -> Any:
    obj = await db.get(cls, id_)
    if not obj:
        raise NotFound(f"{label}不存在")
    return obj


def _apply(obj: Any, changes: dict[str, Any], ctx: AccessContext) -> None:
    for k, v in changes.items():
        if v is not None:
            setattr(obj, k, v)
    obj.updated_by = ctx.user_id


# ---- 供应商与凭证 ----


async def _provider_out(db: AsyncSession, rows: list[ModelProvider]) -> list[ProviderOut]:
    masks = dict(
        (
            await db.execute(
                select(ModelCredential.provider_id, ModelCredential.masked).where(
                    ModelCredential.provider_id.in_([r.id for r in rows])
                )
            )
        ).all()
    )
    return [
        ProviderOut.model_validate(r).model_copy(
            update={"has_credential": r.id in masks, "api_key_masked": masks.get(r.id)}
        )
        for r in rows
    ]


async def _save_credential(db: AsyncSession, ctx: AccessContext, provider_id: uuid.UUID, key: str) -> None:
    cred = await db.scalar(select(ModelCredential).where(ModelCredential.provider_id == provider_id))
    if cred is None:
        cred = ModelCredential(provider_id=provider_id, created_by=ctx.user_id)
        db.add(cred)
    cred.ciphertext, cred.masked, cred.updated_by = get_cipher().encrypt(key), mask_secret(key), ctx.user_id


async def list_providers(db: AsyncSession, page: int, size: int, keyword: str):
    stmt = select(ModelProvider).order_by(ModelProvider.created_at.desc())
    if keyword:
        stmt = stmt.where(ModelProvider.name.ilike(like(keyword)))
    rows, total = await paginate(db, stmt, page, size)
    return await _provider_out(db, rows), total


async def create_provider(db: AsyncSession, ctx: AccessContext, data: ProviderIn) -> ProviderOut:
    if await db.scalar(select(ModelProvider.id).where(ModelProvider.name == data.name)):
        raise Conflict("供应商名称已存在")
    p = ModelProvider(
        name=data.name,
        provider_type=data.provider_type,
        base_url=check_model_url(data.base_url),
        created_by=ctx.user_id,
    )
    db.add(p)
    await db.flush()
    if data.api_key:
        await _save_credential(db, ctx, p.id, data.api_key)
    audit.record(db, ctx, "model_provider.create", "model_provider", p.id, base_url=p.base_url)
    await db.commit()
    return (await _provider_out(db, [p]))[0]


async def update_provider(
    db: AsyncSession, ctx: AccessContext, provider_id: uuid.UUID, data: ProviderUpdate
) -> ProviderOut:
    p = await _get(db, ModelProvider, provider_id, "供应商")
    changes = data.model_dump(exclude_unset=True, exclude={"api_key"})
    if changes.get("base_url"):
        changes["base_url"] = check_model_url(changes["base_url"])
        # 换地址必须重新填密钥，防止有人改地址把已存的密钥骗走
        if changes["base_url"] != p.base_url and not data.api_key:
            raise BadRequest("修改接口地址时必须重新填写 API Key")
    _apply(p, changes, ctx)
    if data.api_key:
        await _save_credential(db, ctx, p.id, data.api_key)
    audit.record(db, ctx, "model_provider.update", "model_provider", p.id, fields=sorted(data.model_fields_set))
    await db.commit()
    return (await _provider_out(db, [p]))[0]


async def delete_provider(db: AsyncSession, ctx: AccessContext, provider_id: uuid.UUID) -> None:
    p = await _get(db, ModelProvider, provider_id, "供应商")
    if await db.scalar(select(ModelDeployment.id).where(ModelDeployment.provider_id == provider_id).limit(1)):
        raise Conflict("请先删除这个供应商下的模型")
    await db.delete(p)
    audit.record(db, ctx, "model_provider.delete", "model_provider", provider_id, name=p.name)
    await db.commit()


# ---- 模型部署 ----


async def _deployment_out(db: AsyncSession, rows: list[ModelDeployment]) -> list[DeploymentOut]:
    ids = {r.provider_id for r in rows}
    providers = {p.id: p for p in await db.scalars(select(ModelProvider).where(ModelProvider.id.in_(ids)))}
    return [
        DeploymentOut.model_validate(r).model_copy(
            update={
                "provider_name": providers[r.provider_id].name,
                "provider_type": providers[r.provider_id].provider_type,
            }
        )
        for r in rows
    ]


async def list_deployments(db: AsyncSession, page: int, size: int, keyword: str, status: str):
    stmt = select(ModelDeployment).order_by(ModelDeployment.created_at.desc())
    if keyword:
        stmt = stmt.where(ModelDeployment.name.ilike(like(keyword)) | ModelDeployment.model_name.ilike(like(keyword)))
    if status:
        stmt = stmt.where(ModelDeployment.status == status)
    rows, total = await paginate(db, stmt, page, size)
    return await _deployment_out(db, rows), total


async def create_deployment(db: AsyncSession, ctx: AccessContext, data: DeploymentIn) -> DeploymentOut:
    await _get(db, ModelProvider, data.provider_id, "供应商")
    d = ModelDeployment(**data.model_dump(), created_by=ctx.user_id)
    db.add(d)
    await db.flush()
    audit.record(db, ctx, "model.create", "model_deployment", d.id, model=d.model_name)
    await db.commit()
    return (await _deployment_out(db, [d]))[0]


async def update_deployment(
    db: AsyncSession, ctx: AccessContext, deployment_id: uuid.UUID, data: DeploymentUpdate
) -> DeploymentOut:
    d = await _get(db, ModelDeployment, deployment_id, "模型")
    _apply(d, data.model_dump(exclude_unset=True), ctx)
    audit.record(db, ctx, "model.update", "model_deployment", d.id, fields=sorted(data.model_fields_set))
    await db.commit()
    return (await _deployment_out(db, [d]))[0]


async def delete_deployment(db: AsyncSession, ctx: AccessContext, deployment_id: uuid.UUID) -> None:
    d = await _get(db, ModelDeployment, deployment_id, "模型")
    if await db.scalar(select(ModelRoute.id).where(ModelRoute.deployment_id == deployment_id).limit(1)):
        raise Conflict("有路由在使用这个模型")
    if await db.scalar(select(Execution.id).where(Execution.model_id == deployment_id).limit(1)):
        raise Conflict("这个模型有执行记录，只能停用")
    await db.delete(d)
    audit.record(db, ctx, "model.delete", "model_deployment", deployment_id, model=d.model_name)
    await db.commit()


async def _resolve(db: AsyncSession, d: ModelDeployment) -> ResolvedModel:
    p = await _get(db, ModelProvider, d.provider_id, "供应商")
    cred = await db.scalar(select(ModelCredential).where(ModelCredential.provider_id == p.id))
    return ResolvedModel(
        d.id,
        d.model_name,
        p.provider_type,
        check_model_url(p.base_url),  # 调用前再查一次白名单
        get_cipher().decrypt(cred.ciphertext) if cred else None,
    )


async def test_deployment(db: AsyncSession, ctx: AccessContext, deployment_id: uuid.UUID):
    d = await _get(db, ModelDeployment, deployment_id, "模型")
    m = await _resolve(db, d)
    result = await connectivity.test_connection(m.provider_type, m.base_url, m.api_key, m.model_name)
    d.last_test_at, d.last_test_ok, d.last_test_message = datetime.now(UTC), result.ok, result.message
    audit.record(db, ctx, "model.test", "model_deployment", d.id, outcome="success" if result.ok else "failure")
    await db.commit()
    return result


# ---- 路由 ----


async def _route_out(db: AsyncSession, rows: list[ModelRoute]) -> list[RouteOut]:
    stmt = (
        select(ModelDeployment.id, ModelDeployment.name, ModelProvider.provider_type)
        .join(ModelProvider, ModelProvider.id == ModelDeployment.provider_id)
        .where(ModelDeployment.id.in_([r.deployment_id for r in rows]))
    )
    info = {i: (n, t) for i, n, t in await db.execute(stmt)}
    return [
        RouteOut.model_validate(r).model_copy(
            update={"deployment_name": info[r.deployment_id][0], "provider_type": info[r.deployment_id][1]}
        )
        for r in rows
    ]


async def list_routes(db: AsyncSession, *, only_enabled: bool = False) -> list[RouteOut]:
    stmt = select(ModelRoute).order_by(ModelRoute.is_default.desc(), ModelRoute.name)
    if only_enabled:
        stmt = stmt.where(ModelRoute.status == "enabled")
    return await _route_out(db, list(await db.scalars(stmt)))


async def _clear_default(db: AsyncSession) -> None:
    await db.execute(update(ModelRoute).where(ModelRoute.is_default).values(is_default=False))


async def create_route(db: AsyncSession, ctx: AccessContext, data: RouteIn) -> RouteOut:
    await _get(db, ModelDeployment, data.deployment_id, "模型")
    if data.is_default:
        await _clear_default(db)
    r = ModelRoute(**data.model_dump(), created_by=ctx.user_id)
    db.add(r)
    await db.flush()
    audit.record(db, ctx, "model_route.create", "model_route", r.id, code=r.code)
    await db.commit()
    return (await _route_out(db, [r]))[0]


async def update_route(db: AsyncSession, ctx: AccessContext, route_id: uuid.UUID, data: RouteUpdate) -> RouteOut:
    r = await _get(db, ModelRoute, route_id, "路由")
    if data.deployment_id:
        await _get(db, ModelDeployment, data.deployment_id, "模型")
    if data.is_default:
        await _clear_default(db)
        await db.refresh(r)
    _apply(r, data.model_dump(exclude_unset=True), ctx)
    audit.record(db, ctx, "model_route.update", "model_route", r.id, fields=sorted(data.model_fields_set))
    await db.commit()
    return (await _route_out(db, [r]))[0]


async def delete_route(db: AsyncSession, ctx: AccessContext, route_id: uuid.UUID) -> None:
    r = await _get(db, ModelRoute, route_id, "路由")
    used = await db.scalar(
        select(func.count()).select_from(AgentModelBinding).where(AgentModelBinding.model_route_id == route_id)
    ) or await db.scalar(select(func.count()).select_from(AgentVersion).where(AgentVersion.model_route_id == route_id))
    if used:
        raise Conflict("有 Agent 在使用这条路由，只能停用")
    await db.delete(r)
    audit.record(db, ctx, "model_route.delete", "model_route", route_id, code=r.code)
    await db.commit()


async def resolve_route(db: AsyncSession, route_id: uuid.UUID) -> ModelDeployment:
    """路由 → 可用的模型部署。任何一层停用都不能运行。"""
    r = await _get(db, ModelRoute, route_id, "模型路由")
    d = await _get(db, ModelDeployment, r.deployment_id, "模型")
    p = await _get(db, ModelProvider, d.provider_id, "供应商")
    if any(x.status != "enabled" for x in (r, d, p)):
        raise BadRequest("Agent 绑定的模型已停用", code="MODEL_DISABLED")
    return d


async def provider_type_of(db: AsyncSession, route_id: uuid.UUID) -> str:
    r = await _get(db, ModelRoute, route_id, "模型路由")
    d = await _get(db, ModelDeployment, r.deployment_id, "模型")
    return (await _get(db, ModelProvider, d.provider_id, "供应商")).provider_type


async def resolve_for_runtime(db: AsyncSession, deployment_id: uuid.UUID) -> ResolvedModel:
    d = await _get(db, ModelDeployment, deployment_id, "模型")
    p = await _get(db, ModelProvider, d.provider_id, "供应商")
    if d.status != "enabled" or p.status != "enabled":
        raise BadRequest("模型已停用", code="MODEL_DISABLED")
    return await _resolve(db, d)
