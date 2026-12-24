"""Accounts and sign-in. Passwords are stored as scrypt hashes, sessions as hashes of a random cookie."""
import hashlib
import re
import secrets
import smtplib
from datetime import timedelta

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import db, mail
from .config import settings

router = APIRouter(prefix="/api/auth")
COOKIE = "marcel_session"
SESSION = timedelta(days=14)
OPEN = {"/api/health", "/api/auth/signup", "/api/auth/login", "/api/auth/logout", "/api/auth/forgot", "/api/auth/reset", "/api/auth/verify"}
MAX_FAILURES, WINDOW = 8, "15 minutes"
MAX_LINKS = 3  # emails of one kind to one person within WINDOW
LASTS = {"verify": timedelta(days=2), "reset": timedelta(minutes=30)}
EMAIL = re.compile(r"[a-z0-9._%+'-]+@([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")


class Login(BaseModel):
    email: str = Field(max_length=1000)
    password: str = Field(max_length=1000)


class Forgot(BaseModel):
    email: str = Field(max_length=1000)


class Link(BaseModel):
    token: str = Field(max_length=200)


class Reset(Link):
    password: str = Field(max_length=1000)


class Signup(Login):
    name: str = Field(max_length=1000)


def _invalid(field: str, message: str, status: int = 422) -> HTTPException:
    return HTTPException(status, {"field": field, "message": message})


def _email(raw: str) -> str:
    e = raw.strip().lower()
    if len(e) > 254 or ".." in e or not EMAIL.fullmatch(e):
        raise _invalid("email", "Enter a valid email address, such as name@company.com.")
    return e


def _check_password(p: str, email: str) -> None:
    if not 8 <= len(p) <= 128 or not re.search(r"[^\W\d_]", p) or not re.search(r"\d", p):
        raise _invalid("password", "Use 8 to 128 characters with at least one letter and one number.")
    if p.lower() == email:
        raise _invalid("password", "The password cannot be your email address.")


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26)


def _store(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_hash(password, salt).hex()}"


def _matches(password: str, stored: str) -> bool:
    salt, want = stored.split(":")
    return secrets.compare_digest(_hash(password, bytes.fromhex(salt)), bytes.fromhex(want))


_token = lambda t: hashlib.sha256(t.encode()).hexdigest()


def _start(user: dict, request: Request, response: Response) -> dict:
    token = secrets.token_urlsafe(32)
    db.run("DELETE FROM sessions WHERE expires_at < now()")
    db.run("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, now() + %s)", (_token(token), user["id"], SESSION))
    response.set_cookie(COOKIE, token, max_age=int(SESSION.total_seconds()), httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/")
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


def required(request: Request) -> None:
    """Runs before every API route. Puts the signed-in user on the request."""
    if request.url.path in OPEN:
        return
    token = request.cookies.get(COOKIE)
    user = token and db.row("SELECT u.id, u.name, u.email FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = %s AND s.expires_at > now()", (_token(token),))
    if not user:
        raise HTTPException(401, "Log in to continue.")
    request.state.user = user


def _send_link(user: dict, purpose: str) -> None:
    with db.tx() as c:
        c.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user["id"],))  # two requests at once cannot both pass the limit
        c.execute("DELETE FROM email_links WHERE expires_at < now() - interval '1 day'")
        if c.execute(f"SELECT count(*) AS n FROM email_links WHERE user_id = %s AND purpose = %s AND created_at > now() - interval '{WINDOW}'", (user["id"], purpose)).fetchone()["n"] >= MAX_LINKS:
            raise HTTPException(429, "Several emails were sent already. Use the newest one, or try again in 15 minutes.")
        token = secrets.token_urlsafe(32)
        c.execute("INSERT INTO email_links (token_hash, user_id, purpose, expires_at) VALUES (%s, %s, %s, now() + %s)", (_token(token), user["id"], purpose, LASTS[purpose]))
    url = f"{settings.app_url.rstrip('/')}/#/{purpose}/{token}"
    subject, text = {"verify": ("Confirm your email for Marcel", f"Hello {user['name']},\n\nConfirm your email address:\n{url}\n\nThe link works for 2 days. If you did not create this account, ignore this email.\n"),
                     "reset": ("Reset your Marcel password", f"Hello {user['name']},\n\nChoose a new password:\n{url}\n\nThe link works once, for 30 minutes. If you did not ask for it, ignore this email. Your password stays the same.\n")}[purpose]
    try:
        mail.send(user["email"], subject, text)
    except (OSError, smtplib.SMTPException) as e:
        print(f"email not sent: {type(e).__name__}", flush=True)
        db.run("DELETE FROM email_links WHERE token_hash = %s", (_token(token),))
        raise HTTPException(503, "The email could not be sent. Try again in a few minutes.")


