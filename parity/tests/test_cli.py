"""The operator commands (`enc0re.cli`): account recovery, imports, reparse
and the branding seed in `migrate` (from backend/tests/test_imports.py,
test_admin_roles.py, test_two_factor.py and test_branding.py). Each command
runs as a subprocess of the core under test, without a terminal, so password
prompts read standard input."""

import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from conftest import MEDIA_DIR, PASSWORD, ROOT, command, login, make_user, run_task, server_env, set_setting
from test_matching import post, s, world  # noqa: F401 (fixture)

NOW = datetime.now(UTC)
NEW_PASSWORD = "a brand new password"
# The smallest PNG: a 1x1 transparent pixel.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def cli(*args, stdin: str = "", env: dict | None = None) -> tuple[int, str, str]:
    # uv warns on stderr about the parity project's own VIRTUAL_ENV.
    full = {k: v for k, v in {**server_env(0), **(env or {})}.items() if k != "VIRTUAL_ENV"}
    done = subprocess.run(
        command(*args), env=full, cwd=ROOT / "parity",
        input=stdin, capture_output=True, text=True, timeout=120, start_new_session=True,
    )
    return done.returncode, done.stdout, done.stderr


def activity(db) -> list[list]:
    return [list(r) for r in db.execute(
        "SELECT actor_id, actor_name, action, target_type, target_label, details"
        " FROM activity_entry ORDER BY id")]


def sessions(db, user_id: int) -> int:
    return db.execute("SELECT count(*) FROM user_session WHERE user_id = %s", (user_id,)).fetchone()[0]


# ---------------------------------------------------------------- creating accounts


def test_create_manager_on_an_empty_database_makes_the_first_admin(db, client):
    env = {"ENC0RE_NEW_PASSWORD": PASSWORD}
    assert cli("create-manager", "owner", env=env) == (0, "admin 'owner' created\n", "")
    assert cli("create-manager", "helper", env=env) == (0, "manager 'helper' created\n", "")
    assert cli("create-admin", "second", env=env) == (0, "admin 'second' created\n", "")
    assert cli("create-admin", "OWNER", env=env) == (1, "", "user 'OWNER' already exists\n")
    code, out, err = cli("create-admin", "short", env={"ENC0RE_NEW_PASSWORD": "tiny"})
    assert (code, out, err) == (2, "", "Password must be at least 10 characters.\n")
    roles = db.execute("SELECT username, role, is_active FROM app_user ORDER BY id").fetchall()
    assert roles == [("owner", "admin", True), ("helper", "manager", True), ("second", "admin", True)]
    assert activity(db) == [
        [None, "Server operator", "member.admin_created", "member", "owner", {}],
        [None, "Server operator", "member.admin_created", "member", "second", {}],
    ]
    assert login(client, "helper")["user"]["role"] == "manager"


def test_create_reads_the_password_from_standard_input(db):
    code, out, err = cli("create-admin", "owner", stdin=PASSWORD + "\n")
    assert (code, out) == (0, "admin 'owner' created\n")
    assert "Password: " in err
    code, _, err = cli("create-admin", "nobody")
    assert code != 0
    assert db.execute("SELECT count(*) FROM app_user").fetchone()[0] == 1


def test_promote_admin(db, client):
    make_user(db, "existing-manager", role="manager")
    make_user(db, "gone", role="manager", active=False)
    with client.browser(same_address=False) as b:
        login(b, "existing-manager")
    assert cli("promote-admin", "EXISTING-MANAGER") == (0, "'existing-manager' is an Admin\n", "")
    assert cli("promote-admin", "existing-manager") == (0, "'existing-manager' is an Admin\n", "")
    assert cli("promote-admin", "gone") == (1, "", "no active account 'gone'\n")
    assert cli("promote-admin", "nobody") == (1, "", "no active account 'nobody'\n")
    assert db.execute("SELECT role FROM app_user WHERE username = 'existing-manager'").fetchone()[0] == "admin"
    assert activity(db) == [[None, "Server operator", "member.role_changed", "member", "existing-manager",
                             {"changes": {"role": ["manager", "admin"]}}]]
    assert db.execute("SELECT count(*) FROM user_session").fetchone()[0] == 0


