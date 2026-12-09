"""Event types the core sends to consumers (docs/reference/contracts/completion-event.md).

Kept free of imports so the registration parser (enc0re.extensions) can
validate a consumer's `events` list without loading the database layer.
"""

CLAIM_COMPLETED = "claim.completed"
CLAIM_CREATED = "claim.created"
CLAIM_CANCELED = "claim.canceled"
CLAIM_EXPIRED = "claim.expired"
CLAIM_RENEWED = "claim.renewed"
TOOL_RELEASED = "tool.released"
FORUM_TOPIC_PUBLISHED = "forum.topic_published"
REQUEST_OPENED = "request.opened"

# Event type -> (payload version, consumer contract version that introduced it).
EVENT_TYPES: dict[str, tuple[int, str]] = {
    CLAIM_COMPLETED: (1, "1.0"),
    CLAIM_CREATED: (1, "1.0"),
    CLAIM_CANCELED: (1, "1.0"),
    CLAIM_EXPIRED: (1, "1.0"),
    CLAIM_RENEWED: (1, "1.0"),
    TOOL_RELEASED: (1, "1.0"),
    FORUM_TOPIC_PUBLISHED: (1, "1.0"),
    REQUEST_OPENED: (1, "1.0"),
}

# What a consumer receives when its registration names no `events`.
DEFAULT_EVENTS: tuple[str, ...] = (CLAIM_COMPLETED,)
