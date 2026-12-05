"""Agent 级模型参数：这一阶段只有 Temperature 和最大输出长度。

规则：
- 默认沿用模型中心的配置，Agent 没设置的参数不额外发送。
- 支不支持看协议、Runtime、模型类型和模型配置的已知情况。协议允许不等于这个模型一定接受：
  这种情况标成“没验证”，以实际调用为准，不说成已经验证。
- 不支持的参数拒绝（保存、检查、发布、调试、执行前都会查），不悄悄忽略。
- 最大输出长度不能超过模型配置的上限；模型没配上限时，平台不编造一个上限，只提醒。
- 参数进入不可变的 Agent 版本；模型中心的行为指纹不变，仍然只管模型自己的配置。
"""

import dataclasses
from dataclasses import dataclass
from typing import Any

from app.modules.model.protocols import ANTHROPIC

FIELDS = ("temperature", "max_output_tokens")


@dataclass(frozen=True)
class ParamSupport:
    temperature: str  # unsupported：不能设；unverified：协议允许，这个模型是否接受没验证
    temperature_note: str
    max_output_cap: int | None  # 模型配置的输出上限；None 表示模型没配，平台不知道真实上限

    def out(self) -> dict[str, Any]:
        return {
            "temperature": {"status": self.temperature, "note": self.temperature_note},
            "max_output_tokens": {
                "status": "unverified",
                "cap": self.max_output_cap,
                "note": f"不能超过模型配置的上限 {self.max_output_cap}"
                if self.max_output_cap
                else "模型没有配置输出上限，平台不知道模型的真实上限，以实际调用为准",
            },
        }


def support(api_protocol: str, model_type: str, max_output_tokens: int | None) -> ParamSupport:
    if api_protocol == ANTHROPIC:
        temp, note = "unsupported", "Claude Runtime 不支持设置 Temperature"
    elif model_type == "reasoning":
        temp, note = "unsupported", "推理模型不支持设置 Temperature"
    else:
        temp, note = "unverified", "协议允许设置 Temperature；这个模型是否接受没有验证，以实际调用为准"
    return ParamSupport(temp, note, max_output_tokens)


def support_of_config(config: dict[str, Any]) -> ParamSupport:
    """按版本锁定的模型配置（不含密钥的副本）判断。"""
    return support(config.get("api_protocol", ""), config.get("model_type", "chat"), config.get("max_output_tokens"))


def normalize(params: Any) -> dict[str, Any]:
    """只保留设置了的参数，存库、比较、摘要都用这一份。"""
    raw = params if isinstance(params, dict) else (params.model_dump() if params is not None else {})
    return {k: raw[k] for k in FIELDS if raw.get(k) is not None}


def problems(s: ParamSupport, params: dict[str, Any]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """返回（错误、提醒）。错误会挡住保存、发布、调试和执行。"""
    errors, warnings = [], []
    if "temperature" in params:
        if s.temperature == "unsupported":
            errors.append(("AGENT_PARAM_UNSUPPORTED", f"{s.temperature_note}，请去掉 Agent 的 Temperature"))
        else:
            warnings.append(("AGENT_PARAM_UNVERIFIED", f"Agent 设置了 Temperature：{s.temperature_note}"))
    if "max_output_tokens" in params:
        if s.max_output_cap is not None and params["max_output_tokens"] > s.max_output_cap:
            errors.append(
                (
                    "AGENT_PARAM_OVER_LIMIT",
                    f"Agent 的最大输出长度 {params['max_output_tokens']} 超过了模型配置的上限 {s.max_output_cap}",
                )
            )
        elif s.max_output_cap is None:
            warnings.append(
                ("AGENT_PARAM_UNVERIFIED", "模型没有配置输出上限，平台不知道模型的真实上限，最大输出长度以实际调用为准")
            )
    return errors, warnings


def effective(model_temperature: float | None, model_max: int | None, params: dict[str, Any]) -> dict[str, Any]:
    """实际发送的参数：Agent 设置了就用 Agent 的，否则沿用模型的；都没有就不发送（None）。"""
    return {
        "temperature": params.get("temperature", model_temperature),
        "max_output_tokens": params.get("max_output_tokens", model_max),
    }


def apply(model: Any, params: dict[str, Any]) -> Any:
    """把 Agent 参数合并进 Runtime 要用的模型（ResolvedModel）。Runtime 的接口不变。"""
    if not params:
        return model
    e = effective(model.temperature, model.max_output_tokens, params)
    return dataclasses.replace(model, temperature=e["temperature"], max_output_tokens=e["max_output_tokens"])
