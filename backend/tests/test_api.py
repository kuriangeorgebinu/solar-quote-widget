import hmac
import json
import threading
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import httpx
import psycopg
import pytest

from app import db as store
from app.integrations import crm
from app.integrations.calendar import CalendarError, GoogleCalendar, day_slots
from tests.conftest import APP, KEY, OWNER


# -- estimates ------------------------------------------------------------------------------
def test_estimate_is_labelled_and_stores_its_rule(world):
    r = world.estimate()
    assert r.status_code == 201
    body = r.json()
    assert body["label"] == "Ballpark estimate — not a quote." and body["rule_version"] == "ON-2026.11.1"
    assert [p["key"] for p in body["paths"]] == ["on_rebate", "on_net_metering"]
    cost = next(x for x in body["paths"][0]["rows"] if x["key"] == "cost")
    assert cost["text"] == "$19,400 to $28,000"
    assert world.call("GET", f"/estimate/{body['id']}").json() == body
    row = world.rows("SELECT * FROM estimates WHERE id = %s", body["id"])[0]
    assert row["rule_version"] == "ON-2026.11.1" and len(row["rule_sha256"]) == 64
    assert row["request"]["annual_kwh"] == "9304" and row["request"]["as_of"] == "2027-01-05"


def test_french_label(world):
    assert world.estimate(language="fr").json()["label"].startswith("Estimation approximative")


@pytest.mark.parametrize("bad", [
    {"annual_kwh": None}, {"monthly_bill": 150}, {"roof_area_m2": 0}, {"province": "QC"}, {"as_of": "2020-01-01"},
    {"rule_version": "x"}, {"annual_kwh": "NaN"}, {"annual_kwh": "Infinity"}, {"province": "AB", "alberta_plan": "written_rate"}])
def test_bad_input_is_refused(world, bad):
    assert world.estimate(**bad).status_code == 422


def test_installer_prices_and_pause(world):
    with psycopg.connect(OWNER) as conn:
        conn.execute("UPDATE tenants SET price_low = 2, price_high = 3 WHERE id = %s", (world.a["id"],))
    cost = world.estimate().json()["paths"][0]["rows"][0]["text"]
    assert cost == "$16,000 to $24,000"
    with psycopg.connect(OWNER) as conn:
        conn.execute("UPDATE tenants SET paused = true WHERE id = %s", (world.a["id"],))
    assert world.estimate().status_code == 409


def test_stale_rule_shows_no_figures(world):
    world.now = datetime(2027, 4, 2, 15, tzinfo=UTC)
    body = world.estimate().json()
    assert body["mode"] == "booking_only" and body["paths"] == [] and body["rows"] == []
    assert body["rule_version"] == "ON-2026.11.1"


def test_production_ignores_rules_nobody_approved(make_world):
    world = make_world(env="production")
    assert world.estimate(province="BC", city="Vancouver").json()["mode"] == "booking_only"
    with psycopg.connect(OWNER) as conn:
        conn.execute("INSERT INTO rule_approvals (version_id, approved_by) VALUES ('BC-2026.07.1', 'test person')")
    assert world.estimate(province="BC", city="Vancouver").json()["mode"] == "ballpark"
    assert world.client.get("/docs").status_code == 404


@pytest.mark.parametrize("sql", [
    "UPDATE rule_versions SET payload = '{}'", "DELETE FROM rule_versions", "TRUNCATE rule_versions CASCADE",
    "UPDATE estimates SET rule_version = 'x'", "DELETE FROM consent_events", "UPDATE consent_events SET action = 'granted'"])
def test_database_refuses_to_change_permanent_rows(world, sql):
    world.estimate()
    world.consent(world.lead(), "email", "service")
    with pytest.raises(psycopg.errors.RestrictViolation), psycopg.connect(OWNER) as conn:   # even as the owner
        conn.execute(sql)


# -- keys and tenant isolation --------------------------------------------------------------
def test_keys_are_required(world):
    assert world.client.post("/api/v1/estimate", json={}).status_code == 422
    assert world.call("GET", f"/estimate/{uuid4()}", headers={"X-Widget-Key": "nope"}).status_code == 401
    # The public widget key must not open installer routes
    assert world.call("GET", "/admin/leads.csv", headers={"Authorization": "Bearer " + world.a["widget_key"]}).status_code == 401


