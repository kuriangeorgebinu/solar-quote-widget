"""HTTP API. Widget routes use the public widget key; /admin routes use the installer's secret key."""

import hmac
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app import render
from app.agent.guardrails import is_opt_out
from app.agent.runtime import Agent, Model, SessionBusy, next_booking_text
from app.config import Settings
from app.db import Database, decrypt, hash_key, load_rulebook
from app.engine.estimate import EstimateRequest, InputError, Range, estimate
from app.integrations import crm, messaging
from app.integrations.calendar import Calendar, CalendarError, GoogleCalendar, SlotTaken, available_slots, book

Money = Annotated[Decimal, Field(gt=0, le=5000, decimal_places=2)]
Rate = Annotated[Decimal, Field(ge=0, le=2, decimal_places=4)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Tenant = dict[str, Any]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EstimateIn(Body):
    province: Literal["ON", "AB", "BC"]
    city: Short | None = None
    monthly_bill: Money | None = None
    annual_kwh: Annotated[Decimal, Field(gt=0, le=200000)] | None = None
    roof_area_m2: Annotated[Decimal, Field(gt=0, le=2000)]
    target_offset: Annotated[Decimal, Field(ge=Decimal("0.1"), le=1)] = Decimal(1)
    battery_kwh: Annotated[Decimal, Field(ge=0, le=100)] = Decimal(0)
    alberta_utility: Literal["enmax", "epcor", "fortisalberta", "atco"] | None = None
    alberta_plan: Literal["unknown", "default_rate", "solar_club", "written_rate"] = "unknown"
    written_import_rate: Rate | None = None
    written_export_rate: Rate | None = None
    language: Literal["en", "fr"] = "en"

    @model_validator(mode="after")
    def one_usage_figure(self) -> "EstimateIn":
        if (self.monthly_bill is None) == (self.annual_kwh is None):
            raise ValueError("give either monthly_bill or annual_kwh")
        return self


class LeadIn(Body):
    estimate_id: UUID | None = None
    name: Short
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")] | None = None
    phone: str | None = Field(None, max_length=30)
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = None
    language: Literal["en", "fr"] = "en"

    @field_validator("phone")
    @classmethod
    def tidy_phone(cls, v: str | None) -> str | None:
        return messaging.normalise_phone(v) if v else None

    @field_validator("email")
    @classmethod
    def tidy_email(cls, v: str | None) -> str | None:
        return v.lower() if v else None

    @model_validator(mode="after")
    def reachable(self) -> "LeadIn":
        if not self.email and not self.phone:
            raise ValueError("give an email or a phone number")
        return self


class ConsentIn(Body):
    channel: Literal["sms", "email"]
    purpose: Literal["service", "marketing"]
    wording_id: Short
    agreed: Literal[True]


class OptOutIn(Body):
    channel: Literal["sms", "email"]


class BookingIn(Body):
    lead_id: UUID
    starts_at: AwareDatetime
    idempotency_key: Annotated[str, StringConstraints(min_length=8, max_length=100)]


class SessionIn(Body):
    estimate_id: UUID | None = None
    lead_id: UUID | None = None


class ChatIn(Body):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class InboundSms(Body):
    sender: str = Field(max_length=30)
    text: str = Field(max_length=2000)


def create_app(settings: Settings, *, model: Model | None = None, sender: messaging.Sender | None = None,
               calendar_for: Callable[[Tenant], Calendar | None] | None = None,
               clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> FastAPI:
    db = Database(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        db.close()

    app = FastAPI(title="Solar Quote Widget API", version="0.1.0", lifespan=lifespan,
                  docs_url=None if settings.production else "/docs", redoc_url=None,
                  openapi_url=None if settings.production else "/openapi.json")
    if settings.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.allowed_origins), allow_methods=["GET", "POST"],
                           allow_headers=["X-Widget-Key", "Content-Type"])
    app.state.db = db

    def google(tenant: Tenant) -> Calendar | None:
        if not (tenant["calendar_id"] and tenant["calendar_token"] and settings.google_client_id):
            return None
        return GoogleCalendar(tenant["calendar_id"], decrypt(settings.secret_key, tenant["calendar_token"]),
                              settings.google_client_id, settings.google_client_secret)

    get_calendar = calendar_for or google

    def find_tenant(column: Literal["widget_key", "admin_key_hash"], value: str) -> Tenant:
        with db.shared() as conn:
            row = conn.execute(f"SELECT * FROM tenants WHERE {column} = %s", (value,)).fetchone()  # noqa: S608
        if row is None:
            raise HTTPException(401, "unknown key")
        return row

    def by_widget(x_widget_key: Annotated[str, Header(max_length=100)]) -> Tenant:
        return find_tenant("widget_key", x_widget_key)

    def by_admin(authorization: Annotated[str, Header(max_length=200)]) -> Tenant:
        scheme, _, key = authorization.partition(" ")
        if scheme.lower() != "bearer" or not key:
            raise HTTPException(401, "unknown key")
        return find_tenant("admin_key_hash", hash_key(key))

    Widget, Admin = Annotated[Tenant, Depends(by_widget)], Annotated[Tenant, Depends(by_admin)]

    def need_calendar(tenant: Tenant) -> Calendar:
        calendar = get_calendar(tenant)
        if calendar is None:
            raise HTTPException(503, "no calendar is connected")
        return calendar

    def need_lead(conn: Any, lead_id: UUID) -> dict[str, Any]:
        lead = conn.execute("SELECT * FROM leads WHERE id = %s", (lead_id,)).fetchone()
        if lead is None:
            raise HTTPException(404, "not found")
        return lead

    @app.get("/healthz")
    def health() -> dict[str, str]:
        with db.shared() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok"}

    # -- estimates ------------------------------------------------------------------------
    @app.post("/api/v1/estimate", status_code=201)
    def create_estimate(body: EstimateIn, tenant: Widget) -> dict[str, Any]:
        if tenant["paused"]:
            raise HTTPException(409, "this installer has paused new estimates")
        fields = body.model_dump(exclude={"language"})
        price = Range(tenant["price_low"], tenant["price_high"]) if tenant["price_low"] else None
        today = clock().astimezone(ZoneInfo(tenant["timezone"])).date()
        try:
            request = EstimateRequest(**fields, price_per_watt=price)
            with db.shared() as conn:
                book_ = load_rulebook(conn, require_approval=settings.production)
            result = estimate(request, book_, today)
        except InputError as exc:
            raise HTTPException(422, str(exc)) from exc
        card = render.card(result, body.language)
        stored = {k: str(v) if isinstance(v, Decimal) else v for k, v in fields.items()}
        stored |= {"as_of": today.isoformat(), "price_per_watt": [str(price.low), str(price.high)] if price else None}
        with db.tenant(tenant["id"]) as conn:
            row = conn.execute(
                "INSERT INTO estimates (tenant_id, rule_version, rule_sha256, mode, request, result) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, created_at",
                (tenant["id"], result.rule_version, result.rule_sha256, result.mode, json.dumps(stored), json.dumps(card))).fetchone()
        assert row
        return {"id": row["id"], "created_at": row["created_at"], **card}

    @app.get("/api/v1/estimate/{estimate_id}")
    def read_estimate(estimate_id: UUID, tenant: Widget) -> dict[str, Any]:
        with db.tenant(tenant["id"]) as conn:
            row = conn.execute("SELECT id, created_at, result FROM estimates WHERE id = %s", (estimate_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "not found")
        return {"id": row["id"], "created_at": row["created_at"], **row["result"]}

    # -- leads and consent ----------------------------------------------------------------
    @app.post("/api/v1/leads", status_code=201)
    def create_lead(body: LeadIn, tenant: Widget) -> dict[str, Any]:
        with db.tenant(tenant["id"]) as conn:
            if body.estimate_id and not conn.execute("SELECT 1 FROM estimates WHERE id = %s", (body.estimate_id,)).fetchone():
                raise HTTPException(404, "estimate not found")
            row = conn.execute(
                "INSERT INTO leads (tenant_id, estimate_id, name, email, phone, address, language) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (tenant["id"], body.estimate_id, body.name, body.email, body.phone, body.address, body.language)).fetchone()
            assert row
            if tenant["crm_url"]:
                crm.queue_lead(conn, tenant, row)
        return {"id": row["id"]}

    @app.get("/api/v1/consent-wording")
    def consent_wording(tenant: Widget, language: Literal["en", "fr"] = "en") -> list[dict[str, str]]:
        """Show this text beside an unticked box for each item."""
        out = []
        for channel in ("sms", "email"):
            for purpose in ("service", "marketing"):
                wording_id, text = messaging.wording(tenant["name"], channel, purpose, language)  # type: ignore[arg-type]
                out.append({"channel": channel, "purpose": purpose, "wording_id": wording_id, "text": text})
        return out

    @app.post("/api/v1/leads/{lead_id}/consent", status_code=201)
    def give_consent(lead_id: UUID, body: ConsentIn, request: Request, tenant: Widget) -> dict[str, Any]:
        with db.tenant(tenant["id"]) as conn:
            lead = need_lead(conn, lead_id)
            try:
                consent_id = messaging.record_consent(
                    conn, tenant, lead, body.channel, body.purpose, body.wording_id,
                    request.client.host if request.client else None, request.headers.get("user-agent"))
            except messaging.NotAllowed as exc:
                raise HTTPException(409, str(exc)) from exc
        return {"consent_id": consent_id}

    @app.post("/api/v1/leads/{lead_id}/opt-out", status_code=204)
    def opt_out(lead_id: UUID, body: OptOutIn, tenant: Widget) -> None:
        with db.tenant(tenant["id"]) as conn:
            lead = need_lead(conn, lead_id)
            try:
                messaging.withdraw(conn, tenant["id"], body.channel, messaging.contact_of(lead, body.channel), "widget")
            except messaging.NotAllowed as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/webhooks/sms/{widget_key}")
    async def inbound_sms(widget_key: str, request: Request, x_signature: Annotated[str, Header()]) -> dict[str, bool]:
        """Provider-neutral. Signed with INBOUND_SMS_SECRET, so nobody else can opt people out."""
        raw = await request.body()
        expected = hmac.new(settings.inbound_sms_secret.encode(), raw, sha256).hexdigest()
        if not settings.inbound_sms_secret or not hmac.compare_digest(expected.encode(), x_signature.encode()):
            raise HTTPException(401, "bad signature")
        try:
            body = InboundSms.model_validate_json(raw)
            contact = messaging.normalise_phone(body.sender)
        except ValueError as exc:
            raise HTTPException(422, "bad message") from exc
        tenant = find_tenant("widget_key", widget_key)
        stopped = is_opt_out(body.text)
        if stopped:
            with db.tenant(tenant["id"]) as conn:
                messaging.withdraw(conn, tenant["id"], "sms", contact, "sms_reply")
        return {"stopped": stopped}

    # -- booking --------------------------------------------------------------------------
    @app.get("/api/v1/availability")
    def availability(tenant: Widget, first: Annotated[date | None, Query(alias="from")] = None,
                     days: Annotated[int, Query(ge=1, le=14)] = 7) -> dict[str, Any]:
        now, zone = clock(), ZoneInfo(tenant["timezone"])
        try:
            slots = available_slots(db, tenant, need_calendar(tenant), first or now.astimezone(zone).date(), days, now)
        except CalendarError as exc:
            raise HTTPException(503, "the calendar is not available") from exc
        return {"timezone": tenant["timezone"], "slots": [
            {"starts_at": s.astimezone(zone).isoformat(), "ends_at": e.astimezone(zone).isoformat()} for s, e in slots]}

    @app.post("/api/v1/bookings", status_code=201)
    def create_booking(body: BookingIn, tenant: Widget, response: Response) -> dict[str, Any]:
        calendar = need_calendar(tenant)
        with db.tenant(tenant["id"]) as conn:
            lead = need_lead(conn, body.lead_id)
        try:
            done = book(db, tenant, calendar, lead, body.starts_at, "widget:" + body.idempotency_key, clock())
        except SlotTaken as exc:
            raise HTTPException(409, str(exc)) from exc
        except CalendarError as exc:
            raise HTTPException(503, "the calendar is not available") from exc
        sent = {}
        if done.repeated:
            response.status_code = 200
        else:
            for channel in ("sms", "email"):   # only where service consent is on record
                try:
                    with db.tenant(tenant["id"]) as conn:
                        when = next_booking_text(conn, tenant, lead)
                        sent[channel] = messaging.send_template(conn, tenant, lead, channel, "booking_confirmation", sender, when)
                except messaging.NotAllowed:
                    sent[channel] = "not_sent"
        zone = ZoneInfo(tenant["timezone"])
        return {"id": done.id, "starts_at": done.starts_at.astimezone(zone).isoformat(),
                "ends_at": done.ends_at.astimezone(zone).isoformat(), "messages": sent}

    # -- agent ----------------------------------------------------------------------------
    @app.post("/api/v1/agent/sessions", status_code=201)
    def start_session(body: SessionIn, tenant: Widget) -> dict[str, Any]:
        with db.tenant(tenant["id"]) as conn:
            if body.lead_id:
                need_lead(conn, body.lead_id)
            if body.estimate_id and not conn.execute("SELECT 1 FROM estimates WHERE id = %s", (body.estimate_id,)).fetchone():
                raise HTTPException(404, "estimate not found")
            row = conn.execute("INSERT INTO agent_sessions (tenant_id, estimate_id, lead_id) VALUES (%s, %s, %s) RETURNING id",
                               (tenant["id"], body.estimate_id, body.lead_id)).fetchone()
        assert row
        return {"id": row["id"]}

    @app.post("/api/v1/agent/sessions/{session_id}/messages")
    def chat(session_id: UUID, body: ChatIn, tenant: Widget) -> dict[str, Any]:
        if model is None:
            raise HTTPException(503, "no language model is set up")
        try:
            turn = Agent(db, tenant, get_calendar(tenant), model, sender, clock).turn(session_id, body.text)
        except KeyError as exc:
            raise HTTPException(404, "not found") from exc
        except SessionBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"text": turn.text, "cards": turn.cards}

    # -- installer ------------------------------------------------------------------------
    def csv_file(text: str, name: str) -> Response:
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    @app.get("/api/v1/admin/leads.csv")
    def leads_csv(tenant: Admin) -> Response:
        with db.tenant(tenant["id"]) as conn:
            rows = conn.execute(
                "SELECT l.id, l.created_at, l.name, l.email, l.phone, l.address, l.language, l.status, l.qualification, "
                "e.id AS estimate_id, e.rule_version, (SELECT max(starts_at) FROM bookings b WHERE b.lead_id = l.id "
                "AND b.status = 'confirmed') AS booked_for FROM leads l LEFT JOIN estimates e ON e.id = l.estimate_id "
                "ORDER BY l.created_at DESC").fetchall()
        for r in rows:
            r["qualification"] = json.dumps(r["qualification"], sort_keys=True)
        columns = ["id", "created_at", "name", "email", "phone", "address", "language", "status", "booked_for", "qualification",
                   "estimate_id", "rule_version"]
        return csv_file(crm.to_csv(rows, columns), "leads.csv")

    @app.get("/api/v1/admin/estimates.csv")
    def estimates_csv(tenant: Admin) -> Response:
        with db.tenant(tenant["id"]) as conn:
            rows = conn.execute("SELECT id, created_at, mode, rule_version, request, result FROM estimates "
                                "ORDER BY created_at DESC").fetchall()
        for r in rows:
            r |= {k: r["request"].get(k) for k in ("province", "city", "monthly_bill", "annual_kwh", "roof_area_m2")}
            r["label"] = r["result"]["label"]
            r["system_size"] = next((x["text"] for x in r["result"]["rows"] if x["key"] == "size"), "")
        columns = ["id", "created_at", "label", "mode", "rule_version", "province", "city", "monthly_bill", "annual_kwh",
                   "roof_area_m2", "system_size"]
        return csv_file(crm.to_csv(rows, columns), "estimates.csv")

    @app.post("/api/v1/admin/leads/{lead_id}/push", status_code=202)
    def push_lead(lead_id: UUID, tenant: Admin) -> dict[str, str]:
        if not tenant["crm_url"]:
            raise HTTPException(409, "no CRM webhook is set up")
        with db.tenant(tenant["id"]) as conn:
            return {"delivery_id": crm.queue_lead(conn, tenant, need_lead(conn, lead_id))}

    return app


def from_env() -> FastAPI:
    """Used by uvicorn: `uvicorn app.api:from_env --factory`."""
    return create_app(Settings.from_env())
