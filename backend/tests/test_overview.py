from datetime import UTC, datetime, timedelta

from enc0re.models import Claim, ReleaseSource, Sighting, TrackerRequest
from enc0re.variants import current_profile
from tests.conftest import login, make_user

OVERVIEW = "/api/settings/overview/review-queues"


def test_review_queues_require_manager_and_report_empty_queues(client, db):
    make_user(db, "member")
    make_user(db, "manager", role="manager")

    assert client.get(OVERVIEW).status_code == 401
    login(client, "member")
    assert client.get(OVERVIEW).status_code == 403
    client.cookies.clear()
    login(client, "manager")
    assert client.get(OVERVIEW).json() == dict.fromkeys(
        ("sightings", "requests", "claims"), {"count": 0, "oldest_at": None}
    )


def test_review_queues_count_actionable_rows_and_report_oldest(client, db):
    manager = make_user(db, "manager", role="manager")
    source = ReleaseSource(name="tracker", label="Tracker", token_hash="a" * 64)
    db.add(source)
    db.flush()
    oldest = datetime(2026, 11, 1, tzinfo=UTC)
    newer = oldest + timedelta(days=3)
    excluded = oldest - timedelta(days=3)
    for number, (status, seen_at) in enumerate(
        [("unresolved", newer), ("unresolved", oldest), ("pending", excluded)]
    ):
        db.add(
            Sighting(
                source_id=source.id,
                source_item_id=str(number),
                raw_name=f"Sighting {number}",
                published_at=seen_at,
                ingested_at=seen_at,
                match_status=status,
            )
        )
        db.add(
            TrackerRequest(
                source_id=source.id,
                source_item_id=str(number),
                name=f"Request {number}",
                requested_at=seen_at,
                ingested_at=seen_at,
                status="open",
                match_status="unresolved",
                withdrawn_at=oldest if status == "pending" else None,
            )
        )

    valid_key = sorted(current_profile(db).keys)[0]
    for number, (variant, state, created_at) in enumerate(
        [
            ("res=obsolete", "active", newer),
            ("res=obsolete", "active", oldest),
            ("res=obsolete", "canceled", excluded),
            (valid_key, "active", excluded),
        ],
        start=1,
    ):
        db.add(
            Claim(
                member_id=manager.id,
                media_type="movie",
                tmdb_id=number,
                title_snapshot=f"Movie {number}",
                variant_key=variant,
                state=state,
                created_at=created_at,
            )
        )
    db.commit()

    login(client, "manager")
    response = client.get(OVERVIEW)
    assert response.status_code == 200
    for summary in response.json().values():
        assert summary["count"] == 2
        assert datetime.fromisoformat(summary["oldest_at"]) == oldest
