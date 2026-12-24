"""Tests use their own database on the same server, never the application's data."""
import os
import tempfile

import psycopg
import pytest

from app.config import settings

BASE = settings.database_url
settings.database_url = BASE.rsplit("/", 1)[0] + "/" + (NAME := os.environ.get("TEST_DATABASE", "docqa_test"))  # another name lets two test runs work side by side
settings.data_dir = type(settings.data_dir)(tempfile.mkdtemp())


@pytest.fixture(scope="session")
def database():
    try:
        with psycopg.connect(BASE, autocommit=True, connect_timeout=3) as c:
            c.execute(f"DROP DATABASE IF EXISTS {NAME} WITH (FORCE)")
            c.execute(f"CREATE DATABASE {NAME}")
    except psycopg.OperationalError:
        if os.environ.get("CI"):
            raise
        pytest.skip("Postgres is not running")
    from app import db
    db.init()
    yield db


@pytest.fixture
def db(database):
    database.run("TRUNCATE documents, tasks, issues, queries, llm_calls, llm_cache, llm_reservations, llm_blocks, users, login_failures CASCADE")
    return database


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    """No test sends a real email."""
    from app import mail
    sent = []
    monkeypatch.setattr(mail, "send", lambda to, subject, text: sent.append((to, subject, text)))
    return sent
