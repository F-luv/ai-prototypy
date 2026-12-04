import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters import connectivity
from app.adapters.model_errors import SAFE_TEXTS, TEXTS
from app.core.config import get_settings
from app.core.crypto import get_cipher, mask_secret
from app.core.egress import check_model_url
from app.core.errors import BadRequest, Conflict, NotFound, TooManyRequests
from app.db.query import like, paginate
from app.db.redis import get_redis
from app.modules.agent import public as agents
from app.modules.audit import service as audit
from app.modules.execution import public as executions
from app.modules.model.models import ModelCredential, ModelDeployment, ModelGrant, ModelProvider, ModelRoute
from app.modules.model.protocols import KEY_REQUIRED, check_params, pick_protocol, runtime_for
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
from app.modules.organization import public as organization
from app.modules.permission.context import AccessContext

# 同时最多做几个连通性测试
TEST_SLOTS = 4
_NULLABLE = {"max_output_tokens", "temperature", "timeout_seconds"}


@dataclass(frozen=True)
class ResolvedModel:
    """运行时需要的模型信息。api_key 是明文，只在 Worker 内存里存在。"""

    deployment_id: uuid.UUID
    model_name: str
    provider_type: str
    base_url: str
    api_key: str | None
    api_protocol: str
    timeout_seconds: int
    max_output_tokens: int | None = None
    temperature: float | None = None
    model_type: str = "chat"

    def __repr__(self) -> str:  # 防止被打进日志
        return f"ResolvedModel({self.provider_type}/{self.model_name})"


async def _get(db: AsyncSession, cls: type, id_: uuid.UUID, label: str) -> Any:
    obj = await db.get(cls, id_)
    if not obj:
        raise NotFound(f"{label}不存在")
    return obj


def _apply(obj: Any, changes: dict[str, Any], ctx: AccessContext) -> None:
    for k, v in changes.items():
        if v is not None or k in _NULLABLE:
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


async def _lock_provider(db: AsyncSession, provider_id: uuid.UUID) -> ModelProvider:
    """改地址和改密钥要排队，否则两个人同时改，新密钥可能配到别的地址上。"""
    p = await db.scalar(select(ModelProvider).where(ModelProvider.id == provider_id).with_for_update())
    if not p:
        raise NotFound("供应商不存在")
    return p


async def _credential(db: AsyncSession, provider_id: uuid.UUID) -> ModelCredential | None:
    return await db.scalar(select(ModelCredential).where(ModelCredential.provider_id == provider_id))


async def _set_credential(db: AsyncSession, ctx: AccessContext, provider_id: uuid.UUID, key: str) -> None:
    cred = await _credential(db, provider_id)
    audit.record(db, ctx, "model_credential.set", "model_provider", provider_id, change="replace" if cred else "create")
    if cred is None:
        cred = ModelCredential(provider_id=provider_id, created_by=ctx.user_id)
        db.add(cred)
    cred.ciphertext, cred.masked, cred.updated_by = get_cipher().encrypt(key), mask_secret(key), ctx.user_id


async def list_providers(db: AsyncSession, page: int, size: int, keyword: str, status: str, provider_type: str):
    stmt = select(ModelProvider).order_by(ModelProvider.created_at.desc())
    if keyword:
        stmt = stmt.where(ModelProvider.name.ilike(like(keyword)))
    if status:
        stmt = stmt.where(ModelProvider.status == status)
    if provider_type:
        stmt = stmt.where(ModelProvider.provider_type == provider_type)
    rows, total = await paginate(db, stmt, page, size)
    return await _provider_out(db, rows), total


async def create_provider(db: AsyncSession, ctx: AccessContext, data: ProviderIn) -> ProviderOut:
    if await db.scalar(select(ModelProvider.id).where(ModelProvider.name == data.name)):
        raise Conflict("供应商名称已存在")
    p = ModelProvider(
        name=data.name,
        provider_type=data.provider_type,
        api_protocol=pick_protocol(data.provider_type, data.api_protocol),
        base_url=check_model_url(data.base_url),
        created_by=ctx.user_id,
    )
    db.add(p)
    await db.flush()
    if data.api_key:
        await _set_credential(db, ctx, p.id, data.api_key)
    audit.record(db, ctx, "model_provider.create", "model_provider", p.id, base_url=p.base_url)
    await db.commit()
    return (await _provider_out(db, [p]))[0]