def test_installers_cannot_see_each_other(world):
    est, lead = world.estimate().json()["id"], world.lead()
    b = world.b
    assert world.call("GET", f"/estimate/{est}", b).status_code == 404
    assert world.consent(lead, "email", "service", b).status_code == 404
    assert world.call("POST", "/leads", b, json={"name": "X", "email": "x@y.ca", "estimate_id": est}).status_code == 404
    assert world.call("POST", "/bookings", b, json={"lead_id": lead, "starts_at": world.slot(), "idempotency_key": "k" * 8}).status_code == 404
    assert world.call("POST", "/agent/sessions", b, json={"lead_id": lead}).status_code == 404
    assert world.call("POST", f"/admin/leads/{lead}/push", b).status_code in (404, 409)
    assert "Sam Lee" not in world.call("GET", "/admin/leads.csv", b).text


def test_row_level_security_holds_without_a_where_clause(world):
    world.lead()
    with psycopg.connect(APP) as conn:
        assert conn.execute("SELECT count(*) FROM leads").fetchone()[0] == 0
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (world.b["id"],))
        assert conn.execute("SELECT count(*) FROM leads").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("INSERT INTO leads (tenant_id, name, email) VALUES (%s, 'X', 'x@y.ca')", (world.a["id"],))


# -- consent and messages -------------------------------------------------------------------
def book(world, lead, start=None, key=None, tenant=None):
    return world.call("POST", "/bookings", tenant, json={"lead_id": lead, "starts_at": start or world.slot(), "idempotency_key": key or str(uuid4())})


def test_no_consent_means_no_message(world):
    r = book(world, world.lead())
    assert r.status_code == 201 and r.json()["messages"] == {"sms": "not_sent", "email": "not_sent"}
    assert world.sender.sent == []


def test_consent_is_recorded_in_full_and_scoped(world):
    lead = world.lead()
    assert world.consent(lead, "email", "service").status_code == 201
    row = world.rows("SELECT * FROM consent_events WHERE lead_id = %s", lead)[0]
    assert "Maple Solar may contact me by email about the estimate and consultation" in row["wording"]
    assert (row["contact"], row["action"], row["method"]) == ("sam@example.ca", "granted", "widget_checkbox")
    assert row["created_at"] and row["ip"] and row["user_agent"]
    assert book(world, lead).json()["messages"] == {"sms": "not_sent", "email": "sent"}
    channel, to, subject, text = world.sender.sent[0]
    assert (channel, to) == ("email", "sam@example.ca")
    assert "2027-01-07 10:00" in text and "1 Example St" in text and "STOP" in text
    # Service consent does not cover marketing
    from app.integrations import messaging
    with world.db.tenant(world.a["id"]) as conn, pytest.raises(messaging.NotAllowed, match="marketing"):
        t = conn.execute("SELECT * FROM tenants WHERE id = %s", (world.a["id"],)).fetchone()
        full = conn.execute("SELECT * FROM leads WHERE id = %s", (lead,)).fetchone()
        messaging.send_template(conn, t, full, "email", "quote_follow_up", world.sender)


def test_unticked_box_or_old_wording_is_not_consent(world):
    lead = world.lead()
    body = {"channel": "sms", "purpose": "marketing", "wording_id": "marketing.sms.en.2026-12-30", "agreed": False}
    assert world.call("POST", f"/leads/{lead}/consent", json=body).status_code == 422
    assert world.call("POST", f"/leads/{lead}/consent", json=body | {"agreed": True, "wording_id": "old"}).status_code == 409


def sms(world, text, secret="test-secret"):
    raw = json.dumps({"sender": "+1 (416) 555-0100", "text": text}).encode()
    return world.client.post(f"/api/v1/webhooks/sms/{world.a['widget_key']}", content=raw,
                             headers={"X-Signature": hmac.new(secret.encode(), raw, sha256).hexdigest()})


def test_stop_ends_sms_at_once_for_every_lead_with_that_number(world):
    first, second = world.lead(), world.lead(name="Sam L")
    for lead in (first, second):
        world.consent(lead, "sms", "service")
        world.consent(lead, "email", "service")
    assert sms(world, "STOP", secret="wrong").status_code == 401
    assert sms(world, " Stop. ").json() == {"stopped": True}
    assert book(world, second).json()["messages"] == {"sms": "not_sent", "email": "sent"}


def test_without_a_provider_messages_are_held(make_world):
    world = make_world(sender=False)
    lead = world.lead()
    world.consent(lead, "email", "service")
    assert book(world, lead).json()["messages"]["email"] == "held_no_provider"


