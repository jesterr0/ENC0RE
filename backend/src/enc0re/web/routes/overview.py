"""Queue counts and ages for the manager overview."""

from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from enc0re.models import Claim, Sighting
from enc0re.tracker_requests import request_review_summary
from enc0re.variants import review_items
from enc0re.web.deps import Db, Manager

router = APIRouter(prefix="/settings/overview", tags=["overview"])


class QueueSummary(BaseModel):
    count: int
    oldest_at: datetime | None


class ReviewQueues(BaseModel):
    sightings: QueueSummary
    requests: QueueSummary
    claims: QueueSummary


@router.get("/review-queues", response_model=ReviewQueues)
def review_queues(db: Db, _manager: Manager) -> ReviewQueues:
    sighting_count, oldest_sighting = db.execute(
        select(func.count(), func.min(Sighting.ingested_at)).where(
            Sighting.match_status == "unresolved"
        )
    ).one()
    request_count, oldest_request = request_review_summary(db)
    claim_ids = [item.claim_id for item in review_items(db)]
    oldest_claim = (
        db.scalar(select(func.min(Claim.created_at)).where(Claim.id.in_(claim_ids)))
        if claim_ids
        else None
    )
    return ReviewQueues(
        sightings=QueueSummary(count=sighting_count, oldest_at=oldest_sighting),
        requests=QueueSummary(count=request_count, oldest_at=oldest_request),
        claims=QueueSummary(count=len(claim_ids), oldest_at=oldest_claim),
    )
