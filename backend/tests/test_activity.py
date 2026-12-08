"""Manager activity log (docs/scope/activity-log.md)."""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select, update

from enc0re import activity
from enc0re.models import ActivityEntry, User
from enc0re.web.deps import require_admin, require_manager
from tests.conftest import login, make_user
from tests.test_api_tokens import MOVIE, catalog  # noqa: F401
from tests.test_tools import switch
from tests.test_variants import RES_DR

SRC = Path(activity.__file__).parent


@pytest.fixture
def boss(client, db, catalog):  # noqa: F811
    make_user(db, "boss", role="admin")
    make_user(db, "ann")
    login(client, "boss")
    return client


def entries(db, action: str | None = None) -> list[ActivityEntry]:
    db.expire_all()
    stmt = select(ActivityEntry).order_by(ActivityEntry.id)
    if action is not None:
        stmt = stmt.where(ActivityEntry.action == action)
    return list(db.scalars(stmt))


def one(db, action: str) -> ActivityEntry:
    found = entries(db, action)
    assert len(found) == 1, [e.action for e in entries(db)]
    return found[0]


def user_id(db, name: str) -> int:
    return db.scalar(select(User.id).where(User.username == name))


# ---------------------------------------------------------------- coverage

# Manager routes that change nothing, so log nothing.
READ_ONLY = {
    ("POST", "/api/variant-profile/preview"),
    ("POST", "/api/variant-profile/try"),
    ("POST", "/api/tools/preview"),
}


def _needs_staff(route: APIRoute) -> bool:
    stack = list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        if dep.call in (require_admin, require_manager):
            return True
        stack.extend(dep.dependencies)
    return False


def _route_source(route: APIRoute) -> str:
    import inspect

    return inspect.getsource(route.endpoint)


def test_every_staff_write_route_records_an_action(client):
    """A new staff route must log something (or be listed as read-only above)."""
    missing = []
    for route in client.app.routes:
        if not isinstance(route, APIRoute) or not _needs_staff(route):
            continue
        for method in route.methods - {"GET", "HEAD"}:
            if (method, route.path) in READ_ONLY:
                continue
            if "activity." not in _route_source(route):
                missing.append(f"{method} {route.path}")
    assert missing == []


def test_every_action_is_used_and_every_used_action_is_listed():
    source = "\n".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*.py"))
    used = set(
        re.findall(
            r'"((?:settings|member|label|claim|sighting|delivery|source|block|'
            r'contribution|tool|forum|request)\.[a-z_]+)"',
            source,
        )
    )
    # Keys only appear in ACTIONS itself or as text in a call; compare both ways.
    calls = set(
        re.findall(r'activity\.(?:record|watch_settings)\([^)]*?"([a-z_]+\.[a-z_]+)"', source, re.S)
    )
    listed = set(activity.ACTIONS)
    assert calls <= listed, calls - listed
    # Every listed action is written somewhere (some are picked by a conditional).
    assert listed <= used
    for action in activity.ACTIONS.values():
        assert action.area in activity.AREAS


# ---------------------------------------------------------------- settings


def test_group_settings_record_before_and_after(boss, db):
    r = boss.patch("/api/group", json={"name": "Encoders", "active_limit": 3})
    assert r.status_code == 200, r.text
    e = one(db, "settings.group")
    assert e.actor_name == "boss" and e.target_type == "site"
    assert e.details["changes"]["group.name"][1] == "Encoders"
    assert e.details["changes"]["claims.active_limit"] == [None, 3]
    # Saving the same values again changes nothing, so logs nothing.
    boss.patch("/api/group", json={"name": "Encoders", "active_limit": 3})
    assert len(entries(db, "settings.group")) == 1


def test_long_text_is_logged_without_the_text(boss, db):
    r = boss.patch("/api/theming", json={"site_css": "body { color: red; }"})
    assert r.status_code == 200, r.text
    e = one(db, "settings.theming")
    assert e.details["changes"] == {"branding.site_css": None}
    assert "red" not in str(e.details)


