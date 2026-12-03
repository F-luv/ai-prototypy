from fastapi import APIRouter

from app.modules.agent.api import router as agents
from app.modules.audit.api import router as audit
from app.modules.capability.api import router as tools
from app.modules.conversation.api import router as conversations
from app.modules.execution.api import router as executions
from app.modules.identity.api import auth_router
from app.modules.identity.api import router as users
from app.modules.mcp.api import router as mcp
from app.modules.model.api import router as models
from app.modules.monitoring.api import router as monitoring
from app.modules.organization.api import org_router
from app.modules.organization.api import router as teams
from app.modules.permission.api import router as roles
from app.modules.skill.api import router as skills

api_router = APIRouter()
for r in (
    auth_router, users, org_router, teams, roles, models, agents, conversations, executions,
    mcp, tools, skills, monitoring, audit,
):  # fmt: skip
    api_router.include_router(r)
