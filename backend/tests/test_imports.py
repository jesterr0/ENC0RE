"""`enc0re import-members` and `enc0re import-contribution` (enc0re.imports)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from enc0re import cli
from enc0re.auth.passwords import verify_password
from enc0re.models import ActivityEntry, ContributionEntry, User
from enc0re.settings import set_setting
from tests.conftest import login, make_user

NOW = datetime.now(UTC)


def run(tmp_path, command, text, *extra):
    path = tmp_path / "in.csv"
    path.write_text(text, encoding="utf-8")
    return cli.main([command, str(path), *extra])


def users(db):
    db.expire_all()
    return {u.username: u for u in db.scalars(select(User))}


# ---------------------------------------------------------------- members


def test_import_members_creates_accounts_nobody_can_sign_in_to(db, tmp_path, capsys):
    make_user(db, "Existing")
    text = (
        "username,email,role,joined_at\n"
        "ann,ann@example.org,member,2024-03-01\n"
        "boss,,manager,2023-01-02T10:00:00\n"
        "existing,,,\n"
    )
    assert run(tmp_path, "import-members", text) == 0
    out = capsys.readouterr().out
    assert "created 2 account(s): ann, boss" in out and "already exist: Existing" in out
    found = users(db)
    assert found["ann"].email == "ann@example.org" and found["ann"].role == "member"
    assert found["ann"].created_at == datetime(2024, 3, 1, tzinfo=UTC)
    assert found["boss"].role == "manager"
    assert found["boss"].created_at == datetime(2023, 1, 2, 10, tzinfo=UTC)
    for name in ("ann", "boss"):
        assert not verify_password(found[name].password_hash, "")
    actions = db.scalars(select(ActivityEntry.action)).all()
    assert actions.count("member.imported") == 2

    # Run again: nothing new.
    assert run(tmp_path, "import-members", text) == 0
    assert "created 0 account(s)" in capsys.readouterr().out


def test_import_members_checks_the_whole_file_first(db, tmp_path, capsys):
    text = "username,email,role\nok,,member\nx,,member\nbad,not-an-email,admin\nOK,,member\n"
    assert run(tmp_path, "import-members", text) == 1
    err = capsys.readouterr().err
    assert "line 3: username 'x'" in err
    assert "line 4: 'not-an-email' is not an email address" in err
    assert "line 4: role must be member or manager" in err
    assert "line 5: username 'OK' is listed twice" in err
    assert "nothing imported" in err
    assert users(db) == {}


def test_import_members_dry_run_changes_nothing(db, tmp_path, capsys):
    assert run(tmp_path, "import-members", "username\nann\n", "--dry-run") == 0
    assert "would create 1 account(s): ann" in capsys.readouterr().out
    assert users(db) == {}


def test_import_members_rejects_unknown_columns(db, tmp_path, capsys):
    assert run(tmp_path, "import-members", "username,password\nann,x\n") == 1
    assert "unknown column(s) password" in capsys.readouterr().err


# ---------------------------------------------------------------- contribution


@pytest.fixture
def ann(db):
    user = make_user(db, "ann")
    set_setting(db, "contribution.enabled", True)
    db.commit()
    return user


def entries(db, member):
    db.expire_all()
    return db.scalars(
        select(ContributionEntry)
        .where(ContributionEntry.member_id == member.id)
        .order_by(ContributionEntry.earned_at)
    ).all()


def test_import_contribution_keeps_each_date(db, ann, tmp_path, capsys):
    recent = (NOW - timedelta(days=3)).date().isoformat()
    text = (
        "member,points,earned_at,reason\n"
        f"ANN,4,{recent},Movie (2020)\n"
        "ann,1552,2020-01-01,All-time points from the old site\n"
    )
    assert run(tmp_path, "import-contribution", text) == 0
    out = capsys.readouterr().out
    assert "ann: added 2 entries, 4 active and 1556 all-time" in out
    assert "(now 4 active, 1556 all-time)" in out
    rows = entries(db, ann)
    assert [(r.kind, r.points, r.reason, r.actor_id) for r in rows] == [
        ("adjustment", Decimal("1552.00"), "All-time points from the old site", None),
        ("adjustment", Decimal("4.00"), "Movie (2020)", None),
    ]
    assert rows[0].earned_at == datetime(2020, 1, 1, tzinfo=UTC)
    assert db.scalars(select(ActivityEntry.action)).all() == ["contribution.imported"]

    # The same file again adds nothing.
    assert run(tmp_path, "import-contribution", text) == 0
    out = capsys.readouterr().out
    assert "skipped 2 entries imported before" in out and "nothing to add" in out
    assert len(entries(db, ann)) == 2


def test_import_contribution_counts_on_the_members_page(db, ann, client, tmp_path):
    make_user(db, "boss", role="manager")
    recent = (NOW - timedelta(days=3)).date().isoformat()
    text = f"member,points,earned_at,reason\nann,4,{recent},a\nann,100,2020-01-01,b\n"
    assert run(tmp_path, "import-contribution", text) == 0
    login(client, "boss")
    summary = client.get(f"/api/contribution/members/{ann.id}").json()["summary"]
    assert (summary["active_points"], summary["all_time_points"]) == (4, 104)


def test_import_contribution_checks_the_whole_file_first(db, ann, tmp_path, capsys):
    future = (NOW + timedelta(days=2)).date().isoformat()
    text = (
        "member,points,earned_at,reason\n"
        "ann,0,2020-01-01,x\n"
        f"ann,2,{future},x\n"
        "ann,2,soon,x\n"
        "ann,2,2020-01-01,\n"
        "ann,200000,2020-01-01,x\n"
    )
    assert run(tmp_path, "import-contribution", text) == 1
    err = capsys.readouterr().err
    assert "line 2: points '0'" in err
    assert "line 3: earned_at is in the future" in err
    assert "line 4: earned_at 'soon' is not a date" in err
    assert "line 5: reason must be" in err
    assert "line 6: points '200000'" in err
    assert entries(db, ann) == []


def test_import_contribution_names_unknown_members(db, ann, tmp_path, capsys):
    text = "member,points,earned_at,reason\nann,1,2020-01-01,x\nnobody,1,2020-01-01,x\n"
    assert run(tmp_path, "import-contribution", text) == 1
    assert "line 3: no member 'nobody'" in capsys.readouterr().err
    assert entries(db, ann) == []


def test_import_contribution_dry_run_changes_nothing(db, ann, tmp_path, capsys):
    text = "member,points,earned_at,reason\nann,5,2020-01-01,x\n"
    assert run(tmp_path, "import-contribution", text, "--dry-run") == 0
    assert "ann: would add 1 entries, 0 active and 5 all-time" in capsys.readouterr().out
    assert entries(db, ann) == []


# ---------------------------------------------------------------- backdated adjustment


def test_backdated_adjustment_counts_all_time_only(db, ann, client):
    make_user(db, "boss", role="manager")
    login(client, "boss")
    url = f"/api/contribution/members/{ann.id}/adjustments"
    r = client.post(url, json={"points": 7, "reason": "old site", "earned_on": "2020-05-01"})
    assert r.status_code == 200
    summary = r.json()["summary"]
    assert (summary["active_points"], summary["all_time_points"]) == (0, 7)
    assert entries(db, ann)[0].earned_at == datetime(2020, 5, 1, tzinfo=UTC)

    recent = (NOW - timedelta(days=1)).date().isoformat()
    r = client.post(url, json={"points": 2, "reason": "recent", "earned_on": recent})
    assert r.json()["summary"]["active_points"] == 2

    future = (NOW + timedelta(days=2)).date().isoformat()
    r = client.post(url, json={"points": 2, "reason": "x", "earned_on": future})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "future_date"