# ---------------------------------------------------------------- access


def test_disable_and_enable(db, client):
    owner = make_user(db, "owner", role="admin")
    ann = make_user(db, "ann")
    with client.browser(same_address=False) as b:
        login(b, "ann")
    db.execute("INSERT INTO api_token (user_id, name, token_hash) VALUES (%s, 'tool', 'h')", (ann,))
    assert sessions(db, ann) == 1
    assert cli("disable-user", "ANN") == (0, "'ANN' disabled\n", "")
    assert sessions(db, ann) == 0
    assert db.execute("SELECT count(*) FROM api_token").fetchone()[0] == 0
    assert cli("disable-user", "ann") == (0, "'ann' is already disabled\n", "")
    assert cli("disable-user", "owner") == (1, "", "The group must keep at least one active Admin.\n")
    assert cli("disable-user", "nobody") == (1, "", "no user 'nobody'\n")
    assert cli("enable-user", "ann") == (0, "'ann' enabled\n", "")
    assert cli("enable-user", "Ann") == (0, "'ann' is already enabled\n", "")
    assert [a[2] for a in activity(db)] == ["member.deactivated", "member.reactivated"]
    assert db.execute("SELECT is_active FROM app_user WHERE id = %s", (owner,)).fetchone()[0] is True


def test_reset_password(db, client):
    ann = make_user(db, "ann")
    make_user(db, "gone", active=False)
    with client.browser(same_address=False) as b:
        login(b, "ann")
    code, out, err = cli("reset-password", "ANN", stdin=f"{NEW_PASSWORD}\n{NEW_PASSWORD}\n")
    assert (code, out) == (0, "password reset for 'ANN'\n")
    assert "New password: " in err and "Confirm new password: " in err
    assert sessions(db, ann) == 0
    login(client, "ann", NEW_PASSWORD)

    code, out, err = cli("reset-password", "ann", stdin=f"{NEW_PASSWORD}\nsomething else\n")
    assert (code, out) == (2, "") and err.endswith("passwords do not match\n")
    code, out, err = cli("reset-password", "ann", stdin="short\n")
    assert (code, out) == (2, "") and err.endswith("Password must be at least 10 characters.\n")
    for name in ("gone", "nobody"):
        code, out, err = cli("reset-password", name, stdin=f"{NEW_PASSWORD}\n{NEW_PASSWORD}\n")
        assert (code, out) == (1, "") and err.endswith(f"no active account '{name}'\n")
    assert [a[2:5] for a in activity(db)] == [["member.password_reset", "member", "ann"]]


def test_reset_two_factor(db, client):
    ann = make_user(db, "ann")
    db.execute("UPDATE app_user SET totp_secret = 'JBSWY3DPEHPK3PXP', totp_enabled_at = now(),"
               " totp_last_step = 1 WHERE id = %s", (ann,))
    db.execute("INSERT INTO recovery_code (user_id, code_hash) VALUES (%s, 'x')", (ann,))
    db.execute("INSERT INTO user_session (user_id, token_hash, csrf_token, expires_at)"
               " VALUES (%s, 'session', 'csrf', now() + interval '1 day')", (ann,))
    expected = "two-factor login turned off for 'ANN'; they are signed out everywhere\n"
    assert cli("reset-two-factor", "ANN") == (0, expected, "")
    row = db.execute("SELECT totp_secret, totp_enabled_at, totp_last_step FROM app_user WHERE id = %s",
                     (ann,)).fetchone()
    assert row == (None, None, None)
    assert db.execute("SELECT count(*) FROM recovery_code").fetchone()[0] == 0
    assert sessions(db, ann) == 0
    assert cli("reset-two-factor", "ann") == (0, "two-factor login is already off for 'ann'\n", "")
    assert cli("reset-two-factor", "nobody") == (1, "", "no user 'nobody'\n")
    assert activity(db) == []


# ---------------------------------------------------------------- import members


