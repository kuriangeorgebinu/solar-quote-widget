-- Owned by the migration role. The API connects as sqw_app, which owns nothing and so is
-- always subject to row-level security.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE tenants (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name            text NOT NULL,
    widget_key      text NOT NULL UNIQUE,         -- public: sits in the embed snippet
    admin_key_hash  text NOT NULL UNIQUE,         -- sha256 of the dashboard key
    timezone        text NOT NULL,
    contact_line    text NOT NULL,                -- phone or email shown to homeowners
    mailing_address text,                         -- CASL requires it in every message
    price_low       numeric(6,2),                 -- installer's own $/W
    price_high      numeric(6,2),
    open_hour       smallint NOT NULL DEFAULT 9  CHECK (open_hour BETWEEN 0 AND 23),
    close_hour      smallint NOT NULL DEFAULT 17 CHECK (close_hour BETWEEN 1 AND 24),
    slot_minutes    smallint NOT NULL DEFAULT 60 CHECK (slot_minutes IN (30, 60, 90, 120)),
    paused          boolean NOT NULL DEFAULT false,
    calendar_id     text,
    calendar_token  bytea,                        -- encrypted Google refresh token
    crm_url         text,
    crm_secret      bytea,                        -- encrypted signing secret
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK ((price_low IS NULL) = (price_high IS NULL) AND price_low <= price_high AND close_hour > open_hour)
);

CREATE TABLE rule_versions (
    version_id     text PRIMARY KEY,
    province       text NOT NULL,
    effective_from date NOT NULL,
    effective_to   date,
    payload        jsonb NOT NULL,
    sha256         text NOT NULL,
    published_at   timestamptz NOT NULL DEFAULT now()
);
-- Approvals and withdrawals sit beside a version, so the version itself is never touched.
CREATE TABLE rule_approvals (
    version_id  text PRIMARY KEY REFERENCES rule_versions,
    approved_by text NOT NULL,
    approved_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE rule_withdrawals (
    version_id   text PRIMARY KEY REFERENCES rule_versions,
    reason       text NOT NULL,
    withdrawn_at timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are permanent: % refused', TG_TABLE_NAME, TG_OP USING ERRCODE = 'restrict_violation';
END $$;

CREATE TABLE estimates (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants,
    rule_version text NOT NULL,                   -- 'none' when no rule was in force
    rule_sha256  text,
    mode         text NOT NULL CHECK (mode IN ('ballpark', 'booking_only')),
    request      jsonb NOT NULL,
    result       jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    CHECK (mode = 'booking_only' OR rule_sha256 IS NOT NULL)
);

CREATE TABLE leads (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants,
    estimate_id   uuid,
    name          text NOT NULL,
    email         text,
    phone         text,                           -- E.164
    address       text,
    language      text NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'fr')),
    qualification jsonb NOT NULL DEFAULT '{}',
    status        text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'booked', 'declined', 'needs_person')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, estimate_id) REFERENCES estimates (tenant_id, id),
    CHECK (email IS NOT NULL OR phone IS NOT NULL)
);

-- Append-only log. The newest row for a contact, channel and purpose is the current state.
-- Keyed on the contact, not the lead: a STOP holds across leads until the person ticks the box again.
CREATE TABLE consent_events (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id    uuid NOT NULL REFERENCES tenants,
    lead_id      uuid,
    channel      text NOT NULL CHECK (channel IN ('sms', 'email')),
    contact      text NOT NULL,
    purpose      text NOT NULL CHECK (purpose IN ('service', 'marketing')),
    action       text NOT NULL CHECK (action IN ('granted', 'withdrawn')),
    wording_id   text,
    wording      text,                            -- exactly what the person agreed to
    method       text NOT NULL,
    ip           text,
    user_agent   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads (tenant_id, id),
    CHECK (action = 'withdrawn' OR (wording IS NOT NULL AND lead_id IS NOT NULL))
);
CREATE INDEX ON consent_events (tenant_id, channel, contact, purpose, id DESC);

CREATE TABLE bookings (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL REFERENCES tenants,
    lead_id         uuid NOT NULL,
    starts_at       timestamptz NOT NULL,
    ends_at         timestamptz NOT NULL,
    status          text NOT NULL CHECK (status IN ('pending', 'confirmed', 'failed', 'cancelled')),
    idempotency_key text NOT NULL,
    event_id        text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads (tenant_id, id),
    UNIQUE (tenant_id, idempotency_key),
    CHECK (ends_at > starts_at),
    -- The database itself refuses two live bookings that overlap.
    CONSTRAINT no_double_booking EXCLUDE USING gist (tenant_id WITH =, tstzrange(starts_at, ends_at) WITH &&)
        WHERE (status IN ('pending', 'confirmed'))
);

CREATE UNIQUE INDEX one_live_booking_per_lead ON bookings (tenant_id, lead_id) WHERE status IN ('pending', 'confirmed');

CREATE TABLE messages (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants,
    lead_id    uuid NOT NULL,
    channel    text NOT NULL CHECK (channel IN ('sms', 'email')),
    template   text NOT NULL,
    purpose    text NOT NULL,
    recipient  text NOT NULL,
    subject    text,
    body       text NOT NULL,
    consent_id bigint NOT NULL REFERENCES consent_events,   -- no message without a consent record
    status     text NOT NULL CHECK (status IN ('held_no_provider', 'sent', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads (tenant_id, id)
);

CREATE TABLE agent_sessions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants,
    estimate_id uuid,
    lead_id     uuid,
    offered     boolean NOT NULL DEFAULT false,
    declined    boolean NOT NULL DEFAULT false,
    handed_off  boolean NOT NULL DEFAULT false,
    transcript  jsonb NOT NULL DEFAULT '[]',
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, estimate_id) REFERENCES estimates (tenant_id, id),
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads (tenant_id, id)
);

CREATE TABLE crm_deliveries (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants,
    lead_id     uuid NOT NULL,
    payload     jsonb NOT NULL,
    status      text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'delivered', 'failed')),
    attempts    smallint NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    last_error  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads (tenant_id, id)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['estimates','leads','consent_events','bookings','messages','agent_sessions','crm_deliveries'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_only ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)', t);
        EXECUTE format('CREATE INDEX ON %I (tenant_id, created_at DESC)', t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['rule_versions','rule_approvals','rule_withdrawals','estimates','consent_events'] LOOP
        EXECUTE format('CREATE TRIGGER permanent BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION refuse_change()', t);
        EXECUTE format('CREATE TRIGGER permanent_all BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()', t);
    END LOOP;
END $$;

GRANT SELECT ON tenants, rule_versions, rule_approvals, rule_withdrawals TO sqw_app;
GRANT SELECT, INSERT ON estimates, consent_events, messages TO sqw_app;
GRANT SELECT, INSERT, UPDATE ON leads, bookings, agent_sessions, crm_deliveries TO sqw_app;
