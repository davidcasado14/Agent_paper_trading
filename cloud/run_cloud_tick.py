#!/usr/bin/env python3
"""Run due paper-trading agents and persist the result in Supabase."""

import json
import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
RUN_DUE = BASE_DIR / "run_due.py"

sys.path.insert(0, str(BASE_DIR))
from cloud import state_sync


def run_due(agent_id, interval_seconds):
    result = subprocess.run(
        [sys.executable, str(RUN_DUE), agent_id, str(interval_seconds)],
        cwd=str(BASE_DIR),
        check=False,
    )
    if result.returncode:
        raise SystemExit(result.returncode)


def main():
    if not os.environ.get("SUPABASE_URL") or not (
        os.environ.get("SUPABASE_SECRET_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    ):
        raise SystemExit("Configura SUPABASE_URL y la Secret key de Supabase en GitHub Secrets")

    state = state_sync.fetch_state() or state_sync.load_seed()
    if state:
        state_sync.restore_state(state)

    # GitHub wakes us every five minutes. The due check keeps the conservative
    # agent hourly while the short-term agent runs on every five-minute slot.
    run_due("conservative", 3600)
    run_due("short_term", 300)

    new_state = state_sync.export_state()
    state_sync.save_state(new_state)
    print(json.dumps({
        "ok": True,
        "updated_at": new_state["updated_at"],
        "positions": {
            agent_id: len(snapshot["positions"])
            for agent_id, snapshot in new_state["dashboards"].items()
        },
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
