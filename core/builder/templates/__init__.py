"""The v1 template library (R3): one module per template, each exposing a module-level instance
that satisfies `core.builder.base.Template`. `TEMPLATES` is the fixed registration order used as
the R4 tie-break ("ties break by template priority"): earlier entries have a higher priority.
"""

from __future__ import annotations

from core.builder.base import Template
from core.builder.templates.anomaly_watch import TEMPLATE as anomaly_watch
from core.builder.templates.daily_summary import TEMPLATE as daily_summary
from core.builder.templates.entity_list_tool import TEMPLATE as entity_list_tool
from core.builder.templates.entity_lookup_tool import TEMPLATE as entity_lookup_tool
from core.builder.templates.entity_search_tool import TEMPLATE as entity_search_tool
from core.builder.templates.new_records_digest import TEMPLATE as new_records_digest
from core.builder.templates.recent_changes_workflow import TEMPLATE as recent_changes_workflow
from core.builder.templates.rule_violation_watch import TEMPLATE as rule_violation_watch
from core.builder.templates.status_update_tool import TEMPLATE as status_update_tool
from core.builder.templates.stuck_status_followup import TEMPLATE as stuck_status_followup

TEMPLATES: list[Template] = [
    daily_summary,
    stuck_status_followup,
    new_records_digest,
    anomaly_watch,
    rule_violation_watch,
    entity_lookup_tool,
    entity_list_tool,
    entity_search_tool,
    status_update_tool,
    recent_changes_workflow,
]

__all__ = ["TEMPLATES"]
