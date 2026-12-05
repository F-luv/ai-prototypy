"""输入变量：只用在系统提示词里的非敏感业务数据（比如客户名、地区）。规则都在这里。

- 写法 {{name}}。一次性按字面替换：不支持表达式、条件、循环，替换进去的值不会再被展开。
- 变量值是用户填的文字，会进入系统提示词，**有提示词注入的风险**。长度限制、枚举只能缩小风险，不是完整的防御；
  平台的授权、工具审批、团队权限、模型选择和执行安全策略都由平台强制执行，变量不参与，也不能依赖提示词。
- 不允许放密码、密钥：值明文存在会话里，并且会发给模型。
- 值在会话开始时填，整个会话固定。每次执行前在服务端检查已有的值是否还符合当前版本的定义，
  不符合就拒绝，提示新建会话；不自动补值，也不伪造历史值。
"""

import re
from typing import Any

from app.core.errors import BadRequest

PLACEHOLDER = re.compile(r"\{\{([a-z][a-z0-9_]{0,31})\}\}")
MAX_VARIABLES = 20
MAX_RENDERED = 60_000  # 替换后系统提示词的总长度上限（提示词本身最长 50000）


def placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER.findall(text))


def normalize(defs: list[Any]) -> list[dict[str, Any]]:
    """把定义整理成固定的样子：比较、摘要、存库都用这一份。调用前 schema 已经校验过格式。"""
    out = []
    for d in defs:
        x = d if isinstance(d, dict) else d.model_dump()
        enum = x["type"] == "enum"
        out.append(
            {
                "name": x["name"],
                "label": x.get("label") or x["name"],
                "type": x["type"],
                "required": bool(x.get("required")),
                "default": x.get("default"),
                "options": list(x.get("options") or []) if enum else [],
                "max_length": None if enum else int(x.get("max_length") or 500),
                "description": x.get("description") or "",
            }
        )
    return out


def check_definitions(defs: list[dict[str, Any]], system_prompt: str) -> None:
    """保存草稿时检查：名字不重复；默认值符合类型；提示词里用到的变量都有定义。"""
    names = [d["name"] for d in defs]
    if len(names) != len(set(names)):
        raise BadRequest("输入变量的名字不能重复", code="AGENT_VARIABLE_INVALID")
    if len(defs) > MAX_VARIABLES:
        raise BadRequest(f"输入变量最多 {MAX_VARIABLES} 个", code="AGENT_VARIABLE_INVALID")
    for d in defs:
        if d["type"] == "enum":
            if not d["options"] or len(set(d["options"])) != len(d["options"]):
                raise BadRequest(f"变量 {d['name']} 是选项类型，要列出不重复的选项", code="AGENT_VARIABLE_INVALID")
        if d["default"] is not None and (problem := _problem(d, d["default"])):
            raise BadRequest(f"变量 {d['name']} 的默认值{problem}", code="AGENT_VARIABLE_INVALID")
    if undefined := placeholders(system_prompt) - set(names):
        listed = "、".join("{{" + n + "}}" for n in sorted(undefined))
        raise BadRequest(f"系统提示词里用到了没有定义的变量：{listed}", code="AGENT_VARIABLE_UNDEFINED")


def unused(defs: list[dict[str, Any]], system_prompt: str) -> list[str]:
    return sorted({d["name"] for d in defs} - placeholders(system_prompt))


def _problem(d: dict[str, Any], value: Any) -> str | None:
    if not isinstance(value, str):
        return "必须是文字"
    if d["type"] == "enum":
        return None if value in d["options"] else "不在可选项里"
    if len(value) > d["max_length"]:
        return f"超过 {d['max_length']} 个字"
    return None


def values_for_new_conversation(defs: list[dict[str, Any]], given: dict[str, Any]) -> dict[str, str]:
    """新建会话时填的值。不认识的名字拒绝；没填的用定义里的默认值（作者明确写的）；必填又没有默认值就拒绝。"""
    known = {d["name"]: d for d in defs}
    if extra := set(given) - set(known):
        raise BadRequest(f"没有这些输入变量：{'、'.join(sorted(extra))}", code="AGENT_VARIABLE_INVALID")
    out: dict[str, str] = {}
    for d in defs:
        value = given.get(d["name"])
        if value is None or value == "":
            if d["default"] is not None:
                out[d["name"]] = d["default"]
            elif d["required"]:
                raise BadRequest(f"请填写 {d['label']}", code="AGENT_VARIABLE_REQUIRED")
            continue
        if problem := _problem(d, value):
            raise BadRequest(f"{d['label']}{problem}", code="AGENT_VARIABLE_INVALID")
        out[d["name"]] = value
    return out


def incompatibility(defs: list[dict[str, Any]], values: dict[str, Any], system_prompt: str) -> str | None:
    """已有会话的值是否还符合这个版本的定义。不符合返回原因（执行会被拒绝）。

    新增的必填变量、类型或选项变了、值超长，都算不兼容；删掉的变量，旧值不再使用。不自动补值。"""
    for d in defs:
        if d["name"] in values:
            if problem := _problem(d, values[d["name"]]):
                return f"变量“{d['label']}”的设置改过，会话里的值{problem}"
        elif d["required"]:
            return f"Agent 新增了必填变量“{d['label']}”，这个会话里没有填"
    if len(render(system_prompt, defs, values)) > MAX_RENDERED:
        return f"填入变量后系统提示词超过 {MAX_RENDERED} 个字"
    return None


def render(system_prompt: str, defs: list[dict[str, Any]], values: dict[str, Any]) -> str:
    """一次性按字面替换。没填的可选变量用默认值，没有默认值就是空。替换进去的值不会再被展开。"""
    known = {d["name"]: d for d in defs}

    def one(m: re.Match[str]) -> str:
        d = known.get(m.group(1))
        if d is None:
            return m.group(0)
        value = values.get(d["name"])
        return value if isinstance(value, str) else (d["default"] or "")

    return PLACEHOLDER.sub(one, system_prompt)
