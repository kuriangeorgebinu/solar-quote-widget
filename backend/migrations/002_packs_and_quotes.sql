-- Upload-to-quote: rate cards, document packs and quotes.

CREATE TABLE rate_cards (                       -- a change is a new version, so old quotes stay explainable
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants,
    version    integer NOT NULL,
    content    jsonb NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, version), UNIQUE (tenant_id, id)
);

CREATE TABLE packs (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants,
    lead_id    uuid,
    customer   jsonb NOT NULL,                  -- typed by the installer: name, address, province, yearly use
    status     text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'queued', 'reading', 'ready')),
    revision   integer NOT NULL DEFAULT 0,      -- goes up whenever the design changes
    design     jsonb,
    claimed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, lead_id) REFERENCES leads (tenant_id, id)
);

CREATE TABLE pack_files (
    id             uuid PRIMARY KEY,
    tenant_id      uuid NOT NULL REFERENCES tenants,
    pack_id        uuid NOT NULL,
    name           text NOT NULL,
    media          text NOT NULL CHECK (media IN ('pdf', 'xlsx', 'png', 'jpeg')),
    size_bytes     integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 26214400),
    sha256         text NOT NULL,
    scanned_at     timestamptz NOT NULL,        -- a file is stored only after a clean scan
    status         text NOT NULL DEFAULT 'stored' CHECK (status IN ('stored', 'read', 'failed')),
    classification jsonb,
    result         jsonb,
    created_at     timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, pack_id) REFERENCES packs (tenant_id, id),
    UNIQUE (tenant_id, pack_id, sha256)
);

CREATE TABLE pack_edits (                       -- who changed what, kept for good
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id  uuid NOT NULL REFERENCES tenants,
    pack_id    uuid NOT NULL,
    field      text NOT NULL,
    before     jsonb NOT NULL,
    after      jsonb NOT NULL,
    edited_by  text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, pack_id) REFERENCES packs (tenant_id, id)
);

CREATE TABLE quotes (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      uuid NOT NULL REFERENCES tenants,
    pack_id        uuid NOT NULL,
    pack_revision  integer NOT NULL,
    rate_card_id   uuid NOT NULL,
    rule_version   text,
    number         integer NOT NULL,
    content        jsonb NOT NULL,
    content_sha256 text NOT NULL,
    valid_until    date NOT NULL,
    status         text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'rejected', 'replaced', 'withdrawn')),
    decided_by     text,
    decided_at     timestamptz,
    share_token    text UNIQUE,                 -- exists only once a person has approved the quote
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, number),
    FOREIGN KEY (tenant_id, pack_id) REFERENCES packs (tenant_id, id),
    FOREIGN KEY (tenant_id, rate_card_id) REFERENCES rate_cards (tenant_id, id),
    CHECK ((share_token IS NOT NULL) = (status IN ('approved', 'withdrawn'))),
    CHECK (status IN ('draft', 'replaced') OR (length(trim(decided_by)) >= 2 AND decided_at IS NOT NULL))
);

-- What was approved is what the homeowner sees: figures never change after a quote is written.
CREATE FUNCTION guard_quote() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'quotes are permanent' USING ERRCODE = 'restrict_violation';
    END IF;
    IF (NEW.tenant_id, NEW.pack_id, NEW.pack_revision, NEW.rate_card_id, NEW.rule_version, NEW.number, NEW.content, NEW.content_sha256,
        NEW.valid_until, NEW.created_at) IS DISTINCT FROM
       (OLD.tenant_id, OLD.pack_id, OLD.pack_revision, OLD.rate_card_id, OLD.rule_version, OLD.number, OLD.content, OLD.content_sha256,
        OLD.valid_until, OLD.created_at) THEN
        RAISE EXCEPTION 'a quote cannot be edited; write a new one' USING ERRCODE = 'restrict_violation';
    END IF;
    IF NOT (OLD.status = 'draft' OR (OLD.status = 'approved' AND NEW.status = 'withdrawn' AND NEW.share_token = OLD.share_token)) THEN
        RAISE EXCEPTION 'a % quote cannot become %', OLD.status, NEW.status USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard BEFORE UPDATE OR DELETE ON quotes FOR EACH ROW EXECUTE FUNCTION guard_quote();

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['rate_cards','packs','pack_files','pack_edits','quotes'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_only ON %I USING (tenant_id = nullif(current_setting(''app.tenant_id'', true), '''')::uuid)', t);
        EXECUTE format('CREATE INDEX ON %I (tenant_id, created_at DESC)', t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['rate_cards','pack_edits'] LOOP
        EXECUTE format('CREATE TRIGGER permanent BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION refuse_change()', t);
    END LOOP;
END $$;

-- The homeowner's link carries only a token, so finding its installer has to work before a tenant is known.
-- This function answers that one question and nothing else.
CREATE FUNCTION quote_tenant(token text) RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS
$$ SELECT tenant_id FROM quotes WHERE share_token = token AND status = 'approved' $$;
REVOKE ALL ON FUNCTION quote_tenant FROM PUBLIC;
GRANT EXECUTE ON FUNCTION quote_tenant TO sqw_app;

GRANT SELECT, INSERT ON rate_cards, pack_edits TO sqw_app;
GRANT SELECT, INSERT, UPDATE ON packs, pack_files, quotes TO sqw_app;
