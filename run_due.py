#!/usr/bin/env python3
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "paper_trading.sqlite3"
APP_PATH = BASE_DIR / "app.py"


def parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def last_snapshot_ts(agent_id):
    if not DB_PATH.exists():
        return None
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        row = conn.execute(
            "SELECT ts FROM agent_snapshots WHERE agent_id = ? ORDER BY id DESC LIMIT 1",
            (agent_id,),
        ).fetchone()
    return parse_ts(row[0]) if row else None


def main():
    agent_id = sys.argv[1] if len(sys.argv) > 1 else "conservative"
    interval_seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 3600

    last_ts = last_snapshot_ts(agent_id)
    now = datetime.now(timezone.utc)
    due = last_ts is None or (now - last_ts).total_seconds() >= interval_seconds
    if not due:
        print(json.dumps({
            "ok": True,
            "agent": agent_id,
            "skipped": True,
            "reason": "not_due",
            "last_snapshot_ts": last_ts.isoformat(timespec="seconds"),
        }, indent=2))
        return 0

    completed = subprocess.run(
        [sys.executable, str(APP_PATH), "--tick", agent_id],
        cwd=str(BASE_DIR),
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