def write(tmp_path, text: str) -> str:
    path = tmp_path / "in.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_import_members(db, client, tmp_path):
    make_user(db, "Existing")
    text = (
        "username,email,role,joined_at\n"
        "ann,ann@example.org,member,2024-03-01\n"
        "boss,,manager,2023-01-02T10:00:00+02:00\n"
        "existing,,,\n"
    )
    file = write(tmp_path, text)
    assert cli("import-members", file, "--dry-run") == (
        0, "would create 2 account(s): ann, boss\nskipped 1 that already exist: Existing\n", "")
    assert db.execute("SELECT count(*) FROM app_user").fetchone()[0] == 1
    assert cli("import-members", file) == (0, (
        "created 2 account(s): ann, boss\n"
        "skipped 1 that already exist: Existing\n"
        "Their passwords are unknown: send each a password reset link from Members.\n"
    ), "")
    rows = db.execute("SELECT username, email, role, created_at FROM app_user WHERE username <> 'Existing'"
                      " ORDER BY id").fetchall()
    assert rows == [
        ("ann", "ann@example.org", "member", datetime(2024, 3, 1, tzinfo=UTC)),
        ("boss", None, "manager", datetime(2023, 1, 2, 8, tzinfo=UTC)),
    ]
    assert [a[1:] for a in activity(db)] == [
        ["Server operator", "member.imported", "member", "ann", {"role": "member"}],
        ["Server operator", "member.imported", "member", "boss", {"role": "manager"}],
    ]
    r = client.post("/api/auth/login", json={"username": "ann", "password": ""},
                    headers={"X-CSRF-Token": "anonymous"})
    assert r.status_code in (401, 422)

    assert cli("import-members", file) == (
        0, "created 0 account(s): -\nskipped 3 that already exist: ann, boss, Existing\n", "")


def test_import_members_checks_the_whole_file_first(db, tmp_path):
    text = (
        "\ufeffusername , email,role\n"
        "ok,,member\n"
        "x,,member\n"
        "\n"
        "bad,not-an-email,admin\n"
        ",,\n"
        "OK,,member\n"
        "it's,,\n"
        '"multi\nline",,\n'
        "after,\x01@x.y,\n"
    )
    code, out, err = cli("import-members", write(tmp_path, text))
    assert (code, out) == (1, "")
    assert err == (
        "line 3: username 'x' must be 2-64 letters, digits, _ . -\n"
        "line 5: 'not-an-email' is not an email address\n"
        "line 5: role must be member or manager, not 'admin'\n"
        "line 7: username 'OK' is listed twice\n"
        "line 8: username \"it's\" must be 2-64 letters, digits, _ . -\n"
        "line 10: username 'multi\\nline' must be 2-64 letters, digits, _ . -\n"
        "nothing imported\n"
    )
    assert db.execute("SELECT count(*) FROM app_user").fetchone()[0] == 0


@pytest.mark.parametrize(("text", "error"), [
    ("username,password\nann,x\n", "header: unknown column(s) password\n"),
    ("email,role\na@b.c,member\n", "header: missing column(s) username\n"),
    ("", "header: missing column(s) username\n"),
    ("username,\nann,\n", "header: unknown column(s) \n"),
    ("username,joined_at\nann,soon\nbob,2999-01-01\ncy,2024-03-01T10.5Z\n",
     "line 2: joined_at 'soon' is not a date\nline 3: joined_at is in the future\n"),
])
def test_import_members_refuses(db, tmp_path, text, error):
    assert cli("import-members", write(tmp_path, text)) == (1, "", error + "nothing imported\n")


def test_import_members_from_standard_input(db):
    assert cli("import-members", "-", "--dry-run", stdin="username\r\nann\r\n") == (
        0, "would create 1 account(s): ann\n", "")
    assert db.execute("SELECT count(*) FROM app_user").fetchone()[0] == 0


# ---------------------------------------------------------------- import contribution


@pytest.fixture
def ann(db):
    return make_user(db, "ann")


def entries(db) -> list[list]:
    return [list(r) for r in db.execute(
        "SELECT u.username, e.kind, e.points::text, e.earned_at, e.reason, e.actor_id"
        " FROM contribution_entry e JOIN app_user u ON u.id = e.member_id ORDER BY e.earned_at, e.id")]


