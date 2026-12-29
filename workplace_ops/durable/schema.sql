-- This table is also the durable queue. A worker may lose a Redis notification.
CREATE TABLE IF NOT EXISTS expense_jobs (
    id uuid PRIMARY KEY,
    request_key uuid UNIQUE NOT NULL,
    vendor text NOT NULL,
    receipt text NOT NULL,
    purpose text NOT NULL,
    yen integer NOT NULL CHECK (yen > 0),
    planner text NOT NULL CHECK (planner IN ('local', 'ollama')),
    model text NOT NULL,
    status text NOT NULL DEFAULT 'running'
        CHECK (status IN ('running','review','blocked','approved','rejected','cancelled')),
    job text NOT NULL CHECK (job IN
        ('draft','queued','active','retry_wait','complete','cancelled','expired','failed')),
    trace jsonb NOT NULL DEFAULT '[]',
    version integer NOT NULL DEFAULT 0,
    detail text NOT NULL,
    reviewer text,
    attempts integer NOT NULL DEFAULT 0,
    recoveries integer NOT NULL DEFAULT 0,
    due_at timestamptz NOT NULL DEFAULT now(),
    signal_after timestamptz NOT NULL DEFAULT now(),
    deadline timestamptz,
    lease uuid,
    lease_until timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((job = 'active') = (lease IS NOT NULL)),
    CHECK ((lease IS NULL) = (lease_until IS NULL)),
    CHECK ((status = 'running') = (job IN ('draft','queued','active','retry_wait'))),
    CHECK (job = 'draft' OR status <> 'running' OR deadline IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS expense_one_approval
    ON expense_jobs (vendor, receipt) WHERE status = 'approved';
CREATE INDEX IF NOT EXISTS expense_due ON expense_jobs (signal_after, due_at)
    WHERE status = 'running' AND job <> 'draft';
CREATE INDEX IF NOT EXISTS expense_history ON expense_jobs (updated_at DESC, id);
-- Allow older demo volumes to resume without backfilling historical claims.
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS trace_parent text;
CREATE TABLE IF NOT EXISTS expense_job_events (
    run_id uuid NOT NULL REFERENCES expense_jobs(id) ON DELETE CASCADE,
    version integer NOT NULL,
    happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    action text NOT NULL,
    detail text NOT NULL,
    PRIMARY KEY (run_id, version)
);

-- Null owners belong to the original local simulation only.
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS owner_sub text;
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS owner_name text;
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS reviewer_name text;
ALTER TABLE expense_job_events ADD COLUMN IF NOT EXISTS actor_sub text;
ALTER TABLE expense_job_events ADD COLUMN IF NOT EXISTS actor_name text;
CREATE INDEX IF NOT EXISTS expense_owner_history ON expense_jobs (owner_sub, updated_at DESC);

-- Staged, owner-only fields expire. The claim keeps its own immutable copy for review.
CREATE TABLE IF NOT EXISTS expense_receipt_scans (
    id uuid PRIMARY KEY,
    owner_sub text NOT NULL,
    result jsonb NOT NULL,
    expires_at timestamptz NOT NULL DEFAULT now() + interval '15 minutes'
);
CREATE INDEX IF NOT EXISTS expense_scans_expiry ON expense_receipt_scans (expires_at);
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS scan_id uuid;
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS purchase_date date;
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS receipt_scan jsonb;

-- A blocked original keeps its evidence and can point to just one replacement.
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS correction_id uuid
    REFERENCES expense_jobs(id) CHECK (correction_id <> id);


-- Every organization has a local, monotonically versioned policy history.
-- Existing demo claims without a snapshot retain the original demonstration limits.
CREATE TABLE IF NOT EXISTS expense_policy_versions (
    version integer PRIMARY KEY CHECK(version > 0),
    travel_yen integer NOT NULL CHECK(travel_yen BETWEEN 1 AND 10000000),
    software_yen integer NOT NULL CHECK(software_yen BETWEEN 1 AND 10000000),
    supplies_yen integer NOT NULL CHECK(supplies_yen BETWEEN 1 AND 10000000),
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by text NOT NULL
);
INSERT INTO expense_policy_versions(version,travel_yen,software_yen,supplies_yen,updated_by)
VALUES (1,20000,12000,5000,'demo-default')
ON CONFLICT(version) DO NOTHING;
ALTER TABLE expense_jobs ADD COLUMN IF NOT EXISTS policy_snapshot jsonb;

-- New signed-in approvals only; historical claims are not exported automatically.
CREATE TABLE IF NOT EXISTS expense_erp_outbox (
    claim_id uuid PRIMARY KEY REFERENCES expense_jobs(id),
    tenant text NOT NULL CHECK (tenant IN ('north','south')),
    payload jsonb NOT NULL,
    state text NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','synchronized','manual_review')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    due_at timestamptz NOT NULL DEFAULT now(),
    erp_reference text,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((state = 'synchronized') = (erp_reference IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS expense_erp_due ON expense_erp_outbox(due_at)
    WHERE state = 'pending';

CREATE TABLE IF NOT EXISTS expense_erp_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    claim_id uuid NOT NULL REFERENCES expense_erp_outbox(claim_id),
    happened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    action text NOT NULL,
    detail text NOT NULL
);
CREATE INDEX IF NOT EXISTS expense_erp_event_history
    ON expense_erp_events(claim_id,happened_at DESC);
