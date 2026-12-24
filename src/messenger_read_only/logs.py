"""Emit sanitized, single-line service events in the configured operator time convention."""

import json
import time
from contextvars import ContextVar

# Service tasks inherit the threshold. Independent CLI invocations default to INFO.
debug_enabled = ContextVar("debug_enabled", default=False)


def debug(component: str, event: str, **fields: str | int) -> None:
    """Emit a diagnostic only inside a DEBUG service context.

    :param component: Internal module name.
    :param event: Fixed operation or outcome.
    :param fields: Validated IDs, exception classes, fixed labels or numeric metrics only.
    """
    if debug_enabled.get():
        _emit("DEBUG",component,event,fields)


def log(component: str, event: str, **fields: str | int) -> None:
    """Write one JSON record for journald with Moscow local time and bounded metadata.

    :param component: Internal module name.
    :param event: Fixed event classification.
    :param fields: Operator-assigned IDs, integer counts or predefined states only.
    """
    _emit("INFO",component,event,fields)


def _emit(level: str, component: str, event: str, fields: dict[str, str | int]) -> None:
    """Flush one JSON line to service stdout.

    :param level: Fixed application severity.
    :param component: Internal module name.
    :param event: Fixed event classification.
    :param fields: Sanitized metadata supplied by the caller.
    """
    from .config import stamp

    print(json.dumps(dict(timestamp=stamp(time.time()),timezone="Europe/Moscow",level=level,service="messenger-read-only",component=component,event=event,**fields),ensure_ascii=False),flush=True)
