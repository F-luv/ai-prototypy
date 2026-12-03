"""数据出站边界：模型和 MCP 的地址必须在运维配置的白名单里。"""

from urllib.parse import urlsplit

from app.core.config import get_settings, split_csv
from app.core.errors import BadRequest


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


def check_model_url(url: str) -> str:
    return _check(url, split_csv(get_settings().model_egress_hosts), "模型")


def check_mcp_url(url: str) -> str:
    return _check(url, split_csv(get_settings().mcp_egress_hosts), "MCP ")