def test_import_contribution_keeps_each_date(db, ann, tmp_path):
    make_user(db, "Bea")
    recent = (NOW - timedelta(days=3)).date()
    text = (
        "member,points,earned_at,reason\n"
        f"ANN,4,{recent.isoformat()},Movie (2020)\n"
        "ann,1552,2020-01-01,All-time points from the old site\n"
        "bea,-2.505,2020-01-02T03:04:05.5+01:00,Correction\n"
        "bea,1_0.1e1,2019-W01-1,Grouped\n"
    )
    file = write(tmp_path, text)
    assert cli("import-contribution", file, "--dry-run") == (0, (
        "ann: would add 2 entries, 4 active and 1556 all-time\n"
        "Bea: would add 2 entries, 0 active and 98.5 all-time\n"
    ), "")
    assert entries(db) == []
    assert cli("import-contribution", file) == (0, (
        "ann: added 2 entries, 4 active and 1556 all-time (now 4 active, 1556 all-time)\n"
        "Bea: added 2 entries, 0 active and 98.5 all-time (now 0 active, 98.5 all-time)\n"
    ), "")
    assert entries(db) == [
        ["Bea", "adjustment", "101.00", datetime(2018, 12, 31, tzinfo=UTC), "Grouped", None],
        ["ann", "adjustment", "1552.00", datetime(2020, 1, 1, tzinfo=UTC), "All-time points from the old site", None],
        ["Bea", "adjustment", "-2.50", datetime(2020, 1, 2, 2, 4, 5, 500000, tzinfo=UTC), "Correction", None],
        ["ann", "adjustment", "4.00", datetime(recent.year, recent.month, recent.day, tzinfo=UTC), "Movie (2020)", None],
    ]
    assert [a[1:] for a in activity(db)] == [
        ["Server operator", "contribution.imported", "member", "ann", {"entries": 2, "points": 1556.0}],
        ["Server operator", "contribution.imported", "member", "Bea", {"entries": 2, "points": 98.5}],
    ]

    assert cli("import-contribution", file) == (0, "skipped 4 entries imported before\nnothing to add\n", "")
    assert len(entries(db)) == 4


def test_import_contribution_counts_on_the_members_page(db, ann, client, tmp_path):
    make_user(db, "boss", role="manager")
    set_setting(db, "contribution.enabled", True)
    recent = (NOW - timedelta(days=3)).date().isoformat()
    text = f"member,points,earned_at,reason\nann,4,{recent},a\nann,100,2020-01-01,b\n"
    assert cli("import-contribution", write(tmp_path, text))[0] == 0
    login(client, "boss")
    summary = client.get(f"/api/contribution/members/{ann}").json()["summary"]
    assert (summary["active_points"], summary["all_time_points"]) == (4, 104)


def test_import_contribution_checks_the_whole_file_first(db, ann, tmp_path):
    future = (NOW + timedelta(days=2)).date().isoformat()
    text = (
        "member,points,earned_at,reason\n"
        "ann,0,2020-01-01,x\n"
        f"ann,2,{future},x\n"
        "ann,2,soon,x\n"
        "ann,2,2020-01-01,\n"
        "ann,200000,2020-01-01,x\n"
        ",nan,,\n"
        f"ann,1,2020-01-01,{'r' * 501}\n"
    )
    code, out, err = cli("import-contribution", write(tmp_path, text))
    assert (code, out) == (1, "")
    assert err == (
        "line 2: points '0' must be a non-zero number up to ±100000\n"
        "line 3: earned_at is in the future\n"
        "line 4: earned_at 'soon' is not a date\n"
        "line 5: reason must be 1-500 characters\n"
        "line 6: points '200000' must be a non-zero number up to ±100000\n"
        "line 7: points 'nan' must be a non-zero number up to ±100000\n"
        "line 7: earned_at '' is not a date\n"
        "line 7: member is empty\n"
        "line 7: reason must be 1-500 characters\n"
        "line 8: reason must be 1-500 characters\n"
        "nothing imported\n"
    )
    assert entries(db) == []


