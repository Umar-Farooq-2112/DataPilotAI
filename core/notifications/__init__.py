"""The NotificationChannel interface; email, webhook and in-app notifications.

Importing this package registers the three channel implementations (`email.py`, `webhook.py`,
`inapp.py`, each calling `register_channel` at import time) and subscribes this module's two
system-event handlers (R8) to `core.common.events` — `approval.created` (published by
`core.policy.approvals`) and `run.failed` (published by `core.engine.materialize`) each become an
in-app notification.
"""

from core.common import events as _events
from core.notifications import email as _email  # noqa: F401 - registers the "email" channel
from core.notifications import inapp as _inapp  # noqa: F401 - registers the "in_app" channel
from core.notifications import service as _service
from core.notifications import webhook as _webhook  # noqa: F401 - registers the "webhook" channel

_events.subscribe("approval.created", _service.handle_approval_created)
_events.subscribe("run.failed", _service.handle_run_failed)
