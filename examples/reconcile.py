"""Reference projection for authenticated, schema-validated aggregator callbacks.

The caller deduplicates event IDs and locks the post across both endpoints in a
single durable transaction. Store the returned winner or its equivalent rank
and tombstone. Never reuse a post key for a different account or source.
"""

from datetime import datetime


def identity(event: dict) -> tuple[str,str,str]:
    """Return a post key, keeping all three opaque strings intact.

    :param event: Validated live event or history snapshot.
    :returns: Account, source and post, in that order.
    """
    return event["account_id"],event["source_id"],event["post_id"]


def rank(event: dict) -> tuple:
    """Return a deterministic comparison key for observations of one post.

    :param event: Envelope from either endpoint, including legacy envelopes.
    :returns: A tuple ordered from least to most significant observation by
        ordinary lexicographic comparison. Larger wins.
    :raises ValueError: A supplied revision time is malformed.
    """
    kind = event["kind"]
    payload = event["payload"] or {}
    edited = event.get("message_edited_at",payload.get("edit_date"))
    created = event.get("message_created_at",payload.get("date"))
    revision = edited or created
    instant = datetime.strptime(revision,"%d.%m.%Y %H:%M:%S") if revision else datetime.min
    priority = {"post.snapshot":0,"post.created":1,"post.edited":2,"post.deleted":3}
    return (kind=="post.deleted",kind=="post.edited" or bool(edited),instant,
            priority[kind],event.get("source_sequence",0),event["event_id"])


def reconcile(current: dict | None, incoming: dict) -> dict:
    """Select one projection without modifying either envelope or performing I/O.

    :param current: Stored winner including any deletion marker, or None for an unseen post.
    :param incoming: Incoming live or backfill envelope after authentication and validation.
    :returns: The higher-ranked envelope, retaining the existing copy on duplicate ID.
    :raises ValueError: Observations belong to different posts.
    """
    if current is None:
        return incoming
    if identity(current) != identity(incoming):
        raise ValueError("different post identities")
    if current["event_id"] == incoming["event_id"]:
        return current
    return incoming if rank(incoming) > rank(current) else current
