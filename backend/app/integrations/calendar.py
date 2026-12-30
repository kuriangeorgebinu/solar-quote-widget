"""Google Calendar over its REST API, and the booking flow."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from psycopg.errors import ExclusionViolation, UniqueViolation

from app.db import Database

MIN_NOTICE = timedelta(hours=24)
HORIZON_DAYS = 30
Busy = list[tuple[datetime, datetime]]


class CalendarError(Exception):
    pass


class SlotTaken(Exception):
    pass


class Calendar(Protocol):
    def busy(self, start: datetime, end: datetime) -> Busy: ...
    def create(self, event_id: str, start: datetime, end: datetime, summary: str, description: str) -> None: ...
    def delete(self, event_id: str) -> None: ...


class GoogleCalendar:
    API = "https://www.googleapis.com/calendar/v3"
    TOKEN = "https://oauth2.googleapis.com/token"

    def __init__(self, calendar_id: str, refresh_token: str, client_id: str, client_secret: str,
                 http: httpx.Client | None = None):
        self.calendar_id, self._refresh = calendar_id, refresh_token
        self._client_id, self._client_secret = client_id, client_secret
        self._http = http or httpx.Client(timeout=10)
        self._token, self._expires = "", datetime.min.replace(tzinfo=UTC)

    def _request(self, method: str, url: str, ok: tuple[int, ...] = (200,), **kw: Any) -> httpx.Response:
        try:
            if datetime.now(UTC) >= self._expires:
                r = self._http.post(self.TOKEN, data={
                    "grant_type": "refresh_token", "refresh_token": self._refresh,
                    "client_id": self._client_id, "client_secret": self._client_secret})
                if r.status_code != 200:
                    raise CalendarError(f"Google sign-in failed ({r.status_code})")
                body = r.json()
                self._token = body["access_token"]
                self._expires = datetime.now(UTC) + timedelta(seconds=int(body.get("expires_in", 3600)) - 60)
            r = self._http.request(method, url, headers={"Authorization": f"Bearer {self._token}"}, **kw)
        except httpx.HTTPError as exc:
            raise CalendarError(f"Google Calendar did not answer: {type(exc).__name__}") from exc
        if r.status_code not in ok:
            raise CalendarError(f"Google Calendar error {r.status_code}")
        return r

    def busy(self, start: datetime, end: datetime) -> Busy:
        body = self._request("POST", f"{self.API}/freeBusy", json={
            "timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": self.calendar_id}]}).json()
        found = body["calendars"].get(self.calendar_id, {"errors": ["missing"]})
        if found.get("errors"):   # an unreadable calendar must never look free
            raise CalendarError("Google could not read this calendar")
        return [(datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"])) for b in found["busy"]]

    def _events(self) -> str:
        return f"{self.API}/calendars/{quote(self.calendar_id, safe='')}/events"

    def create(self, event_id: str, start: datetime, end: datetime, summary: str, description: str) -> None:
        # We choose the id, so a retry of the same booking gets 409 instead of a second event.
        self._request("POST", self._events(), ok=(200, 409), params={"sendUpdates": "none"}, json={
            "id": event_id, "summary": summary, "description": description,
            "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}})

    def delete(self, event_id: str) -> None:
        self._request("DELETE", f"{self._events()}/{event_id}", ok=(200, 204, 404, 410))


def day_slots(tenant: dict[str, Any], day: date) -> Busy:
    """Weekday slots in the installer's own wall-clock time."""
    if day.weekday() >= 5:
        return []
    zone, step = ZoneInfo(tenant["timezone"]), timedelta(minutes=tenant["slot_minutes"])
    start = datetime.combine(day, time(tenant["open_hour"]))
    close = datetime.combine(day, time()) + timedelta(hours=tenant["close_hour"])
    slots = []
    while start + step <= close:
        begins = start.replace(tzinfo=zone).astimezone(UTC)
        slots.append((begins, begins + step))
        start += step
    return slots


def _overlaps(slot: tuple[datetime, datetime], busy: Busy) -> bool:
    return any(slot[0] < end and start < slot[1] for start, end in busy)


