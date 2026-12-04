"""数据出站边界：模型和 MCP 的地址必须在运维配置的白名单里。

模型还要检查真正连接的 IP：保存时查一次地址，每次建立连接时再查一次（见 adapters/model_http.py）。
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from app.core.config import get_settings, split_csv
from app.core.errors import BadRequest

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
# 云厂商的元数据地址，有的不在链路本地网段。任何情况下都不能连
_METADATA = {
    ipaddress.ip_address(x)
    for x in ("100.100.100.200", "168.63.129.16", "192.0.0.192", "fd00:ec2::254", "fd20:ce::254")
}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_V4_COMPATIBLE = ipaddress.ip_network("::/96")
# 代理软件（Clash、Mihomo 等）的 Fake-IP 常用网段，不是真地址。列为内网也不能连，否则 IP 检查就没有意义了
_FAKE_IP = (ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("fdfe:dcba::/32"))
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


def _check(url: str, allowed: set[str], label: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        raise BadRequest(f"{label}地址必须是 http(s) 地址")
    if parts.username or parts.password:
        raise BadRequest(f"{label}地址里不能带账号密码")
    if host not in allowed:
        raise BadRequest(f"{label}主机 {host} 不在出站白名单内", code="EGRESS_DENIED")
    if parts.scheme == "http" and host not in split_csv(get_settings().allow_insecure_http_hosts):
        raise BadRequest(f"{label}主机 {host} 必须使用 https", code="EGRESS_DENIED")
    return url.rstrip("/")


def check_mcp_url(url: str) -> str:
    return _check(url, split_csv(get_settings().mcp_egress_hosts), "MCP ")


# ---- 模型 ----


def _listed(host: str, port: int, entries: set[str]) -> bool:
    """清单里写“主机”表示任意端口，写“主机:端口”表示只有这个端口。"""
    name = f"[{host}]" if ":" in host else host
    return host in entries or name in entries or f"{name}:{port}" in entries


def _is_internal_host(host: str, port: int) -> bool:
    s = get_settings()
    # 允许用 http 的主机按说明只能填内网地址，所以也算
    return _listed(host, port, split_csv(s.model_internal_hosts) | split_csv(s.allow_insecure_http_hosts))


def check_model_url(url: str) -> str:
    """返回规范化后的地址。"""
    if any(ord(c) <= 32 or ord(c) >= 127 or c == "\\" for c in url):
        raise BadRequest("模型地址只能用英文、数字和普通符号，不能有空格")
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError as e:
        raise BadRequest("模型地址格式不正确") from e
    if parts.scheme not in ("http", "https") or not host:
        raise BadRequest("模型地址必须是 http(s) 地址")
    if "@" in parts.netloc:
        raise BadRequest("模型地址里不能带账号密码")
    if "?" in url or "#" in url:
        raise BadRequest("模型地址里不能带 ? 或 #，密钥请填在 API Key 里")
    if ".." in parts.path.split("/"):
        raise BadRequest("模型地址的路径不正确")
    port = port or (443 if parts.scheme == "https" else 80)
    s = get_settings()
    if not _listed(host, port, split_csv(s.model_egress_hosts)):
        raise BadRequest(f"模型主机 {host} 不在出站白名单内", code="EGRESS_DENIED")
    if parts.scheme == "http" and not _listed(host, port, split_csv(s.allow_insecure_http_hosts)):
        raise BadRequest(f"模型主机 {host} 必须使用 https", code="EGRESS_DENIED")
    _check_literal_ip(host, port)
    return f"{parts.scheme}://{parts.netloc.lower()}{parts.path.rstrip('/')}"


def _embedded(ip: IpAddress) -> IpAddress:
    """IPv6 里可能包着 IPv4，按里面的地址判断。"""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _NAT64 or (ip in _V4_COMPATIBLE and int(ip) > 1):  # 0 和 1 是 :: 和 ::1
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        return ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else ip)
    return ip


def is_fake_ip(ip: IpAddress) -> bool:
    real = _embedded(ip)
    return any(real.version == n.version and real in n for n in _FAKE_IP)


def ip_allowed(ip: IpAddress, internal: bool) -> bool:
    real = _embedded(ip)
    if is_fake_ip(ip):
        return False
    if real in _METADATA or real.is_link_local or real.is_multicast or real.is_unspecified:
        return False
    if isinstance(real, ipaddress.IPv4Address) and real in ipaddress.ip_network("240.0.0.0/4"):
        return False
    if ip in _NAT64_LOCAL:  # 里面包的 IPv4 放在哪由企业自己定，看不出来
        return False
    return internal or real.is_global


def _check_literal_ip(host: str, port: int) -> None:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if not ip_allowed(ip, _is_internal_host(host, port)):
        raise BadRequest(f"模型主机 {host} 是内网或敏感地址，没有开放", code="EGRESS_PRIVATE_IP")


async def resolve_model_host(host: str, port: int) -> list[str]:
    """建立连接前调用。返回可以连的 IP；有任何一个 IP 不允许就整体拒绝。"""
    host = host.lower()
    if not _listed(host, port, split_csv(get_settings().model_egress_hosts)):
        raise BadRequest(f"模型主机 {host} 不在出站白名单内", code="EGRESS_DENIED")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise BadRequest(f"模型主机 {host} 的域名解析失败", code="MODEL_DNS") from e
    ips = list(dict.fromkeys(ipaddress.ip_address(str(i[4][0]).split("%")[0]) for i in infos))
    internal = _is_internal_host(host, port)
    # 只是为了说清原因，不影响放不放行
    if any(is_fake_ip(ip) for ip in ips):
        raise BadRequest(f"模型主机 {host} 被代理软件解析成了假地址（Fake-IP）", code="EGRESS_FAKE_IP")
    if not ips or not all(ip_allowed(ip, internal) for ip in ips):
        raise BadRequest(f"模型主机 {host} 指向内网或敏感地址，没有开放", code="EGRESS_PRIVATE_IP")
    return [str(ip) for ip in sorted(ips, key=lambda x: x.version)]
