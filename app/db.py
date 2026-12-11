"""Small PostgreSQL helper: one connection pool, three query helpers, the schema."""
import os

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool = None


def pool():
    global _pool
    if _pool is None:
        _pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=10,
                               kwargs={"row_factory": dict_row}, open=True)
    return _pool


def one(sql, params=()):
    with pool().connection() as conn:
        return conn.execute(sql, params).fetchone()


def all(sql, params=()):
    with pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def execute(sql, params=()):
    """Run a write. Returns the first row if the statement has RETURNING, else rowcount."""
    with pool().connection() as conn:
        cur = conn.execute(sql, params)
        if cur.description:
            return cur.fetchone()
        return cur.rowcount


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    username      VARCHAR(40)  NOT NULL UNIQUE,
    password_hash TEXT         NOT NULL,
    role          VARCHAR(10)  NOT NULL CHECK (role IN ('admin', 'user')),
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- At most one admin account, enforced by the database itself.
CREATE UNIQUE INDEX IF NOT EXISTS users_single_admin ON users (role) WHERE role = 'admin';

-- Server-side sessions. The browser cookie holds a random token; only its
-- SHA-256 hash is stored. Deleting a user deletes their sessions (CASCADE),
-- so an existing browser session stops working immediately.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash  CHAR(64)    PRIMARY KEY,
    user_id     INTEGER     NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS quizzes (
    id                SERIAL PRIMARY KEY,
    owner_id          INTEGER      NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title             VARCHAR(200) NOT NULL,
    lesson_text       TEXT         NOT NULL,
    quiz_text         TEXT         NOT NULL,
    model             VARCHAR(200) NOT NULL,
    elapsed_ms        INTEGER      NOT NULL,
    prompt_tokens     INTEGER,
    completion_tokens INTEGER,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS quizzes_owner ON quizzes (owner_id, created_at DESC);
"""


def init_schema():
    with pool().connection() as conn:
        conn.execute(SCHEMA)