async def update_provider(
    db: AsyncSession, ctx: AccessContext, provider_id: uuid.UUID, data: ProviderUpdate
) -> ProviderOut:
    p = await _lock_provider(db, provider_id)
    changes = data.model_dump(exclude_unset=True, exclude={"api_key"})
    moved = {}
    if changes.get("base_url"):
        changes["base_url"] = check_model_url(changes["base_url"])
        if changes["base_url"] != p.base_url:
            # 换地址必须重新填密钥，防止有人改地址把已存的密钥骗走
            if not data.api_key and await _credential(db, p.id):
                raise BadRequest("修改接口地址时必须重新填写 API Key")
            moved = {"old_url": p.base_url, "new_url": changes["base_url"]}
    _apply(p, changes, ctx)
    if data.api_key:
        await _set_credential(db, ctx, p.id, data.api_key)
    fields = sorted(data.model_fields_set - {"api_key"})
    audit.record(db, ctx, "model_provider.update", "model_provider", p.id, fields=fields, **moved)
    await db.commit()
    return (await _provider_out(db, [p]))[0]


async def clear_credential(db: AsyncSession, ctx: AccessContext, provider_id: uuid.UUID) -> ProviderOut:
    p = await _lock_provider(db, provider_id)
    cred = await _credential(db, p.id)
    if not cred:
        raise NotFound("还没有配置 API Key")
    await db.delete(cred)
    audit.record(db, ctx, "model_credential.clear", "model_provider", p.id)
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


def _fingerprint(p: ModelProvider, d: ModelDeployment, ciphertext: str | None) -> str:
    """只用来判断配置有没有变过，从它推不出密钥。"""
    cred = hashlib.sha256(ciphertext.encode()).hexdigest() if ciphertext else ""
    parts = [p.api_protocol, p.base_url, cred, d.model_name, d.model_type, d.max_output_tokens, d.temperature]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _test_state(d: ModelDeployment, fingerprint: str) -> str:
    if d.last_test_ok is None:
        return "untested"
    if d.last_test_fingerprint != fingerprint:
        return "stale"
    return "passed" if d.last_test_ok else "failed"


def _test_message(d: ModelDeployment) -> str | None:
    """只给出平台写死的文字。升级前的结果里可能有供应商原文，不显示。"""
    if d.last_test_ok is None:
        return None
    if d.last_test_ok:
        return "连接成功"
    if d.last_test_message in SAFE_TEXTS:
        return d.last_test_message
    return TEXTS.get(d.last_test_code or "", "连接失败")


async def _deployment_out(db: AsyncSession, rows: list[ModelDeployment]) -> list[DeploymentOut]:
    ids = {r.provider_id for r in rows}
    stmt = (
        select(ModelProvider, ModelCredential.ciphertext)
        .outerjoin(ModelCredential, ModelCredential.provider_id == ModelProvider.id)
        .where(ModelProvider.id.in_(ids))
    )
    providers = {p.id: (p, c) for p, c in await db.execute(stmt)}
    teams: dict[uuid.UUID, list[uuid.UUID]] = {r.id: [] for r in rows}
    grants = select(ModelGrant.deployment_id, ModelGrant.team_id).where(ModelGrant.deployment_id.in_(teams))
    for did, tid in await db.execute(grants):
        teams[did].append(tid)
    out = []
    for r in rows:
        p, ciphertext = providers[r.provider_id]
        state = _test_state(r, _fingerprint(p, r, ciphertext))
        out.append(
            DeploymentOut.model_validate(r).model_copy(
                update={
                    "provider_name": p.name,
                    "provider_type": p.provider_type,
                    "api_protocol": p.api_protocol,
                    "runtime_type": runtime_for(p.provider_type, p.api_protocol),
                    "team_ids": teams[r.id],
                    "test_state": state,
                    "last_test_message": _test_message(r),
                    "verified_capabilities": {} if state == "stale" else r.verified_capabilities,
                }
            )
        )
    return out