# -- booking --------------------------------------------------------------------------------
def test_availability_uses_local_hours_and_skips_busy_times(world):
    world.calendar.outside = [(datetime(2027, 1, 7, 15, 30, tzinfo=UTC), datetime(2027, 1, 7, 16, 30, tzinfo=UTC))]
    slots = [s["starts_at"] for s in world.call("GET", "/availability?from=2027-01-06&days=5").json()["slots"]]
    assert slots[0] == "2027-01-06T10:00:00-05:00"          # 24 hours' notice
    assert "2027-01-07T09:00:00-05:00" in slots
    assert "2027-01-07T10:00:00-05:00" not in slots and "2027-01-07T11:00:00-05:00" not in slots
    assert not any(s.startswith(("2027-01-09", "2027-01-10")) for s in slots)   # weekend


def test_slots_follow_the_clock_change():
    tenant = {"timezone": "America/Toronto", "slot_minutes": 60, "open_hour": 9, "close_hour": 17}
    assert day_slots(tenant, date(2027, 3, 12))[0][0].hour == 14     # 9:00 EST
    assert day_slots(tenant, date(2027, 3, 15))[0][0].hour == 13     # 9:00 EDT
    assert len(day_slots(tenant, date(2027, 3, 15))) == 8


def test_same_slot_is_booked_once_and_retry_is_safe(world):
    one, two = world.lead(), world.lead(name="Pat")
    first = book(world, one, key="same-key-1")
    again = book(world, one, key="same-key-1")
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    assert book(world, two).status_code == 409
    assert book(world, two, key="same-key-1").status_code == 409       # someone else's key
    assert book(world, one, start=world.slot(16)).status_code == 409   # one live booking per person
    assert len(world.calendar.events) == 1


def test_simultaneous_requests_cannot_double_book(world):
    leads = [world.lead(name=f"P{i}") for i in range(8)]
    gate, codes = threading.Barrier(8), []

    def go(lead):
        gate.wait()
        codes.append(book(world, lead).status_code)
    threads = [threading.Thread(target=go, args=(x,)) for x in leads]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [201] + [409] * 7 and len(world.calendar.events) == 1


def test_database_itself_refuses_overlapping_bookings(world):
    """Even code that skips every check cannot store two live bookings that overlap."""
    start = datetime.fromisoformat(world.slot())
    sql = ("INSERT INTO bookings (tenant_id, lead_id, starts_at, ends_at, status, idempotency_key) "
           "VALUES (%s, %s, %s, %s, 'confirmed', %s)")
    leads = [world.lead(), world.lead(name="Pat"), world.lead(name="Kim")]
    with world.db.tenant(world.a["id"]) as conn:
        conn.execute(sql, (world.a["id"], leads[0], start, start + timedelta(hours=1), "a"))
    with pytest.raises(psycopg.errors.ExclusionViolation), world.db.tenant(world.a["id"]) as conn:
        conn.execute(sql, (world.a["id"], leads[1], start + timedelta(minutes=30), start + timedelta(minutes=90), "b"))
    with world.db.tenant(world.a["id"]) as conn:   # back to back is fine
        conn.execute(sql, (world.a["id"], leads[2], start + timedelta(hours=1), start + timedelta(hours=2), "c"))


def test_event_added_in_google_meanwhile_blocks_the_slot(world):
    start = datetime.fromisoformat(world.slot())
    world.calendar.outside = [(start, start + timedelta(hours=1))]
    lead = world.lead()
    assert book(world, lead, key="retry-key").status_code == 409
    world.calendar.outside = []
    assert book(world, lead, key="retry-key").status_code == 201       # the hold was released


def test_calendar_failure_leaves_nothing_behind(world):
    lead = world.lead()
    world.calendar.fail_create = True
    assert book(world, lead, key="retry-key").status_code == 503
    assert world.calendar.events == {}
    world.calendar.fail_create = False
    assert book(world, lead, key="retry-key").status_code == 201


@pytest.mark.parametrize("start", ["2027-01-05T18:00:00+00:00", "2027-01-07T15:20:00+00:00", "2027-01-09T15:00:00+00:00",
                                   "2027-01-07T03:00:00+00:00", "2027-06-01T15:00:00+00:00"])
def test_times_not_on_offer_are_refused(world, start):
    assert book(world, world.lead(), start=start).status_code == 409