def _lock_bookings(conn: Any, tenant_id: UUID) -> None:
    """One booking write at a time per installer. Two transactions that touch the overlap
    constraint together can deadlock, and one caller would get a server error."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(tenant_id),))


def _expire_abandoned(conn: Any) -> None:
    conn.execute("UPDATE bookings SET status = 'failed', idempotency_key = idempotency_key || ':' || id "
                 "WHERE status = 'pending' AND created_at < now() - interval '10 minutes'")


def available_slots(db: Database, tenant: dict[str, Any], calendar: Calendar, first: date, days: int,
                    now: datetime) -> Busy:
    today = now.astimezone(ZoneInfo(tenant["timezone"])).date()
    wanted = [first + timedelta(days=i) for i in range(days)]
    slots = [s for d in wanted if today <= d <= today + timedelta(days=HORIZON_DAYS) for s in day_slots(tenant, d)
             if s[0] >= now + MIN_NOTICE]
    if not slots:
        return []
    busy = calendar.busy(slots[0][0], slots[-1][1])
    with db.tenant(tenant["id"]) as conn:
        _lock_bookings(conn, tenant["id"])
        _expire_abandoned(conn)
        busy += [(r["starts_at"], r["ends_at"]) for r in conn.execute(
            "SELECT starts_at, ends_at FROM bookings WHERE status IN ('pending', 'confirmed') AND ends_at > %s",
            (slots[0][0],))]
    return [s for s in slots if not _overlaps(s, busy)]


@dataclass(frozen=True)
class Booking:
    id: UUID
    starts_at: datetime
    ends_at: datetime
    repeated: bool = False


def book(db: Database, tenant: dict[str, Any], calendar: Calendar, lead: dict[str, Any], start: datetime,
         idempotency_key: str, now: datetime) -> Booking:
    """Hold the slot in Postgres, re-check Google, create the event, then confirm.

    The hold comes first, so two people asking at the same moment cannot both pass the check.
    """
    start = start.astimezone(UTC)
    local_day = start.astimezone(ZoneInfo(tenant["timezone"])).date()
    slot = next((s for s in day_slots(tenant, local_day) if s[0] == start), None)
    too_far = local_day > now.astimezone(ZoneInfo(tenant["timezone"])).date() + timedelta(days=HORIZON_DAYS)
    if slot is None or start < now + MIN_NOTICE or too_far:
        raise SlotTaken("that time is not offered")

    def earlier() -> Booking | None:
        with db.tenant(tenant["id"]) as conn:
            row = conn.execute("SELECT * FROM bookings WHERE idempotency_key = %s", (idempotency_key,)).fetchone()
        if row is None:
            return None
        if row["status"] == "confirmed" and row["starts_at"] == start and row["lead_id"] == lead["id"]:
            return Booking(row["id"], row["starts_at"], row["ends_at"], repeated=True)
        raise SlotTaken("this request was already used")

    if found := earlier():
        return found
    try:
        with db.tenant(tenant["id"]) as conn:
            _lock_bookings(conn, tenant["id"])
            _expire_abandoned(conn)
            row = conn.execute(
                "INSERT INTO bookings (tenant_id, lead_id, starts_at, ends_at, status, idempotency_key) "
                "VALUES (%s, %s, %s, %s, 'pending', %s) RETURNING id",
                (tenant["id"], lead["id"], slot[0], slot[1], idempotency_key)).fetchone()
    except ExclusionViolation as exc:
        raise SlotTaken("that time was just taken") from exc
    except UniqueViolation as exc:
        if found := earlier():
            return found
        raise SlotTaken("this person already has a booking") from exc
    assert row
    booking_id, event_id = row["id"], row["id"].hex   # hex fits Google's id alphabet

    def finish(status: str) -> int:
        with db.tenant(tenant["id"]) as conn:
            _lock_bookings(conn, tenant["id"])
            if status == "confirmed":
                return conn.execute("UPDATE bookings SET status = 'confirmed', event_id = %s "
                                    "WHERE id = %s AND status = 'pending'", (event_id, booking_id)).rowcount
            # A failed try gives its key back, so the same request can be sent again.
            return conn.execute("UPDATE bookings SET status = 'failed', idempotency_key = idempotency_key || ':' || id "
                                "WHERE id = %s AND status = 'pending'", (booking_id,)).rowcount

    created = False
    try:
        if _overlaps(slot, calendar.busy(*slot)):
            raise SlotTaken("that time was just taken")
        created = True
        contact = " / ".join(c for c in (lead["phone"], lead["email"]) if c)
        calendar.create(event_id, *slot, f"Site assessment: {lead['name']}",
                        f"{contact}\n{lead['address'] or ''}\nBooked through the solar quote widget.")
        if not finish("confirmed"):
            raise SlotTaken("the booking took too long and the hold ended")
    except BaseException:
        finish("failed")
        if created:   # the event may exist even if Google timed out
            try:
                calendar.delete(event_id)
            except CalendarError:
                pass
        raise
    with db.tenant(tenant["id"]) as conn:
        conn.execute("UPDATE leads SET status = 'booked' WHERE id = %s", (lead["id"],))
    return Booking(booking_id, *slot)
