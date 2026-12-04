"""2.2 模型出站安全：每次真正发请求时，检查都要生效。"""

import asyncio
import datetime
import ipaddress
import os
import ssl
import subprocess
import sys

import httpcore2
import httpx2
import pytest
from model_kit import check, model, provider, redirect, upstream

from app.adapters.model_http import new_http_client
from app.core import egress
from app.core.config import get_settings
from app.core.errors import BadRequest

META = "169.254.169.254"


@pytest.fixture
def hosts(monkeypatch):
    def use(**kw):
        for k, v in kw.items():
            monkeypatch.setattr(get_settings(), k, v)

    return use


@pytest.fixture
async def dns(monkeypatch):
    """把域名解析改成指定的结果。"""
    table: dict[str, list[str]] = {}
    loop = asyncio.get_running_loop()
    real = loop.getaddrinfo

    async def fake(host, port, **kw):
        if host in table:
            return [(0, 0, 0, "", (ip, port)) for ip in table[host]]
        return await real(host, port, **kw)

    monkeypatch.setattr(loop, "getaddrinfo", fake, raising=False)
    return table


@pytest.mark.parametrize(
    "url",
    [
        "ftp://api.anthropic.com",
        "file:///etc/passwd",
        "https://",
        "https://u:p@api.anthropic.com",
        "https://u@api.anthropic.com",
        "https://api.anthropic.com?key=abc",
        "https://api.anthropic.com/v1#x",
        "https://api.anthropic.com/../x",
        "https://api.anthropic.com\\@evil.com",
        "https://api.anthropic.com:99999",
        "https://api.anthropic.com evil.com",
        "https://api.anthropic。com",
        "https://api.anthropic.com.",
        "https://api.anthropic.com.evil.com",
        "http://api.anthropic.com",
        "http://2130706433",
        "http://0x7f.0.0.1",
        "http://127.1",
        "http://[::1]",
        "http://[::ffff:127.0.0.1]",
        f"http://{META}",
        "http://localhost",
    ],
)
async def test_bad_urls_rejected(admin, url):
    body = {"name": "x", "provider_type": "openai_compatible", "base_url": url}
    await admin.post("/models/providers", body, expect=400)


@pytest.mark.parametrize(
    "ip,public,internal",
    [
        ("8.8.8.8", True, True),
        ("2606:4700::1111", True, True),
        ("10.0.0.5", False, True),
        ("192.168.1.2", False, True),
        ("172.18.0.3", False, True),
        ("100.64.1.1", False, True),
        ("127.0.0.1", False, True),
        ("::1", False, True),
        ("fd00::5", False, True),
        ("::ffff:10.0.0.5", False, True),
        ("64:ff9b::a00:5", False, True),  # NAT64 里包着 10.0.0.5
        ("2002:a00:5::", False, True),  # 6to4 里包着 10.0.0.5
        # 代理软件的假地址，列为内网也不行
        ("198.18.0.5", False, False),
        ("198.19.255.1", False, False),
        ("::ffff:198.18.0.5", False, False),
        ("fdfe:dcba:9876::5", False, False),
        ("::a00:5", False, True),  # 旧式写法里包着 10.0.0.5
        # 下面这些，就算主机列为内网也不行
        (f"::{META}", False, False),
        ("64:ff9b:1::a9fe:a9fe", False, False),
        (META, False, False),
        (f"::ffff:{META}", False, False),
        ("64:ff9b::a9fe:a9fe", False, False),
        ("fe80::1", False, False),
        ("fd00:ec2::254", False, False),
        ("100.100.100.200", False, False),
        ("168.63.129.16", False, False),
        ("0.0.0.0", False, False),
        ("::", False, False),
        ("224.0.0.1", False, False),
        ("255.255.255.255", False, False),
    ],
)
def test_ip_rules(ip, public, internal):
    a = ipaddress.ip_address(ip)
    assert (egress.ip_allowed(a, False), egress.ip_allowed(a, True)) == (public, internal)


@pytest.mark.parametrize("ips", [["10.1.2.3"], ["127.0.0.1"], [META], ["8.8.8.8", "10.1.2.3"]])
@pytest.mark.parametrize("ptype", ["anthropic", "openai_compatible"])
async def test_dns_pointing_inside_is_blocked(admin, dns, ips, ptype):
    """保存时域名正常，之后 DNS 被改到内网：真正请求时拒绝。"""
    p = await provider(admin, "https://api.deepseek.com", ptype)
    d = await admin.post("/models/deployments", {"provider_id": p["id"], "name": "m", "model_name": "m"})
    dns["api.deepseek.com"] = ips
    r = await check(admin, d)
    assert (r["ok"], r["code"]) == (False, "EGRESS_PRIVATE_IP"), r


@pytest.mark.parametrize("ips", [["198.18.0.7"], ["fdfe:dcba:9876::7"], ["8.8.8.8", "fdfe:dcba:9876::7"]])
@pytest.mark.parametrize("internal", ["", "api.deepseek.com"])
async def test_fake_ip_is_blocked_and_explained(admin, dns, hosts, ips, internal):
    """代理软件的假地址：就算把主机列为内网也拒绝，并说清楚原因。提示里没有 IP 和主机。"""
    p = await provider(admin, "https://api.deepseek.com")
    d = await admin.post("/models/deployments", {"provider_id": p["id"], "name": "m", "model_name": "m"})
    hosts(model_internal_hosts=internal)
    dns["api.deepseek.com"] = ips
    r = await check(admin, d)
    assert (r["ok"], r["code"]) == (False, "EGRESS_FAKE_IP"), r
    assert "Fake-IP" in r["message"] and "198.18" not in r["message"] and "deepseek" not in r["message"]


