"""供应商、协议和 Runtime 的对应关系。没实现、没验证的组合不写进来。"""

from app.core.errors import BadRequest

ANTHROPIC, OPENAI_CHAT = "anthropic_messages", "openai_chat"
# 供应商类型 → 支持的协议，第一个是默认
PROTOCOLS: dict[str, tuple[str, ...]] = {
    "anthropic": (ANTHROPIC,),
    "openai": (OPENAI_CHAT,),
    "deepseek": (OPENAI_CHAT,),
    "openai_compatible": (OPENAI_CHAT,),
    "local": (OPENAI_CHAT,),
}
# 这些供应商没有密钥就不能调用
KEY_REQUIRED = {"anthropic", "openai", "deepseek"}


def pick_protocol(provider_type: str, protocol: str | None) -> str:
    allowed = PROTOCOLS[provider_type]
    if protocol and protocol not in allowed:
        raise BadRequest("这类供应商不支持这个协议")
    return protocol or allowed[0]


def runtime_for(provider_type: str, protocol: str) -> str:
    """Claude Runtime 只跑 Claude；OpenAI Chat 协议走 Generic Runtime。"""
    if protocol == ANTHROPIC and provider_type == "anthropic":
        return "claude"
    return "generic" if protocol == OPENAI_CHAT else ""


def check_params(protocol: str, model_type: str, temperature: float | None) -> None:
    if temperature is None:
        return
    if protocol == ANTHROPIC:
        raise BadRequest("Claude Runtime 不支持设置 Temperature，请留空")
    if model_type == "reasoning":
        raise BadRequest("推理模型不支持设置 Temperature，请留空")