async def list_deployments(
    db: AsyncSession, page: int, size: int, keyword: str, status: str, provider_id: uuid.UUID | None
):
    stmt = select(ModelDeployment).order_by(ModelDeployment.created_at.desc())
    if keyword:
        stmt = stmt.where(ModelDeployment.name.ilike(like(keyword)) | ModelDeployment.model_name.ilike(like(keyword)))
    if status:
        stmt = stmt.where(ModelDeployment.status == status)
    if provider_id:
        stmt = stmt.where(ModelDeployment.provider_id == provider_id)
    rows, total = await paginate(db, stmt, page, size)
    return await _deployment_out(db, rows), total


async def _save_grants(db: AsyncSession, ctx: AccessContext, d: ModelDeployment, team_ids: list[uuid.UUID]) -> None:
    wanted = set(team_ids)
    await organization.require_teams_exist(db, wanted)
    await db.execute(delete(ModelGrant).where(ModelGrant.deployment_id == d.id))
    db.add_all([ModelGrant(deployment_id=d.id, team_id=i, created_by=ctx.user_id) for i in wanted])


async def create_deployment(db: AsyncSession, ctx: AccessContext, data: DeploymentIn) -> DeploymentOut:
    p = await _get(db, ModelProvider, data.provider_id, "供应商")
    check_params(p.api_protocol, data.model_type, data.temperature)
    d = ModelDeployment(**data.model_dump(exclude={"team_ids"}), created_by=ctx.user_id)
    db.add(d)
    await db.flush()
    await _save_grants(db, ctx, d, data.team_ids)
    audit.record(
        db, ctx, "model.create", "model_deployment", d.id,
        model=d.model_name, scope=d.scope, teams=[str(i) for i in data.team_ids],
    )  # fmt: skip
    await db.commit()
    return (await _deployment_out(db, [d]))[0]


async def update_deployment(
    db: AsyncSession, ctx: AccessContext, deployment_id: uuid.UUID, data: DeploymentUpdate
) -> DeploymentOut:
    # 锁住模型：改授权和“换路由、保存 Agent 时查授权”要排队，不能交错
    d = await db.scalar(select(ModelDeployment).where(ModelDeployment.id == deployment_id).with_for_update())
    if not d:
        raise NotFound("模型不存在")
    p = await _get(db, ModelProvider, d.provider_id, "供应商")
    changes = data.model_dump(exclude_unset=True, exclude={"team_ids"})
    if changes.get("model_name") not in (None, d.model_name) and await executions.uses_model(db, d.id):
        raise Conflict("这个模型已有执行记录，不能改模型名称。请新建模型，再让路由指向它")
    _apply(d, changes, ctx)
    check_params(p.api_protocol, d.model_type, d.temperature)
    granted: dict[str, Any] = {}
    if data.scope or data.team_ids is not None:
        granted["scope"] = d.scope
    if data.team_ids is not None:
        await _save_grants(db, ctx, d, data.team_ids)
        granted["teams"] = [str(i) for i in data.team_ids]
    fields = sorted(data.model_fields_set)
    audit.record(db, ctx, "model.update", "model_deployment", d.id, fields=fields, **granted)
    await db.commit()
    return (await _deployment_out(db, [d]))[0]


async def delete_deployment(db: AsyncSession, ctx: AccessContext, deployment_id: uuid.UUID) -> None:
    d = await _get(db, ModelDeployment, deployment_id, "模型")
    if await db.scalar(select(ModelRoute.id).where(ModelRoute.deployment_id == deployment_id).limit(1)):
        raise Conflict("有路由在使用这个模型")
    if await executions.uses_model(db, deployment_id):
        raise Conflict("这个模型有执行记录，只能停用")
    await db.delete(d)
    audit.record(db, ctx, "model.delete", "model_deployment", deployment_id, model=d.model_name)
    await db.commit()


