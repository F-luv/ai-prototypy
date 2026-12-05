"""在 Worker 里执行一个任务：准备 → 运行 → 收尾。"""

import asyncio
import contextlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_sessionmaker
from app.modules.agent import access, variables
from app.modules.agent.models import AgentDefinition, AgentVersion, AgentVersionModel
from app.modules.agent.versions import required_capabilities
from app.modules.capability.approval import UserApproval
from app.modules.capability.gateway import ToolGateway
from app.modules.conversation.models import Conversation, Message
from app.modules.execution import states, stream
from app.modules.execution.models import Execution
from app.modules.execution.recorder import Recorder
from app.modules.identity import public as identity
from app.modules.model import public as models
from app.modules.organization import public as organization
from app.modules.permission import public as permission
from app.modules.runtime.base import RuntimeFailure, RuntimeRequest, RuntimeResult, Turn
from app.modules.runtime.registry import get_runtime

log = logging.getLogger("app.executor")


@dataclass
class _Outcome:
    status: str
    text: str = ""
    error_code: str | None = None
    error_message: str | None = None
    session_id: str | None = None


def compose_prompt(version: AgentVersion, values: dict | None = None) -> str:
    """系统提示词：先按会话固定的值替换输入变量（一次性字面替换），再拼上 Skill。开场白不进模型。"""
    parts = [variables.render(version.system_prompt, list(version.variables or []), values or {})]
    parts += [f"# 技能：{s['name']}\n{s['instructions']}" for s in version.skills]
    return "\n\n".join(p for p in parts if p)


async def load_history(db, execution: Execution, pin: AgentVersionModel) -> tuple[list[Turn], str, str | None]:
    """返回（历史、本次输入、可恢复的 SDK 会话）。

    只有上一轮和这一轮是同一个会话、同一个用户，Agent 版本、模型、行为指纹都一样，才接着上一轮的 SDK 会话；
    同一个版本意味着 Agent 参数、变量定义也一样；变量值整个会话固定。
    否则返回空，Runtime 用平台保存的历史新开会话，用的是这一轮版本自己的提示词、工具和模型。
    上一轮没记指纹（升级前的执行）不算兼容。调试每次发送都是新版本，所以不会接着旧会话。"""
    msg = await db.get(Message, execution.user_message_id)
    rows = list(
        await db.scalars(
            select(Message)
            .where(
                Message.conversation_id == execution.conversation_id,
                Message.seq < msg.seq,
                ~Message.superseded,
            )
            .order_by(Message.seq)
        )
    )
    resume = None
    if rows and rows[-1].role == "assistant" and rows[-1].execution_id:
        prev = await db.get(Execution, rows[-1].execution_id)
        same = (
            prev is not None
            and prev.status == states.COMPLETED
            and prev.conversation_id == execution.conversation_id
            and prev.user_id == execution.user_id
            and execution.runtime_type == prev.runtime_type == "claude"
            and prev.agent_version_id == execution.agent_version_id
            and prev.model_id == execution.model_id == pin.deployment_id
            and prev.model_fingerprint is not None
            and prev.model_fingerprint == pin.fingerprint
            and prev.model_fp_version == pin.fp_version
        )
        if same:
            resume = prev.runtime_session_id
    return [Turn(r.role, r.content) for r in rows], msg.content, resume