def _use_link(c, token: str, purpose: str) -> dict:
    """Marks the link as used in the caller's transaction, so a link cannot be used twice."""
    r = c.execute("UPDATE email_links SET used = true WHERE token_hash = %s AND purpose = %s AND NOT used AND expires_at > now() RETURNING user_id", (_token(token), purpose)).fetchone()
    if not r:
        raise HTTPException(410, "This link was already used or has expired. Ask for a new one.")
    return c.execute("SELECT id, name, email FROM users WHERE id = %s", (r["user_id"],)).fetchone()


@router.post("/forgot")
def forgot(body: Forgot):
    email = _email(body.email)
    user = db.row("SELECT id, name, email FROM users WHERE email = %s", (email,))
    if not user:
        raise _invalid("email", "No account uses this email. Check it, or sign up.", 404)
    _send_link(user, "reset")
    return {"mailbox": None if mail.is_real() else settings.test_mailbox_url}


@router.post("/reset")
def reset(body: Reset):
    with db.tx() as c:
        user = _use_link(c, body.token, "reset")
        _check_password(body.password, user["email"])  # a refusal rolls back, so the link still works
        c.execute("UPDATE users SET password_hash = %s, email_verified = true WHERE id = %s", (_store(body.password), user["id"]))
        c.execute("UPDATE email_links SET used = true WHERE user_id = %s AND purpose = 'reset'", (user["id"],))
        c.execute("DELETE FROM sessions WHERE user_id = %s", (user["id"],))  # signs out every device
        c.execute("DELETE FROM login_failures WHERE email = %s", (user["email"],))
    return {"email": user["email"]}


@router.post("/verify")
def verify(body: Link):
    with db.tx() as c:
        user = _use_link(c, body.token, "verify")
        c.execute("UPDATE users SET email_verified = true WHERE id = %s", (user["id"],))
    return {"email": user["email"]}


@router.post("/signup", status_code=201)
def signup(body: Signup):
    """Creates the account only. The person then logs in."""
    name = " ".join(body.name.split())
    if not 2 <= len(name) <= 60:
        raise _invalid("name", "Enter your name, 2 to 60 characters.")
    email = _email(body.email)
    _check_password(body.password, email)
    try:
        user = db.row("INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s) RETURNING id, name, email", (name, email, _store(body.password)))
    except psycopg.errors.UniqueViolation:
        raise _invalid("email", "An account with this email already exists. Log in instead.", 409)
    try:
        _send_link(user, "verify")
        sent = True
    except HTTPException:
        sent = False  # the account exists either way; logging in sends the link again when one is needed
    return {**user, "must_confirm": mail.is_real(), "sent": sent}


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    email = _email(body.email)
    db.run(f"DELETE FROM login_failures WHERE at < now() - interval '{WINDOW}'")
    if db.row("SELECT count(*) AS n FROM login_failures WHERE email = %s", (email,))["n"] >= MAX_FAILURES:
        raise HTTPException(429, "Too many failed attempts. Try again in 15 minutes.")
    user = db.row("SELECT * FROM users WHERE email = %s", (email,))
    if not user:  # said openly: sign-up already shows whether an email has an account
        raise _invalid("email", "No account uses this email. Check it, or sign up.", 401)
    if not _matches(body.password, user["password_hash"]):
        db.run("INSERT INTO login_failures (email) VALUES (%s)", (email,))
        raise _invalid("password", "The password is not correct.", 401)
    db.run("DELETE FROM login_failures WHERE email = %s", (email,))
    if mail.is_real() and not user["email_verified"]:
        _send_link(user, "verify")
        raise _invalid("email", "Confirm your email first. A new link is in your inbox.", 403)
    return _start(user, request, response)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    db.run("DELETE FROM sessions WHERE token_hash = %s", (_token(request.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE, path="/")


@router.get("/me")
def me(request: Request):
    return request.state.user
