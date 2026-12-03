from conftest import new_http

from app import main
from app.main import app


async def test_health_ok():
    async with new_http() as h:
        assert (await h.get("/health/live")).status_code == 200
        assert (await h.get("/health/ready")).json() == {"status": "ok"}


async def test_ready_reports_503_when_dependency_down(monkeypatch):
    async def down():
        raise ConnectionError("pg://user:secret@host")

    monkeypatch.setattr(main, "_ping_redis", down)
    async with new_http() as h:
        r = await h.get("/health/ready")
        assert r.status_code == 503 and r.json()["failed"] == ["redis"] and "secret" not in r.text
        assert (await h.get("/health/live")).status_code == 200


async def test_unhandled_error_has_trace_id(admin, monkeypatch):
    import httpx2

    from app.modules.organization import service

    async def boom(_):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(service, "get_org", boom)
    transport = httpx2.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test", cookies=admin.http.cookies) as h:
        r = await h.get("/api/v1/organization")
    assert r.status_code == 500 and len(r.json()["trace_id"]) == 32 and "internal detail" not in r.text


# ---- 部署配置 ----


def _compose_env():
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[2]
    return root, yaml.safe_load((root / "docker-compose.yml").read_text("utf-8"))["x-backend"]["environment"]


def test_compose_defaults_match_settings():
    import re

    from app.core.config import Settings

    _, env = _compose_env()
    for name, field in Settings.model_fields.items():
        m = re.fullmatch(r"\$\{AAP_\w+:-(.*)\}", str(env.get(f"AAP_{name.upper()}", "")))
        if m:
            assert m[1] == (str(field.default).lower() if isinstance(field.default, bool) else str(field.default)), name


def test_env_example_covers_compose():
    import re

    root, _ = _compose_env()
    used = set(re.findall(r"\$\{([A-Z_]+)", (root / "docker-compose.yml").read_text("utf-8")))
    listed = set(re.findall(r"^([A-Z_]+)=", (root / ".env.example").read_text("utf-8"), re.M))
    assert used == listed


def test_out_of_range_settings_rejected(monkeypatch):
    import pytest
    from pydantic import ValidationError

    from app.core.config import Settings

    for key, bad in (("TOOL_TIMEOUT_SECONDS", "301"), ("WORKER_LEASE_SECONDS", "0"), ("SESSION_TTL_SECONDS", "-1")):
        with monkeypatch.context() as m:
            m.setenv(f"AAP_{key}", bad)
            with pytest.raises(ValidationError, match=key.lower()):
                Settings()