def test_google_client_requests():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if request.url.path.endswith("/freeBusy"):
            return httpx.Response(200, json={"calendars": {"team@maple.example": {"busy": [
                {"start": "2027-01-07T15:00:00Z", "end": "2027-01-07T16:00:00Z"}]}}})
        return httpx.Response(409)
    g = GoogleCalendar("team@maple.example", "r", "id", "secret", httpx.Client(transport=httpx.MockTransport(handler)))
    start = datetime(2027, 1, 7, 15, tzinfo=UTC)
    assert g.busy(start, start + timedelta(hours=1)) == [(start, start + timedelta(hours=1))]
    g.create("abc123", start, start + timedelta(hours=1), "S", "D")     # 409 means our own retry already made it
    assert [c.url.host for c in calls].count("oauth2.googleapis.com") == 1
    assert calls[-1].url.raw_path.startswith(b"/calendar/v3/calendars/team%40maple.example/events?")
    assert json.loads(calls[-1].content)["id"] == "abc123"


def test_unreadable_google_calendar_is_never_treated_as_free():
    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "t"})
        return httpx.Response(200, json={"calendars": {"c": {"errors": [{"reason": "notFound"}], "busy": []}}})
    g = GoogleCalendar("c", "r", "id", "s", httpx.Client(transport=httpx.MockTransport(handler)))
    now = datetime(2027, 1, 7, tzinfo=UTC)
    with pytest.raises(CalendarError):
        g.busy(now, now + timedelta(hours=1))


# -- CRM ------------------------------------------------------------------------------------
def test_csv_is_safe_to_open_in_a_spreadsheet(world):
    world.lead(name='=HYPERLINK("http://evil","x")', address="12 Main, Unit 4")
    text = world.call("GET", "/admin/leads.csv").text
    assert "\"'=HYPERLINK" in text and "'+14165550100" in text and '"12 Main, Unit 4"' in text
    world.estimate()
    assert "Ballpark estimate — not a quote." in world.call("GET", "/admin/estimates.csv").text


def test_webhook_is_queued_signed_and_retried(world):
    with psycopg.connect(OWNER) as conn:
        conn.execute("UPDATE tenants SET crm_url = 'https://crm.example/hook', crm_secret = %s WHERE id = %s",
                     (store.encrypt(KEY, "shh"), world.a["id"]))
    est = world.estimate().json()["id"]
    lead = world.lead(estimate_id=est)
    tenant = world.rows("SELECT * FROM tenants WHERE id = %s", world.a["id"])[0]
    seen = []

    def down(*a):
        raise RuntimeError("down")
    assert crm.deliver_due(world.db, tenant, KEY, down) == 0
    row = world.rows("SELECT * FROM crm_deliveries WHERE lead_id = %s", lead)[0]
    assert (row["status"], row["attempts"], row["last_error"]) == ("queued", 1, "down") and row["next_try_at"] > row["created_at"]
    with psycopg.connect(OWNER) as conn:
        conn.execute("UPDATE crm_deliveries SET next_try_at = now()")
    assert crm.deliver_due(world.db, tenant, KEY, lambda *a: seen.append(a)) == 1
    assert seen[0][:2] == ("https://crm.example/hook", "shh")
    assert seen[0][3]["lead"]["name"] == "Sam Lee" and seen[0][3]["estimate"]["rule_version"] == "ON-2026.11.1"
    assert crm.deliver_due(world.db, tenant, KEY, lambda *a: seen.append(a)) == 0


def test_webhook_signature_covers_time_and_body(monkeypatch):
    monkeypatch.setattr(crm.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("8.8.8.8", 443))])
    got = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: got.append(r) or httpx.Response(200)))
    crm.post_signed("https://crm.example/hook?a=1", "shh", "d1", {"x": 1}, http)
    r = got[0]
    assert r.url.host == "8.8.8.8" and r.headers["host"] == "crm.example" and r.extensions["sni_hostname"] == "crm.example"
    assert r.headers["x-sqw-signature"] == hmac.new(b"shh", r.headers["x-sqw-timestamp"].encode() + b"." + r.content, sha256).hexdigest()


@pytest.mark.parametrize("url,ip", [
    ("http://crm.example", "8.8.8.8"), ("https://a:b@crm.example", "8.8.8.8"), ("https://crm.example", "127.0.0.1"),
    ("https://crm.example", "169.254.169.254"), ("https://crm.example", "10.0.0.4"), ("https://crm.example", "::1")])
def test_webhook_cannot_reach_our_own_network(monkeypatch, url, ip):
    monkeypatch.setattr(crm.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 443))])
    with pytest.raises(crm.BadUrl):
        crm.public_address(url)