class ExecutionRunner:
    def __init__(self, execution: Execution, worker_id: str):
        self.execution, self.worker_id = execution, worker_id
        self.recorder = Recorder(execution.id, execution.model_id)
        self._lost = False
        self._cancel_requested = False

    async def run(self) -> None:
        """不会抛出业务异常。返回时底层运行一定已经停止，除非明确记录为“未能确认停止”。"""
        await self.recorder.status(states.RUNNING)
        job = asyncio.create_task(self._execute())
        watcher = asyncio.create_task(self._watch(job))
        try:
            outcome = await self._await_job(job, watcher)
        except asyncio.CancelledError:
            # Worker 自己要退出
            job.cancel()
            await asyncio.wait([job], timeout=get_settings().cancel_grace_seconds)
            outcome = _Outcome(states.FAILED, error_code="WORKER_SHUTDOWN", error_message="服务重启，任务中断")
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
        if not self._lost:
            await self._finalize(outcome, job.done())

    async def _await_job(self, job: asyncio.Task[_Outcome], watcher: asyncio.Task[None]) -> _Outcome:
        s = get_settings()
        await asyncio.wait([job, watcher], timeout=s.execution_timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
        if self._lost:  # 任务已不归这个 Worker，结果作废
            await asyncio.wait([job], timeout=s.cancel_grace_seconds)
            return _Outcome(states.FAILED)
        if not job.done():
            job.cancel()
            await asyncio.wait([job], timeout=s.cancel_grace_seconds)
            return _Outcome(states.FAILED, error_code="TIMEOUT", error_message="执行超时")
        if job.cancelled():
            if self._cancel_requested:
                return _Outcome(states.CANCELLED)
            return _Outcome(states.FAILED, error_code="INTERNAL_ERROR", error_message="执行意外中断")
        return job.result()

    async def _watch(self, job: asyncio.Task[_Outcome]) -> None:
        """续租，并检查有没有取消请求。"""
        s = get_settings()
        grace = 0.0
        while True:
            await asyncio.sleep(0.5)
            try:
                async with get_sessionmaker()() as db:
                    row = (
                        await db.execute(
                            update(Execution)
                            .where(
                                Execution.id == self.execution.id,
                                Execution.worker_id == self.worker_id,
                                Execution.status.in_({states.RUNNING, states.WAITING_APPROVAL}),
                            )
                            .values(lease_expires_at=func.now() + timedelta(seconds=s.worker_lease_seconds))
                            .returning(Execution.cancel_requested_at)
                        )
                    ).first()
                    await db.commit()
            except Exception:
                log.exception("lease renewal failed")
                continue
            if row is None:
                # 任务已被判定失联，不再属于这个 Worker
                self._lost = True
                job.cancel()
                return
            if row[0] is not None:
                if grace == 0:
                    self._cancel_requested = True
                    job.cancel()
                grace += 0.5
                if grace > s.cancel_grace_seconds:
                    await self._finalize(
                        _Outcome(
                            states.FAILED,
                            error_code="CANCEL_UNCONFIRMED",
                            error_message="已请求取消，但没能确认底层任务停止",
                        ),
                        False,
                    )
                    self._lost = True
                    return

    async def _execute(self) -> _Outcome:
        gateway: ToolGateway | None = None
        try:
            req, gateway = await self._prepare()
            runtime = get_runtime(self.execution.runtime_type)
            result: RuntimeResult = await runtime.run(req, self.recorder, gateway)
            if not result.text.strip():
                raise RuntimeFailure("模型没有返回内容", code="EMPTY_RESULT")
            return _Outcome(states.COMPLETED, result.text, session_id=result.session_id)
        except AppError as e:
            return _Outcome(states.FAILED, error_code=e.code, error_message=e.message)
        except Exception as e:
            log.exception("execution crashed", extra={"fields": {"execution_id": str(self.execution.id)}})
            return _Outcome(states.FAILED, error_code="INTERNAL_ERROR", error_message=f"内部错误：{type(e).__name__}")
        finally:
            if gateway:
                await gateway.close()

    async def _prepare(self) -> tuple[RuntimeRequest, ToolGateway]:
        e = self.execution
        async with get_sessionmaker()() as db:
            # 排队期间权限可能变了，开跑前再确认一次
            agent = await db.get(AgentDefinition, e.agent_id)
            conv = await db.get(Conversation, e.conversation_id)
            account = await identity.get_account(db, e.user_id)
            perms = await permission.permissions_of(db, e.user_id)
            # 平台管理员可以测试别的团队的草稿，但团队必须没停用
            in_team = await organization.is_active_member(db, e.team_id, e.user_id) or (
                conv.is_test and permission.ADMIN in perms and await organization.is_active_team(db, e.team_id)
            )
            # 这些都在调用模型之前查完，任何一项不满足都不会发出模型请求
            if not account or not account.is_active or "agent:use" not in perms or not in_team:
                raise AppError("用户已没有权限", code="FORBIDDEN")
            if conv.is_test:
                # 调试：和接口用同一条规则，要能管理这个 Agent（归属团队成员加开发权限，或平台管理员）。
                # 被共享使用的团队不算。归档或删除后不能再调试
                if "agent:manage" not in perms:
                    raise AppError("已经没有调试这个 Agent 的权限", code="FORBIDDEN")
                if agent.status in ("archived", "deleted"):
                    raise AppError("Agent 已归档", code="AGENT_DISABLED")
            else:
                if agent.status != "enabled":
                    raise AppError("Agent 已停用", code="AGENT_DISABLED")
                if not await db.scalar(select(access.granted(agent.id, e.team_id))):
                    raise AppError("这个团队已经没有这个 Agent 的授权", code="AGENT_NOT_GRANTED")
            version = await db.get(AgentVersion, e.agent_version_id)
            # 按版本锁定的模型运行，不看路由。任务记下的模型必须就是锁定的那个
            pin = await db.get(AgentVersionModel, version.id)
            if pin is None or pin.deployment_id != e.model_id:
                raise AppError("任务的模型和版本锁定的不一致，不能执行", code="MODEL_CHANGED")
            # 会话固定的变量值要符合这个版本的定义：排队期间 Agent 可能重新发布了
            if problem := variables.incompatibility(list(version.variables or []), dict(conv.variables or {}),
                                                    version.system_prompt):  # fmt: skip
                raise AppError(f"{problem}。请新建会话", code="AGENT_VARIABLES_CHANGED")
            # Agent 级参数按锁定的模型配置再查一次，不支持就不调用模型
            agent_params = dict(version.model_params or {})
            errors, _ = models.params.problems(models.params.support_of_config(pin.config), agent_params)
            if errors:
                raise AppError(errors[0][1], code=errors[0][0])
            history, user_input, resume = await load_history(db, e, pin)
            # 检查（启用、授权、指纹、能力）和真正请求用的是同一份读出的配置
            model = await models.resolve_pinned(
                db, pin.deployment_id, pin.fingerprint, e.team_id,
                required_capabilities(version.tools, version.permission_policy),
            )  # fmt: skip
            # Agent 设置了的参数覆盖模型的，没设置的沿用模型的。Runtime 的接口不变
            model = models.params.apply(model, agent_params)
            prompt = compose_prompt(version, dict(conv.variables or {}))
            # 记下实际用的配置：进指纹的字段通过版本的锁定记录查；超时不进指纹，单独记
            await db.execute(
                update(Execution)
                .where(Execution.id == e.id)
                .values(model_fingerprint=pin.fingerprint, model_fp_version=pin.fp_version,
                        model_timeout_seconds=model.timeout_seconds)
            )  # fmt: skip
            await db.commit()
        gateway = ToolGateway(e.id, e.team_id, version, self.recorder, UserApproval(self.recorder, self.worker_id))
        req = RuntimeRequest(
            execution_id=e.id,
            conversation_id=e.conversation_id,
            model=model,
            system_prompt=prompt,
            history=history,
            user_input=user_input,
            max_turns=version.max_turns,
            tools=list(gateway.specs.values()),
            resume_session_id=resume,
        )
        return req, gateway

    async def _finalize(self, o: _Outcome, terminated: bool) -> None:
        e, now = self.execution, datetime.now(UTC)
        if o.status == states.CANCELLED and not terminated:
            o = _Outcome(states.FAILED, error_code="CANCEL_UNCONFIRMED", error_message="没能确认底层任务停止")
        text = o.text or ("".join(self.recorder.partial) if o.status == states.CANCELLED else "")
        async with get_sessionmaker()() as db:
            changed = await states.transition(
                db,
                e.id,
                o.status,
                frm={states.RUNNING, states.WAITING_APPROVAL} if o.status != states.COMPLETED else {states.RUNNING},
                worker_id=self.worker_id,
                end_time=now,
                duration_ms=int((now - e.start_time).total_seconds() * 1000) if e.start_time else None,
                result=text or None,
                error_code=o.error_code,
                error_message=o.error_message,
                runtime_session_id=o.session_id,
                terminated_at=now if terminated else None,
                lease_expires_at=None,
            )
            if not changed:
                log.warning("finalize skipped", extra={"fields": {"execution_id": str(e.id)}})
                return
            message_id = None
            if text:
                # 锁住会话行，保证消息序号不冲突
                await db.execute(select(Conversation.id).where(Conversation.id == e.conversation_id).with_for_update())
                seq = await db.scalar(select(func.max(Message.seq)).where(Message.conversation_id == e.conversation_id))
                m = Message(
                    conversation_id=e.conversation_id,
                    seq=(seq or 0) + 1,
                    role="assistant",
                    content=text,
                    execution_id=e.id,
                )
                db.add(m)
                await db.flush()
                message_id = str(m.id)
            await db.execute(update(Conversation).where(Conversation.id == e.conversation_id).values(updated_at=now))
            await db.commit()
        await self.recorder.status(
            o.status, error_code=o.error_code, error_message=o.error_message, message_id=message_id, text=text or None
        )
        await stream.publish(e.id, "done", {"status": o.status})


async def claim(worker_id: str) -> Execution | None:
    """领取最早的排队任务。SKIP LOCKED 保证多个 Worker 不会领到同一个。"""
    async with get_sessionmaker()() as db:
        e = await db.scalar(
            select(Execution)
            .where(Execution.status == states.QUEUED)
            .order_by(Execution.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not e:
            return None
        now = datetime.now(UTC)
        await states.transition(
            db,
            e.id,
            states.RUNNING,
            frm={states.QUEUED},
            worker_id=None,
            start_time=now,
        )
        await db.execute(
            update(Execution)
            .where(Execution.id == e.id)
            .values(
                worker_id=worker_id,
                lease_expires_at=func.now() + timedelta(seconds=get_settings().worker_lease_seconds),
            )
        )
        await db.commit()
        await db.refresh(e)
        return e


async def reap() -> int:
    """处理失联任务：Worker 崩溃的标记失败；提交后没排上队的重新排队。"""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Execution)
            .where(Execution.status == states.PENDING, Execution.created_at < func.now() - timedelta(seconds=30))
            .values(status=states.QUEUED)
        )
        rows = list(
            await db.scalars(
                update(Execution)
                .where(
                    Execution.status.in_({states.RUNNING, states.WAITING_APPROVAL}),
                    Execution.lease_expires_at < func.now(),
                )
                .values(
                    status=states.FAILED,
                    end_time=func.now(),
                    error_code="WORKER_LOST",
                    error_message="执行进程失联，任务中断",
                    lease_expires_at=None,
                )
                .returning(Execution)
            )
        )
        await db.commit()
    for e in rows:
        await Recorder(e.id, e.model_id).status(
            states.FAILED, error_code="WORKER_LOST", error_message="执行进程失联，任务中断"
        )
        await stream.publish(e.id, "done", {"status": states.FAILED})
    return len(rows)


def new_worker_id() -> str:
    import os
    import socket

    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
