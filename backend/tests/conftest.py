"""API tests need Postgres 15+ and a database that may be wiped:

    TEST_OWNER_URL  a role that owns the test database
    TEST_APP_URL    the same database as role sqw_app
"""
import os
from datetime import UTC, datetime

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import db as store
from app.api import create_app
from app.config import Settings

OWNER, APP = os.environ.get("TEST_OWNER_URL"), os.environ.get("TEST_APP_URL")
NOW = datetime(2027, 1, 5, 15, 0, tzinfo=UTC)   # a Tuesday, 10:00 in Toronto
KEY = Fernet.generate_key().decode()


class FakeCalendar:
    def __init__(self):
        self.events, self.outside, self.fail_create, self.on_busy = {}, [], False, None

    def busy(self, start, end):
        if self.on_busy:
            self.on_busy()
        return [b for b in [*self.events.values(), *self.outside] if b[0] < end and start < b[1]]

    def create(self, event_id, start, end, summary, description):
        self.events[event_id] = (start, end)
        if self.fail_create:
            from app.integrations.calendar import CalendarError
            raise CalendarError("timed out")

    def delete(self, event_id):
        self.events.pop(event_id, None)


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, channel, recipient, subject, body):
        self.sent.append((channel, recipient, subject, body))


class FakeModel:
    """Plays back scripted replies."""
    def __init__(self):
        self.script, self.seen = [], []

    def reply(self, system, tools, transcript):
        self.seen.append((tools, [dict(e) for e in transcript]))
        return self.script.pop(0)


@pytest.fixture(scope="session")
def database():
    if not (OWNER and APP):
        if os.environ.get("CI"):
            pytest.fail("CI must run the database tests")
        pytest.skip("TEST_OWNER_URL and TEST_APP_URL are not set")
    with psycopg.connect(OWNER, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute("GRANT USAGE ON SCHEMA public TO sqw_app")
    store.migrate(OWNER)
    store.publish_rules(OWNER)
    return OWNER


class World:
    def __init__(self, env="development", sender=True, model=True):
        self.calendar, self.model = FakeCalendar(), FakeModel()
        self.sender = FakeSender() if sender else None
        self.now = NOW
        self.a = store.create_tenant(OWNER, name="Maple Solar", timezone="America/Toronto", contact_line="hello@maple.example",
                                     mailing_address="1 Example St, Toronto ON")
        self.b = store.create_tenant(OWNER, name="Prairie Solar", timezone="America/Edmonton", contact_line="hi@prairie.example",
                                     mailing_address="2 Example Ave, Calgary AB")
        self.settings = Settings(database_url=APP, env=env, secret_key=KEY, inbound_sms_secret="test-secret")
        self.app = create_app(self.settings, model=self.model if model else None, sender=self.sender,
                              calendar_for=lambda t: self.calendar, clock=lambda: self.now)
        self.client = TestClient(self.app)
        self.db = self.app.state.db

    def call(self, method, path, tenant=None, **kw):
        tenant = tenant or self.a
        headers = {"X-Widget-Key": tenant["widget_key"], "Authorization": "Bearer " + tenant["admin_key"]}
        return self.client.request(method, "/api/v1" + path, headers=headers | kw.pop("headers", {}), **kw)

    def estimate(self, tenant=None, **kw):
        return self.call("POST", "/estimate", tenant, json={"province": "ON", "city": "Toronto", "annual_kwh": 9304, "roof_area_m2": 100} | kw)

    def lead(self, tenant=None, **kw):
        body = {"name": "Sam Lee", "email": "sam@example.ca", "phone": "416-555-0100"} | kw
        r = self.call("POST", "/leads", tenant, json=body)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def consent(self, lead, channel, purpose, tenant=None):
        wording = next(w for w in self.call("GET", "/consent-wording", tenant).json() if (w["channel"], w["purpose"]) == (channel, purpose))
        return self.call("POST", f"/leads/{lead}/consent", tenant,
                         json={"channel": channel, "purpose": purpose, "wording_id": wording["wording_id"], "agreed": True})

    def rows(self, sql, *args):
        with psycopg.connect(OWNER, row_factory=psycopg.rows.dict_row) as conn:
            return conn.execute(sql, args).fetchall()

    def slot(self, hour_utc=15, day=7):
        return (datetime(2027, 1, day, hour_utc, tzinfo=UTC)).isoformat()


@pytest.fixture
def world(database):
    w = World()
    yield w
    w.db.close()


@pytest.fixture
def make_world(database):
    made = []

    def make(**kw):
        made.append(World(**kw))
        return made[-1]
    yield make
    for w in made:
        w.db.close()
