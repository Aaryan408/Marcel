"""Accounts, validation and what each user may see."""
import pytest
from fastapi.testclient import TestClient

GOOD = {"name": "Asha Rao", "email": "Asha@Example.com ", "password": "correct horse 7"}


@pytest.fixture
def web(db):
    with TestClient(__import__("app.main", fromlist=["app"]).app) as c:
        yield c


def join(web, **change):
    who = {**GOOD, **change}
    assert web.post("/api/auth/signup", json=who).status_code == 201
    r = web.post("/api/auth/login", json={"email": who["email"], "password": who["password"]})
    assert r.status_code == 200
    return r


def field(r):
    return r.status_code, r.json()["detail"]["field"]


def test_nothing_is_open_without_an_account(web):
    for path in ("/api/documents", "/api/queries", "/api/metrics", "/api/events", "/api/search?q=assets", "/api/auth/me"):
        assert web.get(path).status_code == 401, path
    assert web.post("/api/queries", json={"question": "What was revenue?"}).status_code == 401
    assert web.get("/api/health").status_code == 200


def test_signup_login_and_logout(web, db):
    r = web.post("/api/auth/signup", json=GOOD)
    assert r.status_code == 201 and r.json()["email"] == "asha@example.com" and "password" not in r.text
    assert "set-cookie" not in r.headers and web.get("/api/documents").status_code == 401  # signing up does not log in
    r = web.post("/api/auth/login", json={"email": GOOD["email"], "password": GOOD["password"]})
    assert "HttpOnly" in r.headers["set-cookie"] and "samesite=lax" in r.headers["set-cookie"].lower()
    stored = db.row("SELECT password_hash FROM users")["password_hash"]
    assert GOOD["password"] not in stored and web.cookies["marcel_session"] != db.row("SELECT token_hash FROM sessions")["token_hash"]
    assert web.get("/api/auth/me").json()["name"] == "Asha Rao"
    cookie = web.cookies["marcel_session"]
    assert web.post("/api/auth/logout").status_code == 204
    web.cookies.set("marcel_session", cookie)
    assert web.get("/api/documents").status_code == 401  # the old cookie is dead, not only forgotten
    web.cookies.clear()
    assert web.post("/api/auth/login", json={"email": "ASHA@example.com", "password": GOOD["password"]}).status_code == 200
    assert web.get("/api/documents").status_code == 200
    db.run("UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert web.get("/api/documents").status_code == 401


@pytest.mark.parametrize("change,want", [
    ({"name": " a "}, "name"), ({"name": "x" * 61}, "name"),
    ({"email": "asha"}, "email"), ({"email": "asha@example"}, "email"), ({"email": "a b@example.com"}, "email"), ({"email": "a..b@example.com"}, "email"), ({"email": ""}, "email"),
    ({"password": "short 1"}, "password"), ({"password": "no digits here"}, "password"), ({"password": "1234567890"}, "password"), ({"password": "a1" * 65}, "password"),
])
def test_the_server_validates_every_field(web, db, change, want):
    assert field(web.post("/api/auth/signup", json={**GOOD, **change})) == (422, want)
    assert not db.rows("SELECT 1 FROM users")


def test_one_account_per_email(web):
    web.post("/api/auth/signup", json=GOOD)
    assert field(web.post("/api/auth/signup", json={**GOOD, "email": "asha@EXAMPLE.com"})) == (409, "email")


def test_a_wrong_login_names_the_field_and_is_limited(web, db):
    web.post("/api/auth/signup", json=GOOD)
    bad = lambda e: web.post("/api/auth/login", json={"email": e, "password": "wrong"})
    assert field(bad("asha@example.com")) == (401, "password")
    assert field(bad("nobody@example.com")) == (401, "email")
    for _ in range(7):
        bad("asha@example.com")
    right = {"email": "asha@example.com", "password": GOOD["password"]}
    assert web.post("/api/auth/login", json=right).status_code == 429
    db.run("UPDATE login_failures SET at = now() - interval '16 minutes'")
    assert web.post("/api/auth/login", json=right).status_code == 200


def test_questions_are_private(web, db):
    join(web)
    mine = db.row("INSERT INTO queries (question, document_ids, status, user_id) SELECT 'mine', '{}', 'done', id FROM users RETURNING id")["id"]
    assert [q["question"] for q in web.get("/api/queries").json()] == ["mine"]
    web.cookies.clear()
    join(web, email="other@example.com")
    assert web.get("/api/queries").json() == [] and web.get("/api/metrics").json()["queries"] == []
    assert web.get(f"/api/queries/{mine}").status_code == web.get(f"/api/queries/{mine}/stream").status_code == 404


def test_unusable_text_is_a_clear_error(web):
    join(web)
    assert web.post("/api/queries", json={"question": "     "}).status_code == 422
    assert web.get("/api/search", params={"q": "\x00\x00"}).status_code == 422
    assert web.post("/api/auth/signup", json={**GOOD, "name": "a\x00b", "email": "z@example.com"}).status_code == 422


def link(outbox):
    return outbox[-1][2].split("/#/")[1].split()[0].split("/")[1]


def test_a_forgotten_password_can_be_reset_once(web, db, outbox):
    join(web)
    assert field(web.post("/api/auth/forgot", json={"email": "nobody@example.com"})) == (404, "email")
    assert web.post("/api/auth/forgot", json={"email": GOOD["email"]}).json()["mailbox"]
    token = link(outbox)
    assert outbox[-1][0] == "asha@example.com" and token not in str(db.rows("SELECT * FROM email_links"))
    assert field(web.post("/api/auth/reset", json={"token": token, "password": "short"})) == (422, "password")  # the link still works
    assert web.post("/api/auth/reset", json={"token": token, "password": "another horse 8"}).status_code == 200
    assert web.get("/api/auth/me").status_code == 401  # every device is signed out
    assert web.post("/api/auth/reset", json={"token": token, "password": "another horse 9"}).status_code == 410
    assert field(web.post("/api/auth/login", json=GOOD)) == (401, "password")
    assert web.post("/api/auth/login", json={**GOOD, "password": "another horse 8"}).status_code == 200


def test_email_links_expire_are_limited_and_do_not_mix(web, db, outbox):
    web.post("/api/auth/signup", json=GOOD)
    confirm = link(outbox)
    assert web.post("/api/auth/reset", json={"token": confirm, "password": "another horse 8"}).status_code == 410  # a confirm link cannot change a password
    codes = [web.post("/api/auth/forgot", json={"email": GOOD["email"]}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    db.run("UPDATE email_links SET expires_at = now() - interval '1 second'")
    assert web.post("/api/auth/reset", json={"token": link(outbox), "password": "another horse 8"}).status_code == 410
    assert web.post("/api/auth/verify", json={"token": confirm}).status_code == 410


def test_with_a_real_mail_server_the_email_must_be_confirmed(web, db, outbox, monkeypatch):
    from app import mail
    monkeypatch.setattr(mail.settings, "smtp_host", "smtp.example.com")
    assert web.post("/api/auth/signup", json=GOOD).json()["must_confirm"] is True
    assert field(web.post("/api/auth/login", json=GOOD)) == (403, "email") and len(outbox) == 2
    assert web.post("/api/auth/verify", json={"token": link(outbox)}).json() == {"email": "asha@example.com"}
    assert web.post("/api/auth/login", json=GOOD).status_code == 200


def test_documents_are_private_unless_shared(web, db, monkeypatch):
    from test_recovery import pdf, upload
    mine, common = pdf(1), pdf(2)
    join(web)
    d = upload(web, mine).json()["document"]["id"]
    share = lambda: web.post("/api/documents?shared=true", files={"file": ("s.pdf", common, "application/pdf")})
    monkeypatch.setattr("app.main.settings.marcel_email", "scripts@example.com")
    assert share().status_code == 403 and len(web.get("/api/documents").json()) == 1  # only the scripts' account may add documents for everyone
    monkeypatch.setattr("app.main.settings.marcel_email", "Asha@example.com")
    s = share().json()["document"]["id"]
    db.run("UPDATE documents SET status = 'ready'")
    t = db.row("INSERT INTO logical_tables (document_id) VALUES (%s) RETURNING id", (d,))["id"]
    f = db.row("INSERT INTO table_fragments (document_id, table_id, page_no, seq, bbox, grid) VALUES (%s, %s, 1, 0, '{0,0,1,1}', '[]') RETURNING id", (d, t))["id"]
    db.run("""INSERT INTO facts (document_id, table_id, fragment_id, page_no, row_no, col_no, label, col_label, value, unit, scale, raw, bbox)
              VALUES (%s, %s, %s, 1, 1, 1, 'Secret revenue', '2022', 5, 'money', 1, '5', '{0,0,1,1}')""", (d, t, f))
    assert len(web.get("/api/documents").json()) == 2 and web.get("/api/search?q=secret").json() and web.get(f"/api/tables/{t}").status_code == 200

    join(web, email="other@example.com")
    assert [x["id"] for x in web.get("/api/documents").json()] == [s]
    for path in ("", "/file", "/pages", "/issues", "/tables"):
        assert web.get(f"/api/documents/{d}{path}").status_code == 404, path
    assert web.post(f"/api/documents/{d}/retry").status_code == 404 and web.delete(f"/api/documents/{d}").status_code == 404
    assert web.get(f"/api/tables/{t}").status_code == 404 and web.get("/api/search?q=secret").json() == []
    assert web.post("/api/queries", json={"question": "What is it?", "document_ids": [d]}).status_code == 409
    asked = []
    monkeypatch.setattr("app.qa.answer", lambda q, text, ids, skipped: asked.append([str(i) for i in ids]))
    assert web.post("/api/queries", json={"question": "What is it?"}).status_code == 202
    assert asked == [[s]]
    assert web.delete(f"/api/documents/{s}").status_code == 403  # shared, but added by someone else

    # Uploading the same file gives access without reading it again, and one person's delete does not take it from the other.
    r = upload(web, mine).json()
    assert r["created"] and r["document"]["id"] == d and db.row("SELECT count(*) AS n FROM documents")["n"] == 2
    assert web.delete(f"/api/documents/{d}").status_code == 204 and web.get(f"/api/documents/{d}").status_code == 404
    join_again = web.post("/api/auth/login", json=GOOD)
    assert join_again.status_code == 200 and web.get(f"/api/documents/{d}").status_code == 200
    assert web.delete(f"/api/documents/{d}").status_code == 204 and db.row("SELECT count(*) AS n FROM documents")["n"] == 1
