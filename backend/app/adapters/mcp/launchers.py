"""STDIO 启动项。只从运维维护的配置文件读取，接口只能引用名字。"""

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.core.config import get_settings
from app.core.errors import AppError, BadRequest


@dataclass(frozen=True)
class Launcher:
    key: str
    description: str
    command: str
    args: list[str]
    cwd: str
    env: dict[str, str] = field(default_factory=dict)


def load_launchers() -> dict[str, Launcher]:
    path: Path = get_settings().stdio_launchers_file
    if not path.is_file():
        return {}
    raw = (yaml.safe_load(path.read_text("utf-8")) or {}).get("launchers") or {}
    out = {}
    for key, v in raw.items():
        item = Launcher(
            key=key,
            description=v.get("description", ""),
            command=os.path.expandvars(v["command"]),
            args=[os.path.expandvars(str(a)) for a in v.get("args", [])],
            cwd=v["cwd"],
            env={k: os.path.expandvars(str(x)) for k, x in (v.get("env") or {}).items()},
        )
        if not Path(item.command).is_absolute() or not Path(item.cwd).is_absolute():
            raise AppError(f"启动项 {key} 的 command 和 cwd 必须是绝对路径")
        out[key] = item
    return out


def get_launcher(key: str) -> Launcher:
    item = load_launchers().get(key)
    if not item:
        raise BadRequest("启动项不存在，请联系运维在配置文件中登记")
    return item