async def _load(db: AsyncSession, deployment_id: uuid.UUID) -> tuple[ModelDeployment, ModelProvider, str | None]:
    """一条语句读出地址和密钥，保证两者是同一时刻的，不会把新密钥发给旧地址。"""
    stmt = (
        select(ModelDeployment, ModelProvider, ModelCredential.ciphertext)
        .join(ModelProvider, ModelProvider.id == ModelDeployment.provider_id)
        .outerjoin(ModelCredential, ModelCredential.provider_id == ModelProvider.id)
        .where(ModelDeployment.id == deployment_id)
        .execution_options(populate_existing=True)
    )
    row = (await db.execute(stmt)).first()
    if not row:
        raise NotFound("模型不存在")
    return row[0], row[1], row[2]


def _resolve(d: ModelDeployment, p: ModelProvider, ciphertext: str | None) -> ResolvedModel:
    if not ciphertext and p.provider_type in KEY_REQUIRED:
        raise BadRequest("还没有配置 API Key", code="MODEL_NO_CREDENTIAL")
    return ResolvedModel(
        d.id,
        d.model_name,
        p.provider_type,
        check_model_url(p.base_url),  # 调用前再查一次白名单
        get_cipher().decrypt(ciphertext) if ciphertext else None,
        p.api_protocol,
        d.timeout_seconds or get_settings().model_timeout_seconds,
        d.max_output_tokens,
        d.temperature,
        d.model_type,
    )


@asynccontextmanager
async def _test_slot(deployment_id: uuid.UUID, limit: int) -> AsyncIterator[None]:
    """同一个模型同时只能测一次，全平台最多同时测 TEST_SLOTS 个。多个后端进程共用。"""
    r, token, ttl = get_redis(), uuid.uuid4().hex, limit + 15
    held: list[str] = []
    try:
        one = f"model-test:{deployment_id}"
        if not await r.set(one, token, ex=ttl, nx=True):
            raise TooManyRequests("这个模型正在测试")
        held.append(one)
        for i in range(TEST_SLOTS):
            if await r.set(f"model-test-slot:{i}", token, ex=ttl, nx=True):
                held.append(f"model-test-slot:{i}")
                break
        else:
            raise TooManyRequests("正在测试的模型太多，请稍后再试")
        yield
    finally:
        for k in held:
            await r.delete(k)


async def test_deployment(db: AsyncSession, ctx: AccessContext, deployment_id: uuid.UUID):
    d, p, ciphertext = await _load(db, deployment_id)
    m, fingerprint, try_tools = _resolve(d, p, ciphertext), _fingerprint(p, d, ciphertext), "tools" in d.capabilities
    await db.commit()  # 测试要等外部服务，不占着数据库事务
    limit = get_settings().model_test_timeout_seconds
    async with _test_slot(deployment_id, limit):
        result = await connectivity.test_connection(m, limit, try_tools=try_tools)
    d, _, _ = await _load(db, deployment_id)
    d.last_test_at, d.last_test_ok, d.last_test_message = datetime.now(UTC), result.ok, result.message
    d.last_test_code, d.last_test_latency_ms = result.code, result.latency_ms
    d.last_test_fingerprint, d.verified_capabilities = fingerprint, result.verified
    audit.record(
        db, ctx, "model.test", "model_deployment", d.id,
        outcome="success" if result.ok else "failure", code=result.code,
    )  # fmt: skip
    await db.commit()
    return result


# ---- 路由 ----