def test_import_contribution_names_unknown_members(db, ann, tmp_path):
    rows = "".join(f"nobody{i % 2},1,2020-01-01,x\n" for i in range(10))
    text = "member,points,earned_at,reason\nann,1,2020-01-01,x\n" + rows
    code, out, err = cli("import-contribution", write(tmp_path, text))
    assert (code, out) == (1, "")
    # Sorted as text: line 10 comes before line 3.
    assert err.splitlines()[:4] == ["line 10: no member 'nobody1'", "line 11: no member 'nobody0'",
                                    "line 12: no member 'nobody1'", "line 3: no member 'nobody0'"]
    assert err.endswith("nothing imported\n") and entries(db) == []


# ---------------------------------------------------------------- reparse


def requeueable(db, statuses: tuple[str, ...]) -> int:
    return db.execute(
        "SELECT count(*) FROM sighting WHERE match_status = ANY(%s) AND withdrawn_at IS NULL"
        " AND match_reason IS DISTINCT FROM 'completed'", (list(statuses),)).fetchone()[0]


def test_reparse(client, world):  # noqa: F811
    db = world["db"]
    post(client, "trusted", [s("Show.S01.2160p.WEB-DL.DV-GRP"), s("Unknown.Thing.2020.1080p-GRP"),
                             s("Movie.1999.1080p.BluRay-NOPE", ids={"tmdb": {"media_type": "movie", "id": 603}})])
    run_task("release-matching")
    unresolved = requeueable(db, ("unresolved",))
    done = "sightings queued for matching; the worker picks them up\n"
    assert cli("reparse", "--unresolved") == (0, f"{unresolved} {done}", "")
    db.execute("UPDATE sighting SET match_status = 'ignored' WHERE match_status = 'pending'")
    everything = requeueable(db, ("unresolved", "ignored", "matched"))
    assert everything > unresolved
    assert cli("reparse") == (0, f"{everything} {done}", "")
    assert requeueable(db, ("pending",)) == everything
    assert requeueable(db, ("unresolved", "ignored", "matched")) == 0


# ---------------------------------------------------------------- migrate seeds branding


def settings(db) -> dict:
    return {k: v for k, v in db.execute(
        "SELECT key, value FROM instance_setting WHERE key LIKE 'branding.%' ORDER BY key")}


def test_migrate_seeds_branding_from_the_environment(db, tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(PNG)
    env = {
        "ENC0RE_BRANDING_SITE_NAME": "  Seeded Group  ",
        "ENC0RE_BRANDING_PALETTE": json.dumps({"light": {"accent": "#123456"}}),
        "ENC0RE_BRANDING_LOGO_FILE": str(logo),
        "ENC0RE_BRANDING_FAVICON_FILE": "",
    }
    code, out, _ = cli("migrate", env=env)
    assert (code, out) == (0, "database is up to date\nbranding seeded from environment: site_name, palette, logo\n")
    stored = settings(db)
    assert stored["branding.site_name"] == "Seeded Group"
    assert stored["branding.palette"] == {"light": {"accent": "#123456"}, "dark": {}}
    assert stored["branding.logo"].startswith("logo-") and stored["branding.logo"].endswith(".png")
    assert (MEDIA_DIR / stored["branding.logo"]).read_bytes() == PNG

    # Stored values win: nothing is seeded twice.
    db.execute("UPDATE instance_setting SET value = '\"Changed\"' WHERE key = 'branding.site_name'")
    assert cli("migrate", env=env)[:2] == (0, "database is up to date\n")
    assert settings(db)["branding.site_name"] == "Changed"


@pytest.mark.parametrize("env", [
    {"ENC0RE_BRANDING_PALETTE": "{not json"},
    {"ENC0RE_BRANDING_PALETTE": '{"light": {"accent": "blue"}}'},
    {"ENC0RE_BRANDING_LOGO_FILE": "/nonexistent/logo.png"},
])
def test_migrate_refuses_bad_branding(db, env):
    code, out, _ = cli("migrate", env={"ENC0RE_BRANDING_SITE_NAME": "Group", **env})
    assert code != 0 and out == "database is up to date\n"
    assert settings(db) == {}


def test_health(base_url):
    port = base_url.rsplit(":", 1)[1]
    assert cli("health", "--port", port)[0] == 0
    from conftest import free_port
    code, _, err = cli("health", "--port", str(free_port()))
    assert code == 1 and err.startswith("unhealthy:")