async def test_dns_failure_has_its_own_code(admin, monkeypatch):
    p = await provider(admin, "https://api.deepseek.com")
    d = await admin.post("/models/deployments", {"provider_id": p["id"], "name": "m", "model_name": "m"})

    async def broken(*a, **kw):
        raise OSError("Name or service not known")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", broken, raising=False)
    r = await check(admin, d)
    assert (r["ok"], r["code"]) == (False, "MODEL_DNS"), r


async def test_relay_reports_fake_ip_without_retry(dns):
    """Claude 走转发口时，同样拒绝并说清原因，也不让它反复重试。"""
    import uuid

    from app.adapters.claude.relay import ModelRelay
    from app.modules.model.service import ResolvedModel

    dns["api.anthropic.com"] = ["198.18.0.7"]
    m = ResolvedModel(uuid.uuid4(), "m", "anthropic", "https://api.anthropic.com", "k" * 20, "anthropic_messages", 10)
    async with ModelRelay(m) as relay, httpx2.AsyncClient(trust_env=False) as c:
        body = {"model": "m", "messages": []}
        r = await c.post(relay.url + "/v1/messages", json=body, headers={"x-api-key": relay.token})
    assert r.status_code == 403 and r.headers["x-should-retry"] == "false"
    assert relay.failure.code == "EGRESS_FAKE_IP"


async def test_connects_to_the_checked_ip_only(dns, monkeypatch):
    """检查用的 IP 就是连接用的 IP，中间不会再解析一次。"""
    dns["api.deepseek.com"] = ["8.8.8.8"]
    tried = []

    async def record(self, host, port, *a, **kw):
        tried.append(host)
        raise httpcore2.ConnectError("stop")

    monkeypatch.setattr(httpcore2.AnyIOBackend, "connect_tcp", record)
    async with new_http_client(5) as c:
        with pytest.raises(httpx2.ConnectError):
            await c.get("https://api.deepseek.com/")
    assert tried == ["8.8.8.8"]


async def test_host_list_checked_at_connect_time(hosts):
    """部署白名单收紧后，已保存的地址立刻不能用。"""
    with upstream() as up:
        hosts(model_egress_hosts="api.anthropic.com")
        async with new_http_client(5) as c:
            with pytest.raises(BadRequest) as e:
                await c.get(up.url)
        assert e.value.code == "EGRESS_DENIED" and not up.seen


async def test_internal_host_needs_explicit_listing(admin, hosts):
    with upstream() as up:
        _, d = await model(admin, up.url)
        assert (await check(admin, d))["ok"], "明确开放的内网地址应该能用"
        hosts(allow_insecure_http_hosts="", model_internal_hosts="")
        assert egress.ip_allowed(ipaddress.ip_address("127.0.0.1"), False) is False
        n = len(up.seen)
        async with new_http_client(5) as c:
            with pytest.raises(BadRequest):
                await c.get(up.url)
        assert len(up.seen) == n


async def test_port_can_be_pinned(hosts):
    hosts(
        model_egress_hosts="10.0.0.5:8000,[fd00::5]:9000",
        allow_insecure_http_hosts="10.0.0.5:8000,[fd00::5]:9000",
    )
    for ok in ("http://10.0.0.5:8000/v1", "http://[fd00::5]:9000"):
        assert egress.check_model_url(ok) == ok
    for bad in ("http://10.0.0.5:6379", "http://10.0.0.5", "http://[fd00::5]:22"):
        with pytest.raises(BadRequest):
            egress.check_model_url(bad)


@pytest.mark.parametrize("ptype", ["anthropic", "openai_compatible"])
async def test_redirect_not_followed(admin, ptype):
    """白名单里的地址返回跳转，也不会带着密钥去另一个地址。"""
    with upstream() as target, upstream(lambda r: redirect(target.url + r["path"])) as up:
        _, d = await model(admin, up.url, ptype)
        r = await check(admin, d)
        assert (r["ok"], r["code"]) == (False, "MODEL_REDIRECT"), r
        assert up.seen and not target.seen


async def test_proxy_variables_ignored(admin, monkeypatch):
    with upstream() as proxy, upstream() as up:
        for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "ALL_PROXY"):
            monkeypatch.setenv(k, proxy.url)
        monkeypatch.setenv("NO_PROXY", "")
        _, d = await model(admin, up.url)
        assert (await check(admin, d))["ok"]
        assert up.seen and not proxy.seen


async def test_tls_certificate_is_verified(tmp_path):
    """自签名证书必须被拒绝。"""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .sign(key, hashes.SHA256())
    )
    crt, pem = tmp_path / "c.crt", tmp_path / "k.txt"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, pem)
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0, ssl=ctx)
    port = server.sockets[0].getsockname()[1]
    async with new_http_client(5) as c:
        with pytest.raises(httpx2.ConnectError, match="(?i)certificate"):
            await c.get(f"https://127.0.0.1:{port}/")
    server.close()


def test_sdk_environment_credentials_removed():
    """SDK 会自动读的环境变量，加载出站模块时就去掉。"""
    env = {k: "leak" for k in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS", "OPENAI_API_KEY", "OPENAI_ORG_ID")}
    code = (
        "import os, app.adapters.model_http; print([k for k in os.environ if k.startswith(('ANTHROPIC_','OPENAI_'))])"
    )
    out = subprocess.run([sys.executable, "-c", code], env=os.environ | env, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_no_other_http_client_for_models():
    """模型只能从 model_http 出去：别的地方不能自己建客户端。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    bad = [
        str(f.relative_to(root))
        for f in root.rglob("*.py")
        for word in ("AsyncOpenAI(", "AsyncAnthropic(", "AsyncClient(", "verify=False")
        if word in f.read_text("utf-8") and f.name != "model_http.py" and "mcp" not in f.parts
    ]
    assert not bad, bad
