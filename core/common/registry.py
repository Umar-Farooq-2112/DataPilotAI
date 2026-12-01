"""Imports every module's models so Alembic (and `Base.metadata`) sees one complete schema (R3).

Importing this module is the only thing required to make every table known to SQLAlchemy; nothing
here needs to be used directly.
"""

from core.analyzer import models as _analyzer_models
from core.builder import models as _builder_models
from core.channels import models as _channels_models
from core.common.models import Base
from core.connectors import models as _connectors_models
from core.db_gateway import models as _db_gateway_models
from core.engine import models as _engine_models
from core.engine import testing_tables as _engine_testing_tables
from core.llm_gateway import models as _llm_gateway_models
from core.notifications import models as _notifications_models
from core.observability import models as _observability_models
from core.policy import models as _policy_models
from core.practice import models as _practice_models
from core.triggers import models as _triggers_models
from core.workflows import models as _workflows_models

__all__ = ["Base"]

_ = (
    _analyzer_models,
    _builder_models,
    _channels_models,
    _connectors_models,
    _db_gateway_models,
    _engine_models,
    _engine_testing_tables,
    _llm_gateway_models,
    _notifications_models,
    _observability_models,
    _policy_models,
    _practice_models,
    _triggers_models,
    _workflows_models,
)
