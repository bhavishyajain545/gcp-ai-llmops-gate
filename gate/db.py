"""Eval runs (candidates and cached baselines) and rollouts."""
from __future__ import annotations

import json
import os
from typing import Any

import psycopg
from psycopg.rows import dict_row

DSN = os.environ.get("GATE_DSN", "")

SCHEMA = """
CREATE TABLE IF NOT EXISTS evals (
  id bigserial PRIMARY KEY, created timestamptz NOT NULL DEFAULT now(), finished timestamptz,
  kind text NOT NULL DEFAULT 'candidate',          -- candidate | baseline
  release_id text NOT NULL, release_hash text NOT NULL, suite_hash text NOT NULL, repeats int NOT NULL,
  sha text, pr int, ref text, title text,
  status text NOT NULL DEFAULT 'queued',           -- queued | running | done | error
  progress text, baseline_eval bigint, verdict jsonb, metrics jsonb, result jsonb, release jsonb, markdown text, error text);
CREATE INDEX IF NOT EXISTS evals_cache ON evals (kind, release_hash, suite_hash, repeats, status);
CREATE TABLE IF NOT EXISTS rollouts (
  id bigserial PRIMARY KEY, created timestamptz NOT NULL DEFAULT now(), finished timestamptz,
  release_id text NOT NULL, release_hash text NOT NULL, sha text, eval_id bigint,
  status text NOT NULL DEFAULT 'started',          -- started | canary | promoted | rolled_back | rejected | error
  events jsonb NOT NULL DEFAULT '[]', verdict jsonb, stats jsonb, markdown text);
"""
JSON_COLS = {"verdict", "metrics", "result", "release", "events", "stats"}


async def init() -> None:
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        await c.execute(SCHEMA)


def _v(k: str, v: Any) -> Any:
    return json.dumps(v, default=str) if k in JSON_COLS and v is not None else v


async def insert(table: str, **kw) -> int:
    cols = list(kw)
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        row = await (await c.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id",
                                     [_v(k, kw[k]) for k in cols])).fetchone()
        return int(row[0])


async def update(table: str, id_: int, **kw) -> None:
    sets, vals = [], []
    for k, v in kw.items():
        if v == "now()":
            sets.append(f"{k}=now()")
        else:
            sets.append(f"{k}=%s")
            vals.append(_v(k, v))
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        await c.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE id=%s", vals + [id_])


async def add_event(rid: int, ev: dict) -> None:
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        await c.execute("UPDATE rollouts SET events = events || %s::jsonb WHERE id=%s", (json.dumps([ev], default=str), rid))


async def one(sql: str, args: tuple = ()) -> dict | None:
    async with await psycopg.AsyncConnection.connect(DSN, row_factory=dict_row) as c:
        return await (await c.execute(sql, args)).fetchone()


async def many(sql: str, args: tuple = ()) -> list[dict]:
    async with await psycopg.AsyncConnection.connect(DSN, row_factory=dict_row) as c:
        return await (await c.execute(sql, args)).fetchall()
