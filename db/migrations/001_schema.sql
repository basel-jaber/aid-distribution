CREATE TABLE points (
    id text PRIMARY KEY,
    label text NOT NULL
);

CREATE TABLE families (
    id text PRIMARY KEY,
    point_id text NOT NULL REFERENCES points (id),
    household_size smallint NOT NULL CHECK (household_size > 0)
);
CREATE INDEX families_point_id_id ON families (point_id, id);

CREATE TABLE rounds (
    id text PRIMARY KEY,
    label text NOT NULL,
    is_open boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX rounds_one_open ON rounds (is_open) WHERE is_open;

CREATE TABLE handouts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id text NOT NULL REFERENCES families (id),
    point_id text NOT NULL REFERENCES points (id),
    round_id text NOT NULL REFERENCES rounds (id),
    items jsonb NOT NULL CHECK (jsonb_typeof(items) = 'array'),
    ts timestamptz NOT NULL,
    local_seq bigint NOT NULL CHECK (local_seq > 0),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (family_id, round_id)
);
CREATE INDEX handouts_round_id ON handouts (round_id);

CREATE TABLE idempotency_keys (
    key uuid PRIMARY KEY,
    request_hash text NOT NULL,
    status_code smallint NOT NULL,
    response_body jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE outbox (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
CREATE INDEX outbox_unpublished ON outbox (created_at) WHERE published_at IS NULL;

CREATE TABLE stock (
    point_id text NOT NULL REFERENCES points (id),
    item_code text NOT NULL,
    initial_quantity integer NOT NULL CHECK (initial_quantity >= 0),
    issued_quantity integer NOT NULL DEFAULT 0 CHECK (issued_quantity >= 0),
    PRIMARY KEY (point_id, item_code)
);

CREATE TABLE processed_events (
    event_id uuid PRIMARY KEY,
    processed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE round_report_totals (
    round_id text NOT NULL REFERENCES rounds (id),
    point_id text NOT NULL REFERENCES points (id),
    accepted_count integer NOT NULL DEFAULT 0 CHECK (accepted_count >= 0),
    PRIMARY KEY (round_id, point_id)
);

CREATE TABLE report_conflicts (
    event_id uuid PRIMARY KEY,
    family_id text NOT NULL REFERENCES families (id),
    point_id text NOT NULL REFERENCES points (id),
    round_id text NOT NULL REFERENCES rounds (id),
    recorded_at timestamptz NOT NULL
);