def test_variant_profile_and_catalog_refresh(boss, db):
    r = boss.put("/api/variant-profile", json=RES_DR)
    assert r.status_code == 200, r.text
    e = one(db, "settings.variant_profile")
    assert e.target_label == f"version {r.json()['version']}"
    assert boss.post("/api/catalog/refresh").status_code == 202
    one(db, "settings.catalog_refresh")


# ---------------------------------------------------------------- members


def test_member_changes(boss, db):
    ann = user_id(db, "ann")
    assert boss.patch(f"/api/members/{ann}", json={"role": "manager"}).status_code == 200
    e = one(db, "member.role_changed")
    assert (e.target_type, e.target_id, e.target_label) == ("member", ann, "ann")
    assert e.details["changes"] == {"role": ["member", "manager"]}

    assert boss.patch(f"/api/members/{ann}", json={"is_active": False}).status_code == 200
    one(db, "member.deactivated")
    assert boss.patch(f"/api/members/{ann}", json={"is_active": True}).status_code == 200
    one(db, "member.reactivated")

    r = boss.post("/api/invites", json={"role": "member", "days": 3, "note": "for cam"})
    assert r.status_code == 201
    e = one(db, "member.invited")
    assert e.target_label == "for cam" and e.details == {"role": "member", "days": 3}
    assert boss.post(f"/api/invites/{e.target_id}/revoke").status_code == 204
    one(db, "member.invite_revoked")

    r = boss.post(f"/api/members/{ann}/password-reset", json={"hours": 24})
    assert r.status_code == 201
    token_path = r.json()["path"]
    e = one(db, "member.reset_link")
    assert token_path.rsplit("/", 1)[1] not in str(e.details)


def test_refused_action_logs_nothing(boss, db):
    boss_id = user_id(db, "boss")
    r = boss.patch(f"/api/members/{boss_id}", json={"role": "member"})
    assert r.status_code == 409  # the last Admin
    assert entries(db) == []


def test_member_token_revoked_and_labels(boss, db):
    ann = user_id(db, "ann")
    switch(boss, "ann")
    token_id = boss.post("/api/account/tokens", json={"name": "uploader"}).json()["id"]
    # Members' own actions are not logged.
    assert entries(db) == []
    switch(boss, "boss")
    assert boss.delete(f"/api/members/{ann}/tokens/{token_id}").status_code == 204
    e = one(db, "member.token_revoked")
    assert e.details == {"token": "uploader"}

    label = boss.post("/api/labels", json={"name": "Encoder", "color": "#336699"}).json()
    one(db, "label.created")
    assert (
        boss.put(f"/api/members/{ann}/labels", json={"label_ids": [label["id"]]}).status_code == 200
    )
    assert one(db, "member.labels_set").details["changes"] == {"labels": [[], ["Encoder"]]}
    boss.patch(f"/api/labels/{label['id']}", json={"min_points": 2.5})
    assert one(db, "label.edited").details["changes"] == {"min_points": [None, 2.5]}
    boss.delete(f"/api/labels/{label['id']}")
    assert one(db, "label.deleted").target_label == "Encoder"


# ---------------------------------------------------------------- claims


def test_claim_actions(boss, db):
    boss.patch("/api/group", json={"lifetime_days": 10})
    switch(boss, "ann")
    own = boss.post("/api/claims", json=MOVIE).json()["id"]
    assert boss.post(f"/api/claims/{own}/cancel", json={}).status_code == 200
    cid = boss.post("/api/claims", json=MOVIE).json()["id"]
    switch(boss, "boss")
    assert entries(db, "claim.canceled") == []  # ann cancelled her own

    r = boss.post(f"/api/claims/{cid}/extend", json={"days": 3, "reason": "Travelling"})
    assert r.status_code == 200, r.text
    e = one(db, "claim.extended")
    assert (e.target_type, e.target_id, e.target_label) == ("claim", cid, "The Movie")
    assert e.details == {"days": 3, "reason": "Travelling", "owner": "ann", "variant": "res=1080p"}

    r = boss.post(f"/api/claims/{cid}/complete", json={"reason": "Seen elsewhere"})
    assert r.status_code == 200, r.text
    assert one(db, "claim.completed").details["reason"] == "Seen elsewhere"

    switch(boss, "ann")
    other = boss.post("/api/claims", json=MOVIE | {"variant_key": "res=2160p"}).json()["id"]
    switch(boss, "boss")
    assert boss.post(f"/api/claims/{other}/cancel", json={"reason": "Dupe"}).status_code == 200
    assert one(db, "claim.canceled").details["reason"] == "Dupe"


