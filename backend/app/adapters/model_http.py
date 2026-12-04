"""访问模型服务的唯一出口：HTTP 客户端和两个 SDK 客户端都在这里创建。

- 每次建立连接都重新检查主机白名单和真实 IP，并且只连检查过的 IP，防止 DNS 被改。TLS 仍按域名校验证书。
- 不跟随重定向，不用环境变量里的代理。
- 密钥只从参数传入，不读环境变量。
"""

import os
import ssl
from collections.abc import Iterable
from typing import Any

import anthropic
import anyio
import httpcore2
import httpx2
import openai

from app.core.egress import resolve_model_host

# 两个 SDK 会自动读这些变量里的密钥、请求头和组织编号。平台的密钥只来自数据库，所以启动时就去掉
for _name in [k for k in os.environ if k.startswith(("ANTHROPIC_", "OPENAI_"))]:
    del os.environ[_name]

CONNECT_TIMEOUT = 15
NO_KEY = "not-needed"  # 本地模型可以不要密钥，但 SDK 要求非空


class _CheckedBackend(httpcore2.AnyIOBackend):
    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109  底层接口规定的参数
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        try:
            with anyio.fail_after(timeout):
                addresses = await resolve_model_host(host, port)
        except TimeoutError as e:
            raise httpcore2.ConnectTimeout("DNS 超时") from e
        except OSError as e:
            raise httpcore2.ConnectError("DNS 解析失败") from e
        for n, address in enumerate(addresses, 1):
            try:
                return await super().connect_tcp(address, port, timeout, local_address, socket_options)
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout):
                if n == len(addresses):
                    raise
        raise httpcore2.ConnectError("没有可用的地址")

    async def connect_unix_socket(self, *_: Any, **__: Any) -> httpcore2.AsyncNetworkStream:
        raise httpcore2.ConnectError("不允许")


def new_http_client(timeout: float) -> httpx2.AsyncClient:
    context: ssl.SSLContext = httpx2.create_ssl_context()  # 校验证书；SSL_CERT_FILE 可以加企业证书
    transport = httpx2.AsyncHTTPTransport(verify=context)
    # 库没有公开的参数，只能换掉连接池。test_model_egress 会发现升级后失效
    transport._pool = httpcore2.AsyncConnectionPool(
        ssl_context=context, network_backend=_CheckedBackend(), keepalive_expiry=5.0
    )
    return httpx2.AsyncClient(
        transport=transport,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx2.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT)),
    )


def anthropic_client(m: Any, http: httpx2.AsyncClient, max_retries: int) -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(
        api_key=m.api_key or NO_KEY,
        base_url=m.base_url,
        http_client=http,
        timeout=http.timeout,
        max_retries=max_retries,
    )


def openai_client(m: Any, http: httpx2.AsyncClient, max_retries: int) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(
        api_key=m.api_key or NO_KEY,
        base_url=m.base_url,
        http_client=http,
        timeout=http.timeout,
        max_retries=max_retries,
    )


def openai_params(m: Any, cap: int | None = None) -> dict[str, Any]:
    """只发送这个模型需要的参数。cap 是测试时的输出上限。"""
    out: dict[str, Any] = {}
    limit = min(x for x in (m.max_output_tokens, cap) if x) if m.max_output_tokens or cap else None
    if limit:
        # OpenAI 官方的新模型只认 max_completion_tokens，其他兼容服务用 max_tokens
        out["max_completion_tokens" if m.provider_type == "openai" else "max_tokens"] = limit
    if m.temperature is not None:
        out["temperature"] = m.temperature
    # DeepSeek 默认会先思考，带工具时要求把思考内容传回去，否则返回 400。平台不保存思考内容，所以对话类型关掉思考
    if m.provider_type == "deepseek" and m.model_type == "chat":
        out["extra_body"] = {"thinking": {"type": "disabled"}}
    return out
