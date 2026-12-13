"""Emit sanitized, single-line service events in the configured operator time convention."""

import json
import time


def log(component: str, event: str, **fields: str | int) -> None:
    """Write one JSON record for journald with Moscow local time and bounded metadata.

    :param component: Internal module name.
    :param event: Fixed event classification.
    :param fields: Operator-assigned IDs, integer counts or predefined states only.
    """
    from .config import stamp

    print(json.dumps(dict(timestamp=stamp(time.time()),timezone="Europe/Moscow",level="INFO",service="messenger-read-only",component=component,event=event,**fields),ensure_ascii=False),flush=True)
