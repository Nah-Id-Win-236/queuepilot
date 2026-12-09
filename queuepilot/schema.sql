CREATE TABLE IF NOT EXISTS settings (
    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
    policy text NOT NULL CHECK(policy IN ('fifo','shortest','ageing'))
);
INSERT INTO settings VALUES (true, 'fifo') ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS jobs (
    id uuid PRIMARY KEY, filename text NOT NULL, operation text NOT NULL CHECK(operation IN ('profile','clean')),
    options jsonb NOT NULL, input_path text NOT NULL, input_hash text NOT NULL,
    input_bytes bigint NOT NULL, columns_count integer NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','succeeded','failed','cancelled')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(), queued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz, completed_at timestamptz, attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3, cancel_requested boolean NOT NULL DEFAULT false,
    lease_token uuid, lease_until timestamptz, worker_id uuid, progress integer NOT NULL DEFAULT 0,
    predicted_seconds double precision NOT NULL DEFAULT 1, prediction_source text NOT NULL DEFAULT 'baseline',
    error text, result_dir text, idempotency_key text UNIQUE, request_hash text NOT NULL,
    duration_seconds double precision, rows_count integer
);
CREATE INDEX IF NOT EXISTS jobs_claim ON jobs(state, queued_at);
CREATE TABLE IF NOT EXISTS attempts (
    id bigserial PRIMARY KEY, job_id uuid NOT NULL REFERENCES jobs(id), number integer NOT NULL,
    token uuid NOT NULL UNIQUE, worker_id uuid NOT NULL, state text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(), completed_at timestamptz,
    error text, duration_seconds double precision,
    UNIQUE(job_id,number)
);
CREATE TABLE IF NOT EXISTS workers (
    id uuid PRIMARY KEY, started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    heartbeat_at timestamptz NOT NULL DEFAULT clock_timestamp(), current_job uuid
);
CREATE TABLE IF NOT EXISTS runtime_samples (
    id bigserial PRIMARY KEY, job_id uuid UNIQUE NOT NULL REFERENCES jobs(id),
    input_hash text NOT NULL, operation text NOT NULL, input_bytes bigint NOT NULL,
    columns_count integer NOT NULL, trim boolean NOT NULL, deduplicate boolean NOT NULL,
    duration_seconds double precision NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE workers ADD COLUMN IF NOT EXISTS process_id integer;
