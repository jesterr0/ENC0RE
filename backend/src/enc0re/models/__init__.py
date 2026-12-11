"""All ORM models. Import from here so Alembic sees the full metadata."""

from enc0re.models.activity import ActivityEntry
from enc0re.models.catalog import (
    MEDIA_TYPES,
    CatalogEpisodeGroupPart,
    CatalogGenre,
    CatalogSeason,
    CatalogSyncState,
    CatalogTitle,
    CatalogTitleGenre,
)
from enc0re.models.checklists import Checklist, ChecklistItem, ChecklistMember
from enc0re.models.contribution import (
    ENTRY_KINDS,
    STANDINGS,
    ContributionEntry,
    ContributionStanding,
)
from enc0re.models.events import (
    DELIVERY_STATUSES,
    Consumer,
    ConsumerSubscription,
    OutboxDelivery,
    OutboxEvent,
)
from enc0re.models.forum import (
    FORUM_AUDIENCES,
    TOPIC_STATES,
    ForumCategory,
    ForumNewsDismissal,
    ForumPost,
    ForumRead,
    ForumReadMark,
    ForumTopic,
)
from enc0re.models.inbox import InboxNotice
from enc0re.models.labels import MemberLabel, MemberLabelAssignment
from enc0re.models.links import LINK_KINDS, AccessLink
from enc0re.models.logs import LogEntry
from enc0re.models.requests import REQUEST_MATCH_STATUSES, REQUEST_STATUSES, TrackerRequest
from enc0re.models.settings import CustomQualifierValue, InstanceSetting, VariantProfile
from enc0re.models.sources import MATCH_STATUSES, SOURCE_MODES, ReleaseSource, Sighting
from enc0re.models.suggestion_removals import SuggestionRemovalRequest
from enc0re.models.theming import Theme
from enc0re.models.tools import Tool, ToolAck, ToolRelease
from enc0re.models.users import (
    ROLES,
    ApiToken,
    LoginChallenge,
    RecoveryCode,
    User,
    UserSession,
)
from enc0re.models.work import (
    CLAIM_EVENT_KINDS,
    CLAIM_STATES,
    Claim,
    ClaimEvent,
    HiddenSuggestion,
    Release,
    TitleBlock,
)
from enc0re.models.worker import ExtensionStatus, WorkerStatus

__all__ = [
    "ActivityEntry",
    "ENTRY_KINDS",
    "STANDINGS",
    "ContributionEntry",
    "ContributionStanding",
    "CustomQualifierValue",
    "LINK_KINDS",
    "MemberLabel",
    "MemberLabelAssignment",
    "DELIVERY_STATUSES",
    "Consumer",
    "ConsumerSubscription",
    "OutboxDelivery",
    "OutboxEvent",
    "MATCH_STATUSES",
    "REQUEST_MATCH_STATUSES",
    "REQUEST_STATUSES",
    "SOURCE_MODES",
    "AccessLink",
    "ApiToken",
    "CLAIM_EVENT_KINDS",
    "CLAIM_STATES",
    "MEDIA_TYPES",
    "ROLES",
    "CatalogEpisodeGroupPart",
    "CatalogGenre",
    "CatalogSeason",
    "CatalogSyncState",
    "CatalogTitle",
    "CatalogTitleGenre",
    "Checklist",
    "ChecklistItem",
    "ChecklistMember",
    "Claim",
    "ClaimEvent",
    "HiddenSuggestion",
    "InboxNotice",
    "SuggestionRemovalRequest",
    "TitleBlock",
    "FORUM_AUDIENCES",
    "TOPIC_STATES",
    "ForumCategory",
    "ForumNewsDismissal",
    "ForumPost",
    "ForumRead",
    "ForumReadMark",
    "ForumTopic",
    "InstanceSetting",
    "LoginChallenge",
    "RecoveryCode",
    "Release",
    "ReleaseSource",
    "Sighting",
    "Theme",
    "Tool",
    "ToolAck",
    "ToolRelease",
    "TrackerRequest",
    "User",
    "VariantProfile",
    "UserSession",
    "ExtensionStatus",
    "LogEntry",
    "WorkerStatus",
]
