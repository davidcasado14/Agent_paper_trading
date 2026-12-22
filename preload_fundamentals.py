#!/usr/bin/env python3
import argparse
import json

import app


def main():
    parser = argparse.ArgumentParser(description="Preload public fundamental data cache.")
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--symbols", default="")
    args = parser.parse_args()

    config = app.load_config()
    broad = config.get("dynamic_universe", {}).get("broad_universe") or app.DEFAULT_BROAD_UNIVERSE
    if args.symbols:
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    else:
        symbols = app.stable_unique(broad)[:args.limit]

    with app.connect() as conn:
        app.init_db()
        cfg = config.setdefault("fundamentals", {})
        old_max = cfg.get("max_refreshes_per_cycle", 10)
        cfg["max_refreshes_per_cycle"] = args.limit
        result = app.refresh_fundamentals(conn, config, symbols)
        conn.commit()
        cfg["max_refreshes_per_cycle"] = old_max

    print(json.dumps({
        "ok": True,
        "requested": len(symbols),
        "result": result,
        "symbols": symbols,
    }, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
