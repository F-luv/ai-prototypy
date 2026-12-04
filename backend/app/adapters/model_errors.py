"""模型调用失败的分类。text 是平台写死的，谁都能看；detail 来自供应商，只给本人看。"""

import json
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx2
import openai

from app.core.errors import AppError
from app.core.logging import redact

TEXTS = {
    "MODEL_AUTH": "密钥无效（401）",
    "MODEL_FORBIDDEN": "密钥没有权限（403）",
    "MODEL_NOT_FOUND": "模型或接口地址不存在（404）",
    "MODEL_BAD_REQUEST": "模型不支持这些参数或内容",
    "MODEL_RATE_LIMIT": "请求过多，被限流（429）",
    "MODEL_QUOTA": "账户额度不足",
    "MODEL_TIMEOUT": "连接超时",
    "MODEL_NETWORK": "无法连接到模型服务",
    "MODEL_SERVER": "模型服务异常",
    "MODEL_REDIRECT": "接口地址要求跳转，已拦截",
    "MODEL_BAD_RESPONSE": "返回的格式不兼容",
    "MODEL_DNS": "域名解析失败，请检查服务器的 DNS",
    "EGRESS_DENIED": "接口地址不允许访问",
    "EGRESS_FAKE_IP": "域名被代理软件解析成了假地址（Fake-IP），请让代理软件排除这个域名",
    "EGRESS_PRIVATE_IP": "域名解析到了内网或敏感地址，没有开放，请检查 DNS 和代理",
    "MODEL_NO_CREDENTIAL": "还没有配置 API Key",
    "CREDENTIAL_DECRYPT_FAILED": "密钥无法解密，请检查加密密钥",
    "MODEL_ERROR": "模型调用失败",
}
# 2.1 之前写进数据库的旧说法，也是平台写死的
SAFE_TEXTS = {*TEXTS.values(), "请求过多或额度不足（429）"}
_QUOTA = ("insufficient_quota", "billing_error", "insufficient balance", "credit balance", "exceeded_current_quota")


@dataclass(frozen=True)
class ModelFailure:
    code: str
    detail: str = ""

    @property
    def text(self) -> str:
        return TEXTS[self.code]

    @property
    def full(self) -> str:
        return f"{self.text}：{self.detail}" if self.detail else self.text


def scrub(text: str, secret: str | None) -> str:
    """先去掉这次用的密钥原文：不是每家的密钥都有固定开头。"""
    if secret and len(secret) >= 6:
        text = text.replace(secret, "***")
    return redact(text)[:300]


def from_status(status: int, body: str, secret: str | None = None) -> ModelFailure:
    low = body.lower()
    if 300 <= status < 400:
        return ModelFailure("MODEL_REDIRECT")
    if status == 402 or (status in (400, 403, 429) and any(w in low for w in _QUOTA)):
        return ModelFailure("MODEL_QUOTA")
    fixed = {
        401: "MODEL_AUTH",
        403: "MODEL_FORBIDDEN",
        404: "MODEL_NOT_FOUND",
        408: "MODEL_TIMEOUT",
        429: "MODEL_RATE_LIMIT",
    }
    if status in fixed:
        return ModelFailure(fixed[status])
    code = "MODEL_SERVER" if status >= 500 else "MODEL_BAD_REQUEST"
    return ModelFailure(code, scrub(f"{status} {body}", secret))


def classify(e: BaseException, secret: str | None = None) -> ModelFailure:
    chain: BaseException | None = e
    while chain is not None:  # 出站检查的拒绝会被 SDK 包成“连接失败”
        if isinstance(chain, AppError) and chain.code in TEXTS:
            return ModelFailure(chain.code)
        chain = chain.__cause__ or chain.__context__
    if isinstance(e, anthropic.APIStatusError | openai.APIStatusError):
        return from_status(e.status_code, _body(e), secret)
    if isinstance(e, anthropic.APITimeoutError | openai.APITimeoutError | httpx2.TimeoutException | TimeoutError):
        return ModelFailure("MODEL_TIMEOUT")
    if isinstance(e, anthropic.APIResponseValidationError | openai.APIResponseValidationError):
        return ModelFailure("MODEL_BAD_RESPONSE")
    if isinstance(e, anthropic.APIConnectionError | openai.APIConnectionError | httpx2.TransportError | OSError):
        return ModelFailure("MODEL_NETWORK")
    if isinstance(e, anthropic.APIError | openai.APIError):  # 流式中途返回的错误
        if any(w in _body(e).lower() for w in _QUOTA):
            return ModelFailure("MODEL_QUOTA")
        return ModelFailure("MODEL_SERVER", scrub(str(e), secret))
    if isinstance(e, ValueError | TypeError | AttributeError | KeyError | IndexError):
        return ModelFailure("MODEL_BAD_RESPONSE")
    return ModelFailure("MODEL_ERROR", scrub(type(e).__name__, secret))


def _body(e: Any) -> str:
    body = getattr(e, "body", None)
    try:
        return json.dumps(body, ensure_ascii=False)[:2000] if body else str(e)[:2000]
    except (TypeError, ValueError):
        return str(e)[:2000]
