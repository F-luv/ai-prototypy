"""权限点和内置角色的清单。初始化脚本按它写入数据库。"""

PERMISSIONS: dict[str, tuple[str, str]] = {
    "system:admin": ("跨团队管理全部资源", "system"),
    "org:manage": ("管理组织信息", "system"),
    "user:manage": ("管理用户", "system"),
    "team:manage": ("管理团队", "system"),
    "role:manage": ("管理角色", "system"),
    "audit:view": ("查看审计日志", "system"),
    "model:manage": ("管理模型", "model"),
    "mcp:manage": ("管理 MCP 服务和工具", "mcp"),
    "skill:manage": ("管理 Skills", "skill"),
    "agent:manage": ("管理所在团队的 Agent", "agent"),
    "agent:use": ("使用 Agent 对话", "agent"),
    "execution:view_all": ("查看所有团队的执行记录和用量", "execution"),
}

ROLES: dict[str, tuple[str, list[str]]] = {
    "platform_admin": ("平台管理员", list(PERMISSIONS)),
    "agent_developer": ("Agent 开发者", ["agent:manage", "agent:use"]),
    "member": ("普通成员", ["agent:use"]),
}
