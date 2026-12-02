"""All ORM models. Import from here so Alembic sees the full metadata."""

from claims.models.catalog import (
    MEDIA_TYPES,
    CatalogGenre,
    CatalogSeason,
    CatalogSyncState,
    CatalogTitle,
    CatalogTitleGenre,
)
from claims.models.events import DELIVERY_STATUSES, Consumer, OutboxDelivery, OutboxEvent
from claims.models.links import LINK_KINDS, AccessLink
from claims.models.settings import InstanceSetting, VariantProfile
from claims.models.sources import MATCH_STATUSES, ReleaseSource, Sighting
from claims.models.theming import Theme
from claims.models.users import ROLES, User, UserSession
from claims.models.work import (
    CLAIM_EVENT_KINDS,
    CLAIM_STATES,
    Claim,
    ClaimEvent,
    HiddenSuggestion,
    Release,
)

__all__ = [
    "LINK_KINDS",
    "DELIVERY_STATUSES",
    "Consumer",
    "OutboxDelivery",
    "OutboxEvent",
    "MATCH_STATUSES",
    "AccessLink",
    "CLAIM_EVENT_KINDS",
    "CLAIM_STATES",
    "MEDIA_TYPES",
    "ROLES",
    "CatalogGenre",
    "CatalogSeason",
    "CatalogSyncState",
    "CatalogTitle",
    "CatalogTitleGenre",
    "Claim",
    "ClaimEvent",
    "HiddenSuggestion",
    "InstanceSetting",
    "Release",
    "ReleaseSource",
    "Sighting",
    "Theme",
    "User",
    "VariantProfile",
    "UserSession",
]
