CREATE TABLE IF NOT EXISTS tasks (
    id             SERIAL PRIMARY KEY,
    title          TEXT NOT NULL,
    notes          TEXT NOT NULL DEFAULT '',
    due_date       DATE,
    estimate_hours DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (estimate_hours >= 0),
    status         TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