# ---------------------------------------------------------------- sources and blocks


def test_sources_never_log_the_token(boss, db):
    r = boss.post("/api/sources", json={"name": "tracker", "label": "Tracker", "mode": "review"})
    assert r.status_code == 201
    created = r.json()
    one(db, "source.created")
    r = boss.patch(f"/api/sources/{created['id']}", json={"mode": "trusted"})
    assert one(db, "source.edited").details["changes"] == {"mode": ["review", "trusted"]}
    new = boss.post(f"/api/sources/{created['id']}/rotate-token").json()["token"]
    one(db, "source.token_rotated")
    text = str([e.details for e in entries(db)])
    assert created["token"] not in text and new not in text


def test_blocks(boss, db):
    body = {"media_type": "tv", "tmdb_id": 100, "season_number": 2, "reason": "No source."}
    assert boss.put("/api/blocks", json=body).status_code == 200
    e = one(db, "block.set")
    assert (e.target_type, e.target_id, e.target_label) == ("tv", 100, "The Show season 2")
    boss.put("/api/blocks", json=body)  # same reason: nothing changed
    assert entries(db, "block.edited") == []
    block_id = boss.put("/api/blocks", json=body | {"reason": "Asked to wait."}).json()["block"][
        "id"
    ]
    assert one(db, "block.edited").details["changes"] == {
        "reason": ["No source.", "Asked to wait."]
    }
    assert boss.delete(f"/api/blocks/{block_id}").status_code == 204
    one(db, "block.removed")
    # A refused block (unknown title) logs nothing.
    assert boss.put("/api/blocks", json=body | {"tmdb_id": 999}).status_code == 404
    assert len(entries(db)) == 3


# ---------------------------------------------------------------- modules


def test_contribution_adjustment(boss, db):
    boss.patch("/api/contribution/settings", json={"enabled": True})
    assert one(db, "settings.contribution").details["changes"] == {
        "contribution.enabled": [False, True]
    }
    ann = user_id(db, "ann")
    r = boss.post(
        f"/api/contribution/members/{ann}/adjustments", json={"points": 5, "reason": "Carried over"}
    )
    assert r.status_code == 200, r.text
    e = one(db, "contribution.adjusted")
    assert e.target_label == "ann" and e.details == {"points": 5, "reason": "Carried over"}


def test_tools(boss, db):
    boss.patch("/api/tools/settings", json={"enabled": True})
    one(db, "settings.tools")
    tool = boss.post("/api/tools", json={"name": "Helper", "description": "Does things."}).json()
    one(db, "tool.created")
    boss.patch(f"/api/tools/{tool['id']}", json={"description": "Does more things."})
    assert one(db, "tool.edited").details["changes"] == {"description": None}
    r = boss.post(f"/api/tools/{tool['id']}/releases", json={"version": "1.0", "changelog": "x"})
    assert r.status_code == 201, r.text
    assert one(db, "tool.release_published").target_label == "Helper 1.0"


