"""集中导入所有 ORM 模型，供 Alembic 使用。"""

from app.modules.agent import models as _agent  # noqa: F401
from app.modules.audit import models as _audit  # noqa: F401
from app.modules.capability import models as _capability  # noqa: F401
from app.modules.conversation import models as _conversation  # noqa: F401
from app.modules.execution import models as _execution  # noqa: F401
from app.modules.identity import models as _identity  # noqa: F401
from app.modules.mcp import models as _mcp  # noqa: F401
from app.modules.model import models as _model  # noqa: F401
from app.modules.organization import models as _organization  # noqa: F401
from app.modules.permission import models as _permission  # noqa: F401
from app.modules.skill import models as _skill  # noqa: F401
