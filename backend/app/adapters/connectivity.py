"""模型连通性测试：发一个最小请求，验证地址、密钥和模型名。"""

import time
from dataclasses import dataclass

import anthropic
import httpx2
import openai

from app.core.logging import redact


@dataclass
class ConnectivityResult:
    ok: bool
    message: str
    latency_ms: int


def describe_error(e: Exception) -> str:
    """给用户看的错误说明，不含密钥。两个 SDK 的异常类结构一致。"""
    mods = (anthropic, openai)
    if isinstance(e, tuple(m.AuthenticationError for m in mods)):
        return "密钥无效（401）"
    if isinstance(e, tuple(m.PermissionDeniedError for m in mods)):
        return "密钥没有权限（403）"
    if isinstance(e, tuple(m.NotFoundError for m in mods)):
        return "模型或接口地址不存在（404）"
    if isinstance(e, tuple(m.RateLimitError for m in mods)):
        return "请求过多或额度不足（429）"
    if isinstance(e, tuple(m.APITimeoutError for m in mods)):
        return "连接超时"
    if isinstance(e, tuple(m.APIStatusError for m in mods)):
        return redact(f"模型服务返回 {e.status_code}：{str(e)[:300]}")
    if isinstance(e, tuple(m.APIConnectionError for m in mods)):
        return "无法连接到模型服务"
    return redact(f"{type(e).__name__}：{str(e)[:300]}")


def new_http_client(timeout: float) -> httpx2.AsyncClient:
    # 不跟随重定向，避免请求被带到白名单之外
    return httpx2.AsyncClient(timeout=timeout, follow_redirects=False)


async def test_connection(
    provider_type: str, base_url: str, api_key: str | None, model_name: str
) -> ConnectivityResult:
    start = time.monotonic()
    ok, message = True, "连接成功"
    try:
        async with new_http_client(30) as http:
            if provider_type == "anthropic":
                client = anthropic.AsyncAnthropic(api_key=api_key, base_url=base_url, http_client=http, max_retries=0)
                await client.messages.create(
                    model=model_name, max_tokens=16, messages=[{"role": "user", "content": "ping"}]
                )
            else:
                oc = openai.AsyncOpenAI(
                    api_key=api_key or "not-needed", base_url=base_url, http_client=http, max_retries=0
                )
                await oc.chat.completions.create(model=model_name, messages=[{"role": "user", "content": "ping"}])
    except Exception as e:
        ok, message = False, describe_error(e)
    return ConnectivityResult(ok, message, int((time.monotonic() - start) * 1000))
