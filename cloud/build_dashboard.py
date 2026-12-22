#!/usr/bin/env python3
import json
import os
from pathlib import Path

config = {
    "enabled": True,
    "supabaseUrl": os.environ.get("SUPABASE_URL", "").rstrip("/"),
    "supabaseAnonKey": os.environ.get("SUPABASE_ANON_KEY", ""),
}
if not config["supabaseUrl"] or not config["supabaseAnonKey"]:
    raise SystemExit("Configura SUPABASE_URL y SUPABASE_ANON_KEY en GitHub Secrets")

Path("public/cloud-config.js").write_text(
    "window.PAPER_TRADING_CONFIG = "
    + json.dumps(config, ensure_ascii=True)
    + ";\n",
    encoding="utf-8",
)