async def _route_out(db: AsyncSession, rows: list[ModelRoute]) -> list[RouteOut]:
    stmt = (
        select(ModelDeployment.id, ModelDeployment.name, ModelProvider.provider_type, ModelProvider.api_protocol)
        .join(ModelProvider, ModelProvider.id == ModelDeployment.provider_id)
        .where(ModelDeployment.id.in_([r.deployment_id for r in rows]))
    )
    info = {i: (n, t, runtime_for(t, proto)) for i, n, t, proto in await db.execute(stmt)}
    return [
        RouteOut.model_validate(r).model_copy(
            update=dict(zip(("deployment_name", "provider_type", "runtime_type"), info[r.deployment_id], strict=True))
        )
        for r in rows
    ]


async def list_routes(db: AsyncSession, teams: set[uuid.UUID] | None) -> list[RouteOut]:
    """teams 为空表示看全部；否则只列启用的、这些团队能用的。"""
    stmt = select(ModelRoute).order_by(ModelRoute.is_default.desc(), ModelRoute.name)
    if teams is not None:
        granted = select(ModelGrant.deployment_id).where(ModelGrant.team_id.in_(teams))
        stmt = stmt.join(ModelDeployment, ModelDeployment.id == ModelRoute.deployment_id).where(
            ModelRoute.status == "enabled",
            or_(ModelDeployment.scope == "global", ModelDeployment.id.in_(granted)),
        )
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
    # 锁住路由：正在保存或发布用这条路由的 Agent 时，要等它们做完；之后它们也要等这里做完
    r = await db.scalar(select(ModelRoute).where(ModelRoute.id == route_id).with_for_update())
    if not r:
        raise NotFound("路由不存在")
    if data.deployment_id and data.deployment_id != r.deployment_id:
        new = await db.scalar(
            select(ModelDeployment).where(ModelDeployment.id == data.deployment_id).with_for_update(read=True)
        )
        if not new:
            raise NotFound("模型不存在")
        # 换成另一种 Runtime 的模型，会让已经绑定的 Agent 全部跑不起来
        if await agents.uses_route(db, route_id) and (
            await _runtime_of(db, data.deployment_id) != await _runtime_of(db, r.deployment_id)
        ):
            raise Conflict("有 Agent 在使用这条路由，只能换成同一种 Runtime 的模型")
        await _require_route_teams(db, ctx, route_id, new.id)
    if data.is_default:
        await _clear_default(db)
        await db.refresh(r)
    _apply(r, data.model_dump(exclude_unset=True), ctx)
    audit.record(db, ctx, "model_route.update", "model_route", r.id, fields=sorted(data.model_fields_set))
    await db.commit()
    return (await _route_out(db, [r]))[0]


async def delete_route(db: AsyncSession, ctx: AccessContext, route_id: uuid.UUID) -> None:
    r = await _get(db, ModelRoute, route_id, "路由")
    if await agents.uses_route(db, route_id):
        raise Conflict("有 Agent 在使用这条路由，只能停用")
    await db.delete(r)
    audit.record(db, ctx, "model_route.delete", "model_route", route_id, code=r.code)
    await db.commit()


async def _runtime_of(db: AsyncSession, deployment_id: uuid.UUID) -> str:
    _, p, _ = await _load(db, deployment_id)
    return runtime_for(p.provider_type, p.api_protocol)


async def load_route(db: AsyncSession, route_id: uuid.UUID) -> tuple[ModelRoute, ModelDeployment, ModelProvider]:
    r = await _get(db, ModelRoute, route_id, "模型路由")
    d, p, _ = await _load(db, r.deployment_id)
    return r, d, p


