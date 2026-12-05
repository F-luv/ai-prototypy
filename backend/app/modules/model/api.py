import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Ctx, Db, PageNo, PageSize, require
from app.core.errors import Forbidden
from app.core.response import ApiResponse, Page, ok
from app.modules.model import service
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
    TestResult,
)

router = APIRouter(prefix="/models", tags=["模型中心"])
Manage = require("model:manage")


@router.get("/providers", response_model=ApiResponse[Page[ProviderOut]], dependencies=[Manage])
async def list_providers(
    db: Db, page: PageNo = 1, size: PageSize = 20, keyword: str = "", status: str = "", provider_type: str = ""
):
    items, total = await service.list_providers(db, page, size, keyword, status, provider_type)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.post("/providers", response_model=ApiResponse[ProviderOut], dependencies=[Manage])
async def create_provider(data: ProviderIn, ctx: Ctx, db: Db):
    return ok(await service.create_provider(db, ctx, data))


@router.patch("/providers/{provider_id}", response_model=ApiResponse[ProviderOut], dependencies=[Manage])
async def update_provider(provider_id: uuid.UUID, data: ProviderUpdate, ctx: Ctx, db: Db):
    """改接口地址会影响锁定了旧配置的 Agent 版本时，先返回 409 和影响清单、确认凭证，确认后带上凭证再提交。"""
    return ok(await service.update_provider(db, ctx, provider_id, data))


@router.get("/providers/{provider_id}/impact", response_model=ApiResponse[dict], dependencies=[Manage])
async def provider_impact(provider_id: uuid.UUID, ctx: Ctx, db: Db):
    """现在有哪些 Agent 版本锁定了这个供应商下模型的当前配置。只读。"""
    return ok(await service.provider_impact(db, ctx, provider_id))


@router.delete("/providers/{provider_id}", response_model=ApiResponse[None], dependencies=[Manage])
async def delete_provider(provider_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.delete_provider(db, ctx, provider_id)
    return ok()


@router.delete("/providers/{provider_id}/credential", response_model=ApiResponse[ProviderOut], dependencies=[Manage])
async def clear_credential(provider_id: uuid.UUID, ctx: Ctx, db: Db):
    """清除 API Key。保留原密钥请用 PATCH，且不传 api_key。"""
    return ok(await service.clear_credential(db, ctx, provider_id))


@router.get("/deployments", response_model=ApiResponse[Page[DeploymentOut]], dependencies=[Manage])
async def list_deployments(
    db: Db,
    page: PageNo = 1,
    size: PageSize = 20,
    keyword: str = "",
    status: str = "",
    provider_id: uuid.UUID | None = None,
):
    items, total = await service.list_deployments(db, page, size, keyword, status, provider_id)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.post("/deployments", response_model=ApiResponse[DeploymentOut], dependencies=[Manage])
async def create_deployment(data: DeploymentIn, ctx: Ctx, db: Db):
    return ok(await service.create_deployment(db, ctx, data))


@router.patch("/deployments/{deployment_id}", response_model=ApiResponse[DeploymentOut], dependencies=[Manage])
async def update_deployment(deployment_id: uuid.UUID, data: DeploymentUpdate, ctx: Ctx, db: Db):
    """改模型名、类型、温度、最大输出长度会影响锁定了旧配置的 Agent 版本时，先返回 409 要求确认。"""
    return ok(await service.update_deployment(db, ctx, deployment_id, data))


@router.get("/deployments/{deployment_id}/users", response_model=ApiResponse[dict], dependencies=[Manage])
async def deployment_users(
    deployment_id: uuid.UUID, ctx: Ctx, db: Db, keep_team_ids: Annotated[list[uuid.UUID] | None, Query()] = None
):
    """收回授权前的提示：只给 keep_team_ids 留授权后，哪些 Agent 会用不了这个模型。只读，不挡收回操作。"""
    return ok(await service.deployment_users(db, ctx, deployment_id, set(keep_team_ids or [])))


@router.get("/deployments/{deployment_id}/impact", response_model=ApiResponse[dict], dependencies=[Manage])
async def deployment_impact(deployment_id: uuid.UUID, ctx: Ctx, db: Db):
    """现在有哪些 Agent 版本锁定了这个模型的当前配置。只读。"""
    return ok(await service.deployment_impact(db, ctx, deployment_id))


@router.delete("/deployments/{deployment_id}", response_model=ApiResponse[None], dependencies=[Manage])
async def delete_deployment(deployment_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.delete_deployment(db, ctx, deployment_id)
    return ok()


@router.post("/deployments/{deployment_id}/test", response_model=ApiResponse[TestResult], dependencies=[Manage])
async def test_deployment(deployment_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(TestResult.model_validate(await service.test_deployment(db, ctx, deployment_id)))


@router.get("/routes", response_model=ApiResponse[list[RouteOut]])
async def list_routes(ctx: Ctx, db: Db):
    """模型管理员看全部；Agent 开发者只看启用的、自己团队能用的，用于绑定。"""
    if not (ctx.has("model:manage") or ctx.has("agent:manage")):
        raise Forbidden("没有权限执行此操作")
    return ok(await service.list_routes(db, None if ctx.has("model:manage") else ctx.team_ids))


@router.post("/routes", response_model=ApiResponse[RouteOut], dependencies=[Manage])
async def create_route(data: RouteIn, ctx: Ctx, db: Db):
    return ok(await service.create_route(db, ctx, data))


@router.patch("/routes/{route_id}", response_model=ApiResponse[RouteOut], dependencies=[Manage])
async def update_route(route_id: uuid.UUID, data: RouteUpdate, ctx: Ctx, db: Db):
    return ok(await service.update_route(db, ctx, route_id, data))


@router.delete("/routes/{route_id}", response_model=ApiResponse[None], dependencies=[Manage])
async def delete_route(route_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.delete_route(db, ctx, route_id)
    return ok()
