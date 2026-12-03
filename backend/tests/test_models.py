import asyncio
import json

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.core.crypto import CredentialCipher
from app.core.logging import redact
from app.modules.model.models import ModelCredential

KEY = "sk-ant-THIS-IS-A-SECRET-1234"


async def _provider(admin, **kw):
    return await admin.post(
        "/models/providers",
        {"name": "Claude", "provider_type": "anthropic", "base_url": "https://api.anthropic.com", "api_key": KEY} | kw,
    )


async def test_key_encrypted_and_never_returned(admin, db):
    p = await _provider(admin)
    d = await admin.post(
        "/models/deployments", {"provider_id": p["id"], "name": "Opus", "model_name": "claude-opus-5-5"}
    )
    await admin.post("/models/routes", {"code": "main", "name": "主力", "deployment_id": d["id"], "is_default": True})
    await admin.patch(f"/models/providers/{p['id']}", {"name": "Claude 2"})
    everything = [p, d]
    for path in ("/models/providers", "/models/deployments", "/models/routes", "/audit-logs"):
        everything.append(await admin.get(path))
    dump = json.dumps(everything, ensure_ascii=False)
    assert KEY not in dump and "ciphertext" not in dump
    assert p["api_key_masked"] == "****1234"
    cred = await db.scalar(select(ModelCredential))
    assert KEY not in cred.ciphertext


async def test_only_model_admin(as_user):
    for role in ("member", "agent_developer"):
        u = await as_user(role + "1", role)
        await u.get("/models/providers", expect=403)
        await u.post(
            "/models/providers",
            {"name": "x", "provider_type": "openai", "base_url": "https://api.openai.com"},
            expect=403,
        )


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com",
        "http://api.anthropic.com",
        "file:///etc/passwd",
        "https://u:p@api.anthropic.com",
        "https://api.anthropic.com.evil.com",
    ],
)
async def test_egress_allowlist(admin, url):
    await admin.post("/models/providers", {"name": "x", "provider_type": "openai", "base_url": url}, expect=400)


async def test_changing_url_requires_new_key(admin):
    p = await _provider(admin)
    await admin.patch(f"/models/providers/{p['id']}", {"base_url": "https://api.deepseek.com"}, expect=400)
    await admin.patch(
        f"/models/providers/{p['id']}", {"base_url": "https://api.deepseek.com", "api_key": "sk-new-123456"}
    )


async def test_single_default_route(admin):
    p = await _provider(admin)
    d = await admin.post("/models/deployments", {"provider_id": p["id"], "name": "m", "model_name": "m"})
    for c in ("r1", "r2"):
        await admin.post("/models/routes", {"code": c, "name": c, "deployment_id": d["id"], "is_default": True})
    assert [r["code"] for r in await admin.get("/models/routes") if r["is_default"]] == ["r2"]


async def test_referenced_objects_cannot_be_deleted(admin):
    p = await _provider(admin)
    d = await admin.post("/models/deployments", {"provider_id": p["id"], "name": "m", "model_name": "m"})
    await admin.post("/models/routes", {"code": "r1", "name": "r", "deployment_id": d["id"]})
    await admin.delete(f"/models/providers/{p['id']}", expect=409)
    await admin.delete(f"/models/deployments/{d['id']}", expect=409)


def test_key_rotation():
    k1, k2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    old = CredentialCipher([k1]).encrypt("abc")
    rotated = CredentialCipher([k2, k1]).rotate(old)
    assert CredentialCipher([k2]).decrypt(rotated) == "abc"


def test_log_redaction():
    s = redact('key sk-ant-abcdefgh123 Authorization: Bearer abcdefgh12345 {"password": "hunter2"} pg://u:pw123@h')
    for bad in ("abcdefgh", "hunter2", "pw123"):
        assert bad not in s


@pytest.mark.parametrize("ptype,path", [("anthropic", "/v1/messages"), ("openai_compatible", "/chat/completions")])
async def test_connectivity_ok_and_bad_key(admin, fake_llm, ptype, path):
    base = fake_llm.url + ("" if ptype == "anthropic" else "/v1")
    for key, expected in (("sk-good-key-0001", True), ("sk-bad-key-0001", False)):
        p = await admin.post(
            "/models/providers", {"name": key, "provider_type": ptype, "base_url": base, "api_key": key}
        )
        d = await admin.post("/models/deployments", {"provider_id": p["id"], "name": "m", "model_name": "fake-model"})
        r = await admin.post(f"/models/deployments/{d['id']}/test")
        assert r["ok"] is expected, r
        assert key not in json.dumps(r)
    await asyncio.sleep(0)
