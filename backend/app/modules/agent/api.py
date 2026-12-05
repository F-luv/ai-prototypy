import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import Ctx, Db, PageNo, PageSize, require
from app.core.response import ApiResponse, Page, ok
from app.modules.agent import access, resources, service
from app.modules.agent.schemas import (
    AgentConfig,
    AgentIn,
    AgentOut,
    AgentUpdate,
    CopyIn,
    PublishIn,
    RestoreIn,
    UsableAgent,
    VersionOut,
)

router = APIRouter(prefix="/agents", tags=["Agent"])
Manage = require("agent:manage")


@router.get("/usable", response_model=ApiResponse[list[UsableAgent]])
async def usable(ctx: Ctx, db: Db):
    return ok(await access.list_usable(db, ctx))


@router.get("/resource-options", response_model=ApiResponse[dict], dependencies=[Manage])
async def resource_options(
    ctx: Ctx,
    db: Db,
    agent_id: uuid.UUID | None = None,
    team_id: uuid.UUID | None = None,
    runtime_type: str | None = None,
    share_team_ids: Annotated[list[uuid.UUID] | None, Query()] = None,
):
    """工作台的资源选择器：模型、工具、Skill 现在能不能给这个 Agent 用，为什么。已有 Agent 用服务端记录的归属团队。"""
    return ok(await resources.options(db, ctx, agent_id=agent_id, team_id=team_id, runtime_type=runtime_type,
                                      share_team_ids=share_team_ids))  # fmt: skip


@router.get("", response_model=ApiResponse[Page[AgentOut]], dependencies=[Manage])
async def list_agents(ctx: Ctx, db: Db, page: PageNo = 1, size: PageSize = 20, keyword: str = "", status: str = ""):
    items, total = await service.list_managed(db, ctx, page, size, keyword, status)
    return ok(Page(items=items, total=total, page=page, size=size))


@router.post("", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def create(data: AgentIn, ctx: Ctx, db: Db):
    return ok(await service.create(db, ctx, data))


@router.get("/{agent_id}", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def detail(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.to_out(db, await service.get_managed(db, ctx, agent_id)))


@router.put("/{agent_id}", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def update(agent_id: uuid.UUID, data: AgentUpdate, ctx: Ctx, db: Db):
    config = AgentConfig.model_validate(data.model_dump(exclude={"expected_revision"}))
    return ok(await service.update(db, ctx, agent_id, config, data.expected_revision))


@router.delete("/{agent_id}", response_model=ApiResponse[None], dependencies=[Manage])
async def delete(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    await service.delete_agent(db, ctx, agent_id)
    return ok()


@router.post("/{agent_id}/publish", response_model=ApiResponse[VersionOut], dependencies=[Manage])
async def publish(agent_id: uuid.UUID, data: PublishIn, ctx: Ctx, db: Db):
    v = await service.publish(db, ctx, agent_id, data.release_note, data.expected_revision)
    return ok(await service.version_out(db, ctx, v))


@router.post("/{agent_id}/copy", response_model=ApiResponse[dict], dependencies=[Manage])
async def copy(agent_id: uuid.UUID, data: CopyIn, ctx: Ctx, db: Db):
    """复制成新草稿。dry_run 只预览：模型能不能用、哪些工具和 Skill 目标团队不能用、和原版本不一样的地方。"""
    return ok(await service.copy(db, ctx, agent_id, data))


@router.post("/{agent_id}/disable", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def disable(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.set_enabled(db, ctx, agent_id, False))


@router.post("/{agent_id}/enable", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def enable(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.set_enabled(db, ctx, agent_id, True))


@router.get("/{agent_id}/check", response_model=ApiResponse[dict], dependencies=[Manage])
async def check(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    """发布前检查：草稿能不能发布，线上版本能不能启用。只读。"""
    return ok(await service.check(db, ctx, agent_id))


@router.post("/{agent_id}/archive", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def archive(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.archive(db, ctx, agent_id))


@router.post("/{agent_id}/unarchive", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def unarchive(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.unarchive(db, ctx, agent_id))


@router.get("/{agent_id}/versions", response_model=ApiResponse[list[VersionOut]], dependencies=[Manage])
async def versions(agent_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.list_versions_out(db, ctx, agent_id))


@router.get("/{agent_id}/versions/{version_id}", response_model=ApiResponse[VersionOut], dependencies=[Manage])
async def version_detail(agent_id: uuid.UUID, version_id: uuid.UUID, ctx: Ctx, db: Db):
    return ok(await service.version_detail(db, ctx, agent_id, version_id))


@router.get("/{agent_id}/diff", response_model=ApiResponse[dict], dependencies=[Manage])
async def diff(agent_id: uuid.UUID, ctx: Ctx, db: Db, base: str = "current", target: str = "draft"):
    """比较两个版本，或者草稿和某个版本。base、target 取 draft、current 或版本编号。"""
    return ok(await service.diff(db, ctx, agent_id, base, target))


@router.post("/{agent_id}/versions/{version_id}/restore-preview", response_model=ApiResponse[dict],
             dependencies=[Manage])  # fmt: skip
async def restore_preview(agent_id: uuid.UUID, version_id: uuid.UUID, ctx: Ctx, db: Db):
    """恢复前先看：哪些能原样恢复，哪些已删除、失效或变了。"""
    return ok(await service.restore_preview(db, ctx, agent_id, version_id))


@router.post("/{agent_id}/versions/{version_id}/restore", response_model=ApiResponse[AgentOut], dependencies=[Manage])
async def restore(agent_id: uuid.UUID, version_id: uuid.UUID, data: RestoreIn, ctx: Ctx, db: Db):
    """把旧版本的内容恢复成新草稿。线上版本不变，恢复后要重新发布。"""
    return ok(await service.restore(db, ctx, agent_id, version_id, data.expected_revision, data.digest))
