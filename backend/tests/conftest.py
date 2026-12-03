"""测试使用真实的 PostgreSQL 和 Redis。表结构由 Alembic 迁移建立，不用 create_all。"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

BACKEND = Path(__file__).resolve().parent.parent
BASE = os.environ.get("AAP_TEST_PG", "postgresql+asyncpg://aap:dev-only@127.0.0.1:55432")
os.environ.update(
    AAP_ENVIRONMENT="test",
    AAP_DATABASE_URL=f"{BASE}/aap_test",
    AAP_REDIS_URL=os.environ.get("AAP_TEST_REDIS", "redis://127.0.0.1:56379/15"),
    AAP_ENCRYPTION_KEYS=Fernet.generate_key().decode(),
    AAP_COOKIE_SECURE="false",
    AAP_MODEL_EGRESS_HOSTS="127.0.0.1,api.anthropic.com,api.deepseek.com",
    AAP_MCP_EGRESS_HOSTS="127.0.0.1",
    AAP_ALLOW_INSECURE_HTTP_HOSTS="127.0.0.1",
    AAP_CLAUDE_DATA_DIR=tempfile.mkdtemp(prefix="aap-claude-"),
    AAP_STDIO_LAUNCHERS_FILE=str(BACKEND / "tests" / "stdio_launchers.yaml"),
    AAP_WORKER_LEASE_SECONDS="6",
    AAP_CANCEL_GRACE_SECONDS="5",
    AAP_APPROVAL_TIMEOUT_SECONDS="8",
)

import asyncpg  # noqa: E402
import httpx2  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app import bootstrap  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.redis import get_redis  # noqa: E402
from app.db.session import get_engine, get_sessionmaker  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.identity.models import User  # noqa: E402
from app.modules.permission.models import Role, UserRole  # noqa: E402

PASSWORD = "Test-passw0rd"
HEADERS = {"X-Requested-With": "aap"}


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _database():
    conn = await asyncpg.connect(BASE.replace("+asyncpg", "") + "/postgres")
    await conn.execute("DROP DATABASE IF EXISTS aap_test WITH (FORCE)")
    await conn.execute("CREATE DATABASE aap_test")
    await conn.close()
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True)
    yield
    await get_engine().dispose()


@pytest_asyncio.fixture(autouse=True)
async def _clean():
    tables = ",".join(Base.metadata.tables)
    async with get_engine().begin() as c:
        await c.execute(text(f"TRUNCATE {tables} CASCADE"))
    await get_redis().flushdb()
    async with get_sessionmaker()() as db:
        await bootstrap.seed_base(db)
    yield


@pytest_asyncio.fixture
async def db():
    async with get_sessionmaker()() as s:
        yield s


class Api:
    """已登录用户的客户端。默认要求请求成功并返回 data；expect 指定预期的错误状态码。"""

    def __init__(self, http: httpx2.AsyncClient, user_id: str):
        self.http, self.user_id = http, user_id

    async def call(self, method: str, path: str, *, expect: int = 200, **kw):
        r = await self.http.request(method, "/api/v1" + path, **kw)
        assert r.status_code == expect, f"{method} {path} -> {r.status_code}: {r.text}"
        body = r.json()
        assert set(body) >= {"code", "message", "data", "trace_id"}
        return body["data"] if expect == 200 else body

    async def get(self, path, **kw):
        return await self.call("GET", path, **kw)

    async def post(self, path, json=None, **kw):
        return await self.call("POST", path, json=json, **kw)

    async def put(self, path, json=None, **kw):
        return await self.call("PUT", path, json=json, **kw)

    async def patch(self, path, json=None, **kw):
        return await self.call("PATCH", path, json=json, **kw)

    async def delete(self, path, **kw):
        return await self.call("DELETE", path, **kw)


def new_http() -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test", headers=HEADERS)


async def make_user(username: str, role: str) -> str:
    async with get_sessionmaker()() as s:
        u = User(username=username, display_name=username, password_hash=await hash_password(PASSWORD))
        s.add(u)
        await s.flush()
        rid = await s.scalar(select(Role.id).where(Role.code == role))
        s.add(UserRole(user_id=u.id, role_id=rid))
        await s.commit()
        return str(u.id)


async def login(username: str) -> httpx2.AsyncClient:
    http = new_http()
    r = await http.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return http


@pytest_asyncio.fixture
async def as_user():
    clients = []

    async def make(username: str, role: str = "member", *teams: str, admin: "Api | None" = None, lead=False) -> Api:
        uid = await make_user(username, role)
        for t in teams:
            await admin.put(f"/teams/{t}/members", {"user_id": uid, "member_role": "lead" if lead else "member"})
        http = await login(username)
        clients.append(http)
        return Api(http, uid)

    yield make
    for c in clients:
        await c.aclose()


@pytest_asyncio.fixture
async def admin(as_user) -> Api:
    return await as_user("root", "platform_admin")


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---- 真实启动的假模型服务和示例 MCP 服务 ----

import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

import uvicorn  # noqa: E402

os.environ["TEST_PYTHON"] = sys.executable
os.environ["TEST_DEMO_MCP"] = str(BACKEND.parent / "devtools" / "demo_mcp.py")
os.environ["DEMO_MCP_TOKEN"] = "demo-mcp-token-123456"


class Server:
    def __init__(self, application):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.app = application
        self.url = f"http://127.0.0.1:{self.port}"
        self.server = uvicorn.Server(uvicorn.Config(application, port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.02)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(5)


@pytest.fixture(scope="session")
def fake_llm():
    from devtools.fake_llm import app as llm

    s = Server(llm)
    yield s
    s.stop()


@pytest.fixture(scope="session")
def demo_mcp():
    from devtools.demo_mcp import http_app

    s = Server(http_app())
    yield s
    s.stop()


@pytest_asyncio.fixture
async def plat(admin, fake_llm, demo_mcp):
    from platform_kit import build

    return await build(admin, fake_llm, demo_mcp)


@pytest_asyncio.fixture
async def worker():
    import asyncio

    from app.worker import Worker

    w = Worker()
    task = asyncio.create_task(w.run())
    yield w
    w.stop()
    await asyncio.wait([task], timeout=30)