async def missing_grants(db: AsyncSession, deployment_id: uuid.UUID, team_ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """这些团队里，哪些没有这个模型的授权。全局模型谁都有。"""
    scope = await db.scalar(select(ModelDeployment.scope).where(ModelDeployment.id == deployment_id))
    if scope == "global" or not team_ids:
        return set()
    stmt = select(ModelGrant.team_id).where(ModelGrant.deployment_id == deployment_id, ModelGrant.team_id.in_(team_ids))
    return team_ids - set(await db.scalars(stmt))


async def _require_route_teams(
    db: AsyncSession, ctx: AccessContext, route_id: uuid.UUID, deployment_id: uuid.UUID
) -> None:
    """换路由前：草稿绑着它、或线上版本还跟着它的 Agent，归属团队和共享团队都要有新模型的授权。
    不会自动补授权。管理员也一样，因为真正用模型的是这些团队。"""
    missing = await missing_grants(db, deployment_id, await agents.teams_using_route(db, route_id))
    if not missing:
        return
    # 哪些团队在用这条路由，属于各团队的 Agent 信息：管理员看得到名字和数量，其他人只知道“有团队不行”
    if ctx.is_admin:
        who = "、".join(sorted((await organization.team_names(db, missing)).values()))
        message = f"有 {len(missing)} 个团队在用这条路由，但没有新模型的授权：{who}。请先给它们授权，或者换一个模型"
    else:
        message = "有团队在用这条路由，但没有新模型的授权。请联系平台管理员处理，或者换一个模型"
    raise Conflict(message, code="ROUTE_TEAMS_NOT_GRANTED")


async def lock_route(db: AsyncSession, route_id: uuid.UUID) -> None:
    """保存、发布 Agent 前锁住路由和它指向的模型（共享锁）。换路由、改授权要等这里做完，反过来也一样。"""
    deployment_id = await db.scalar(
        select(ModelRoute.deployment_id).where(ModelRoute.id == route_id).with_for_update(read=True)
    )
    if deployment_id:
        await db.execute(
            select(ModelDeployment.id).where(ModelDeployment.id == deployment_id).with_for_update(read=True)
        )


@dataclass(frozen=True)
class RouteHealth:
    """检查 Agent 用的。不含地址和密钥。"""

    deployment_id: uuid.UUID
    enabled: bool  # 路由、模型、供应商都启用
    runtime_type: str
    declared: frozenset[str]  # 管理员声明的能力
    verified: dict[str, bool]  # 最近一次测试的结果；配置改过就当没测过
    test_state: str  # untested / stale / passed / failed
    key: str  # not_needed / missing / ok / broken


async def route_health(db: AsyncSession, route_id: uuid.UUID) -> RouteHealth:
    r = await _get(db, ModelRoute, route_id, "模型路由")
    d, p, ciphertext = await _load(db, r.deployment_id)
    state = _test_state(d, _fingerprint(p, d, ciphertext))
    if ciphertext:
        key = "ok" if get_cipher().verifies(ciphertext) else "broken"
    else:
        key = "missing" if p.provider_type in KEY_REQUIRED else "not_needed"
    return RouteHealth(
        d.id,
        all(x.status == "enabled" for x in (r, d, p)),
        runtime_for(p.provider_type, p.api_protocol),
        frozenset(d.capabilities),
        {} if state == "stale" else dict(d.verified_capabilities),
        state,
        key,
    )


async def route_enabled(db: AsyncSession, route_id: uuid.UUID) -> bool:
    return await db.scalar(select(ModelRoute.status).where(ModelRoute.id == route_id)) == "enabled"


async def require_granted(db: AsyncSession, deployment_id: uuid.UUID, team_id: uuid.UUID) -> None:
    """模型对某个团队能不能用的唯一判断：绑定、发布、发消息、真正运行时都用它。"""
    granted = select(ModelGrant.deployment_id).where(ModelGrant.team_id == team_id)
    stmt = select(ModelDeployment.id).where(
        ModelDeployment.id == deployment_id,
        or_(ModelDeployment.scope == "global", ModelDeployment.id.in_(granted)),
    )
    if not await db.scalar(stmt):
        raise BadRequest("团队没有使用这个模型的授权", code="MODEL_NOT_GRANTED")


async def resolve_for_runtime(db: AsyncSession, deployment_id: uuid.UUID, team_id: uuid.UUID) -> ResolvedModel:
    d, p, ciphertext = await _load(db, deployment_id)
    if d.status != "enabled" or p.status != "enabled":
        raise BadRequest("模型已停用", code="MODEL_DISABLED")
    await require_granted(db, deployment_id, team_id)
    return _resolve(d, p, ciphertext)