def test_forum_moderation_is_logged_but_own_posts_are_not(boss, db):
    boss.patch("/api/forum/settings", json={"enabled": True})
    boss.post("/api/forum/categories", json={"name": "General"})
    one(db, "forum.category_created")
    switch(boss, "ann")
    created = boss.post(
        "/api/forum/categories/general/topics", json={"title": "Hi", "body": "First."}
    ).json()
    boss.patch(f"/api/forum/posts/{created['post_id']}", json={"body": "First!"})
    post = boss.post(f"/api/forum/topics/{created['id']}/posts", json={"body": "More."}).json()
    before = len(entries(db))  # ann's own edit logs nothing
    switch(boss, "boss")
    assert len(entries(db)) == before
    r = boss.patch(f"/api/forum/topics/{created['id']}", json={"pinned": True})
    assert r.status_code == 200, r.text
    assert one(db, "forum.topic_moderated").details["changes"] == {"pinned": [False, True]}
    assert boss.post(f"/api/forum/posts/{post['id']}/remove").status_code == 200
    assert one(db, "forum.post_removed").target_label == "Hi"
    boss.post(f"/api/forum/posts/{post['id']}/restore")
    one(db, "forum.post_restored")


# ---------------------------------------------------------------- reading


def test_only_managers_read_the_log(client, db, boss):
    switch(boss, "ann")
    assert client.get("/api/activity").status_code == 403
    client.cookies.clear()
    assert client.get("/api/activity").status_code == 401


def test_the_log_is_read_only(client):
    for route in client.app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api/activity"):
            assert route.methods == {"GET"}


def test_list_filters_and_paging(boss, db):
    ann = user_id(db, "ann")
    boss.patch(f"/api/members/{ann}", json={"role": "admin"})
    boss.patch("/api/group", json={"name": "Encoders"})
    switch(boss, "ann")
    boss.patch("/api/group", json={"name": "Encoders 2"})
    switch(boss, "boss")

    page = boss.get("/api/activity").json()
    assert page["total"] == 3
    first = page["items"][0]  # newest first
    assert first["action"] == "settings.group" and first["actor_name"] == "ann"
    assert first["sentence"] == "changed the group settings" and first["area"] == "settings"
    assert {a["username"] for a in page["actors"]} == {"ann", "boss"}
    assert "members" in {a["key"] for a in page["areas"]}

    assert boss.get("/api/activity", params={"area": "members"}).json()["total"] == 1
    assert boss.get("/api/activity", params={"actor": ann}).json()["total"] == 1
    r = boss.get("/api/activity", params={"target": f"member:{ann}"}).json()
    assert [i["action"] for i in r["items"]] == ["member.role_changed"]
    assert r["target_label"] == "ann"
    # The name shows even when other filters leave no entries.
    r = boss.get("/api/activity", params={"target": f"member:{ann}", "area": "tools"}).json()
    assert r["total"] == 0 and r["target_label"] == "ann"
    assert page["target_label"] is None
    today = datetime.now(UTC).date()
    assert boss.get("/api/activity", params={"from": str(today)}).json()["total"] == 3
    tomorrow = today + timedelta(days=1)
    assert boss.get("/api/activity", params={"from": str(tomorrow)}).json()["total"] == 0
    assert (
        boss.get("/api/activity", params={"to": str(today - timedelta(days=1))}).json()["total"]
        == 0
    )
    assert boss.get("/api/activity", params={"area": "nope"}).status_code == 422
    assert boss.get("/api/activity", params={"target": "nope:1"}).status_code == 422


def test_paging_and_a_deleted_actor_keeps_its_name(boss, db):
    ann = db.get(User, user_id(db, "ann"))
    for _ in range(activity.PAGE_SIZE + 2):
        activity.record(db, ann, "settings.catalog_refresh")
    db.commit()
    db.execute(update(ActivityEntry).values(actor_id=None))  # as ON DELETE SET NULL does
    db.commit()
    page2 = boss.get("/api/activity", params={"page": 2}).json()
    assert page2["total"] == activity.PAGE_SIZE + 2 and len(page2["items"]) == 2
    assert page2["items"][0]["actor_id"] is None and page2["items"][0]["actor_name"] == "ann"


def test_record_refuses_unknown_actions(db):
    user = make_user(db, "boss", role="manager")
    with pytest.raises(KeyError):
        activity.record(db, user, "nope.nothing")
    with pytest.raises(KeyError):
        activity.record(db, user, "settings.group", ("planet", 1, "Mars"))
