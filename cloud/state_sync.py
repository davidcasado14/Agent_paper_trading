#!/usr/bin/env python3
"""Compact SQLite state into a single Supabase JSON row.

The trading engine remains SQLite-based, but the runner can reconstruct the
database on every GitHub Actions job and persist only the useful state.
"""

import json
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
STATE_ID = "paper_trading"
TABLE_LIMITS = {
    "agent_trades": 10000,
    "agent_decisions": 2000,
    "agent_snapshots": 2000,
}
TABLES = (
    "account",
    "agent_accounts",
    "agent_positions",
    "agent_trades",
    "agent_decisions",
    "agent_snapshots",
    "price_cache",
    "company_fundamentals",
)


def _supabase_url():
    value = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    if not value:
        raise RuntimeError("Falta SUPABASE_URL")
    return value


def _headers():
    key = (
        os.environ.get("SUPABASE_SECRET_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    ).strip()
    if not key:
        raise RuntimeError("Falta SUPABASE_SECRET_KEY o SUPABASE_SERVICE_ROLE_KEY")
    headers = {
        "apikey": key,
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    # Legacy JWT keys require Authorization. New sb_secret_* keys must only be
    # sent as apikey because they are not JWTs.
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _request(method, url, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=_headers(), method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Supabase HTTP {exc.code}: {detail[:500]}") from exc


def fetch_state():
    query = urllib.parse.urlencode({"id": f"eq.{STATE_ID}", "select": "state"})
    rows = _request("GET", f"{_supabase_url()}/rest/v1/paper_trading_state?{query}") or []
    return rows[0]["state"] if rows else None


def save_state(state):
    payload = {
        "id": STATE_ID,
        "state": state,
        "updated_at": state.get("updated_at"),
    }
    _request(
        "POST",
        f"{_supabase_url()}/rest/v1/paper_trading_state?on_conflict=id",
        payload,
    )


def _rows(conn, table):
    if table in TABLE_LIMITS:
        rows = conn.execute(
            f"SELECT * FROM {table} ORDER BY id DESC LIMIT ?",
            (TABLE_LIMITS[table],),
        ).fetchall()
        rows.reverse()
    else:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
    return [dict(row) for row in rows]


def export_state():
    import app

    app.init_db()
    with app.connect() as conn:
        tables = {table: _rows(conn, table) for table in TABLES}
    dashboards = {
        agent_id: app.get_state(agent_id)
        for agent_id in ("conservative", "short_term")
    }
    return {
        "version": 1,
        "updated_at": app.utc_now(),
        "tables": tables,
        "dashboards": dashboards,
    }


def restore_state(state):
    import app

    app.init_db()
    tables = state.get("tables", {}) if state else {}
    with app.connect() as conn:
        for table in TABLES:
            conn.execute(f"DELETE FROM {table}")
        for table in TABLES:
            rows = tables.get(table, [])
            if not rows:
                continue
            columns = list(rows[0].keys())
            placeholders = ", ".join("?" for _ in columns)
            column_sql = ", ".join(columns)
            conn.executemany(
                f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})",
                [tuple(row.get(column) for column in columns) for row in rows],
            )
        conn.commit()


def load_seed():
    seed_path = BASE_DIR / "cloud" / "seed_state.json"
    if not seed_path.exists():
        return None
    return json.loads(seed_path.read_text(encoding="utf-8"))
