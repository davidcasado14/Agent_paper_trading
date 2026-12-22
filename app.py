#!/usr/bin/env python3
import json
import math
import os
import fcntl
import random
import re
import sqlite3
import ssl
import sys
import xml.etree.ElementTree as ET
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, time as dt_time, timezone
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "paper_trading.sqlite3"
CONFIG_PATH = BASE_DIR / "config.json"

DEFAULT_BROAD_UNIVERSE = [
    "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "AVGO", "BRK-B", "JPM",
    "LLY", "V", "MA", "UNH", "XOM", "COST", "WMT", "NFLX", "PG", "JNJ",
    "HD", "ABBV", "BAC", "KO", "ORCL", "CRM", "AMD", "ADBE", "CSCO", "PEP",
    "TMO", "MCD", "GE", "ABT", "MRK", "QCOM", "IBM", "TXN", "INTU", "AMAT",
    "NOW", "UBER", "DIS", "CAT", "VZ", "PFE", "SPGI", "NEE", "RTX", "GS",
    "NKE", "SHOP", "ASML.AS", "SAP.DE", "SIE.DE", "AIR.PA", "MC.PA", "OR.PA", "RMS.PA", "SAN.PA",
    "BNP.PA", "TTE.PA", "AI.PA", "SU.PA", "IBE.MC", "ITX.MC", "SAN.MC", "BBVA.MC", "REP.MC", "TEF.MC",
    "AMS.MC", "CABK.MC", "FER.MC", "AENA.MC", "CLNX.MC", "IAG.MC", "ANA.MC", "ENG.MC", "ELE.MC", "NTGY.MC"
]

DEFAULT_NEWS_ALIASES = {
    "apple": "AAPL", "microsoft": "MSFT", "nvidia": "NVDA", "alphabet": "GOOGL", "google": "GOOGL",
    "amazon": "AMZN", "meta": "META", "tesla": "TSLA", "broadcom": "AVGO", "berkshire": "BRK-B",
    "jpmorgan": "JPM", "visa": "V", "mastercard": "MA", "netflix": "NFLX", "oracle": "ORCL",
    "salesforce": "CRM", "amd": "AMD", "adobe": "ADBE", "cisco": "CSCO", "intel": "INTC",
    "asml": "ASML.AS", "sap": "SAP.DE", "siemens": "SIE.DE", "airbus": "AIR.PA", "lvmh": "MC.PA",
    "santander": "SAN.MC", "bbva": "BBVA.MC", "inditex": "ITX.MC", "iberdrola": "IBE.MC", "telefonica": "TEF.MC",
    "repsol": "REP.MC", "amadeus": "AMS.MC", "caixabank": "CABK.MC", "ferrovial": "FER.MC", "aena": "AENA.MC"
}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def market_session_for_symbol(symbol):
    symbol = symbol.upper()
    if symbol.endswith(".MC"):
        return "Europe/Madrid", dt_time(9, 0), dt_time(17, 30)
    if symbol.endswith(".PA"):
        return "Europe/Paris", dt_time(9, 0), dt_time(17, 30)
    if symbol.endswith(".AS"):
        return "Europe/Amsterdam", dt_time(9, 0), dt_time(17, 30)
    if symbol.endswith(".DE"):
        return "Europe/Berlin", dt_time(9, 0), dt_time(17, 30)
    return "America/New_York", dt_time(9, 30), dt_time(16, 0)


def market_status(symbol, now=None):
    now = now or datetime.now(timezone.utc)
    tz_name, open_time, close_time = market_session_for_symbol(symbol)
    local_now = now.astimezone(ZoneInfo(tz_name))
    is_weekday = local_now.weekday() < 5
    is_open = is_weekday and open_time <= local_now.time() <= close_time
    return {
        "is_open": is_open,
        "timezone": tz_name,
        "local_time": local_now.isoformat(timespec="seconds"),
        "open_time": open_time.strftime("%H:%M"),
        "close_time": close_time.strftime("%H:%M"),
    }


def load_config():
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_config(config):
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


def stable_unique(symbols):
    seen = set()
    clean = []
    for symbol in symbols:
        symbol = str(symbol).strip().upper()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        clean.append(symbol)
    return clean


def get_agents_config(config):
    agents = config.get("agents")
    if agents:
        return agents
    return {
        "conservative": {
            "name": "Conservador",
            "mode": "fundamental",
            "enabled": config.get("agent_enabled", True),
            "starting_cash_eur": config.get("starting_cash_eur", 1000.0),
        }
    }


def agent_config(config, agent_id):
    agents = get_agents_config(config)
    return agents.get(agent_id, agents.get("conservative", {}))


def agent_name(config, agent_id):
    return agent_config(config, agent_id).get("name", agent_id)


def merged_risk(config, agent_id):
    risk = dict(config.get("risk", {}))
    risk.update(agent_config(config, agent_id).get("risk", {}))
    return risk


def merged_strategy(config, agent_id):
    strategy = dict(config.get("strategy", {}))
    strategy.update(agent_config(config, agent_id).get("strategy", {}))
    return strategy


def get_open_position_symbols(conn, agent_id):
    return [
        row["symbol"]
        for row in conn.execute(
            "SELECT symbol FROM agent_positions WHERE agent_id = ? ORDER BY symbol",
            (agent_id,),
        ).fetchall()
    ]


def rotate_symbols(symbols, limit, interval_seconds):
    symbols = stable_unique(symbols)
    if not symbols or limit <= 0:
        return []
    if len(symbols) <= limit:
        return symbols
    bucket = int(time.time() // max(60, interval_seconds))
    start = bucket % len(symbols)
    rotated = symbols[start:] + symbols[:start]
    return rotated[:limit]


def symbols_with_open_market(symbols, now=None):
    return [symbol for symbol in stable_unique(symbols) if market_status(symbol, now)["is_open"]]


def fetch_text(url, timeout, contexts):
    req = urllib.request.Request(url, headers={"User-Agent": "paper-trading-agent/1.0"})
    last_error = None
    for context in contexts:
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as exc:
            last_error = exc
    raise last_error or RuntimeError("No se pudo descargar texto")


def extract_symbols_from_news_text(text, alias_map, allowed_symbols):
    symbols = []
    allowed = set(allowed_symbols)
    candidates = re.findall(r"\$([A-Z]{1,6}(?:[-.][A-Z]{1,3})?)\b|\(([A-Z]{1,6}(?:[-.][A-Z]{1,3})?)\)", text)
    for left, right in candidates:
        symbol = (left or right).upper()
        if symbol in allowed:
            symbols.append(symbol)
    lowered = text.lower()
    for phrase, symbol in alias_map.items():
        if phrase.lower() in lowered and symbol in allowed:
            symbols.append(symbol)
    return stable_unique(symbols)


def discover_news_symbols(config, provider):
    universe_cfg = config.get("dynamic_universe", {})
    if not universe_cfg.get("news_enabled", True):
        return []
    broad = universe_cfg.get("broad_universe") or DEFAULT_BROAD_UNIVERSE
    aliases = dict(DEFAULT_NEWS_ALIASES)
    aliases.update(universe_cfg.get("news_aliases", {}))
    urls = universe_cfg.get("news_rss_urls", [])
    limit = int(universe_cfg.get("max_news_symbols", 12))
    symbols = []
    for url in urls[:6]:
        try:
            xml_text = fetch_text(url, provider.timeout, provider._ssl_contexts())
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item")[:20]:
                title = item.findtext("title") or ""
                description = item.findtext("description") or ""
                symbols.extend(extract_symbols_from_news_text(title + " " + description, aliases, broad))
        except Exception:
            continue
    return stable_unique(symbols)[:limit]


def discover_symbols(config, provider, agent_id="conservative", conn=None):
    universe_cfg = config.get("dynamic_universe", {})
    if not universe_cfg.get("enabled", False):
        return stable_unique(config.get("watchlist", []))

    interval = int(config.get("poll_interval_seconds", 300))
    max_symbols = int(universe_cfg.get("max_symbols_per_cycle", 35))
    max_rotating = int(universe_cfg.get("max_rotating_symbols", max_symbols))
    mode = agent_config(config, agent_id).get("mode", "fundamental")
    symbols = []

    if conn is not None:
        symbols.extend(get_open_position_symbols(conn, agent_id))

    symbols.extend(agent_config(config, agent_id).get("seed_symbols", []))
    symbols.extend(universe_cfg.get("seed_symbols", []))
    if universe_cfg.get("include_legacy_watchlist", False):
        symbols.extend(config.get("watchlist", []))

    news_symbols = discover_news_symbols(config, provider)
    symbols.extend(news_symbols)

    broad = universe_cfg.get("broad_universe") or DEFAULT_BROAD_UNIVERSE
    remaining = max(0, max_symbols - len(stable_unique(symbols)))
    if universe_cfg.get("prefer_open_markets", True):
        open_broad = symbols_with_open_market(broad)
        symbols.extend(rotate_symbols(open_broad, min(max_rotating, remaining), interval))
        selected = set(stable_unique(symbols))
        remaining = max(0, max_symbols - len(selected))
        closed_or_extra = [symbol for symbol in broad if symbol not in selected]
        symbols.extend(rotate_symbols(closed_or_extra, min(max_rotating, remaining), interval))
    else:
        symbols.extend(rotate_symbols(broad, min(max_rotating, remaining), interval))
    return stable_unique(symbols)[:max_symbols]


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=45)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 45000")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def ensure_agent_rows(conn, config):
    agents = get_agents_config(config)
    old_account = conn.execute("SELECT * FROM account WHERE id = 1").fetchone()
    for agent_id, cfg in agents.items():
        row = conn.execute(
            "SELECT agent_id FROM agent_accounts WHERE agent_id = ?",
            (agent_id,),
        ).fetchone()
        if row:
            continue
        starting_cash = float(cfg.get("starting_cash_eur", config.get("starting_cash_eur", 1000.0)))
        cash = starting_cash
        if agent_id == "conservative" and old_account:
            cash = old_account["cash_eur"]
            starting_cash = old_account["starting_cash_eur"]
        conn.execute(
            "INSERT INTO agent_accounts (agent_id, name, cash_eur, starting_cash_eur, created_at) VALUES (?, ?, ?, ?, ?)",
            (agent_id, cfg.get("name", agent_id), cash, starting_cash, utc_now()),
        )

    migrated = conn.execute(
        "SELECT COUNT(*) AS count FROM agent_positions WHERE agent_id = 'conservative'"
    ).fetchone()["count"]
    old_positions = conn.execute("SELECT COUNT(*) AS count FROM positions").fetchone()["count"]
    if not migrated and old_positions:
        conn.execute(
            """
            INSERT OR IGNORE INTO agent_positions
            (agent_id, symbol, quantity, avg_cost_eur, avg_cost_native, currency, updated_at)
            SELECT 'conservative', symbol, quantity, avg_cost_eur, avg_cost_native, currency, updated_at
            FROM positions
            """
        )

    migrated_trades = conn.execute(
        "SELECT COUNT(*) AS count FROM agent_trades WHERE agent_id = 'conservative'"
    ).fetchone()["count"]
    old_trades = conn.execute("SELECT COUNT(*) AS count FROM trades").fetchone()["count"]
    if not migrated_trades and old_trades:
        conn.execute(
            """
            INSERT INTO agent_trades
            (agent_id, ts, symbol, side, quantity, price_native, price_eur, currency, gross_value_eur,
             cash_after_eur, realized_pnl_eur, confidence, reason)
            SELECT 'conservative', ts, symbol, side, quantity, price_native, price_eur, currency,
                   gross_value_eur, cash_after_eur, realized_pnl_eur, confidence, reason
            FROM trades
            """
        )

    migrated_decisions = conn.execute(
        "SELECT COUNT(*) AS count FROM agent_decisions WHERE agent_id = 'conservative'"
    ).fetchone()["count"]
    old_decisions = conn.execute("SELECT COUNT(*) AS count FROM decisions").fetchone()["count"]
    if not migrated_decisions and old_decisions:
        conn.execute(
            """
            INSERT INTO agent_decisions
            (agent_id, ts, symbol, action, score, confidence, price_native, price_eur, target_eur, upside_pct, rationale)
            SELECT 'conservative', ts, symbol, action, score, confidence, price_native, price_eur,
                   target_eur, upside_pct, rationale
            FROM decisions
            """
        )

    migrated_snapshots = conn.execute(
        "SELECT COUNT(*) AS count FROM agent_snapshots WHERE agent_id = 'conservative'"
    ).fetchone()["count"]
    old_snapshots = conn.execute("SELECT COUNT(*) AS count FROM snapshots").fetchone()["count"]
    if not migrated_snapshots and old_snapshots:
        conn.execute(
            """
            INSERT INTO agent_snapshots
            (agent_id, ts, cash_eur, positions_value_eur, total_equity_eur)
            SELECT 'conservative', ts, cash_eur, positions_value_eur, total_equity_eur
            FROM snapshots
            """
        )


def init_db():
    DATA_DIR.mkdir(exist_ok=True)
    config = load_config()
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS account (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                cash_eur REAL NOT NULL,
                starting_cash_eur REAL NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS positions (
                symbol TEXT PRIMARY KEY,
                quantity REAL NOT NULL,
                avg_cost_eur REAL NOT NULL,
                avg_cost_native REAL NOT NULL,
                currency TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                price_native REAL NOT NULL,
                price_eur REAL NOT NULL,
                currency TEXT NOT NULL,
                gross_value_eur REAL NOT NULL,
                cash_after_eur REAL NOT NULL,
                realized_pnl_eur REAL NOT NULL,
                confidence REAL NOT NULL,
                reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                symbol TEXT NOT NULL,
                action TEXT NOT NULL,
                score REAL NOT NULL,
                confidence REAL NOT NULL,
                price_native REAL NOT NULL,
                price_eur REAL NOT NULL,
                target_eur REAL,
                upside_pct REAL,
                rationale TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS price_cache (
                symbol TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                price_native REAL NOT NULL,
                price_eur REAL NOT NULL,
                currency TEXT NOT NULL,
                previous_close_native REAL,
                change_pct REAL,
                closes_json TEXT NOT NULL,
                source TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                cash_eur REAL NOT NULL,
                positions_value_eur REAL NOT NULL,
                total_equity_eur REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_accounts (
                agent_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                cash_eur REAL NOT NULL,
                starting_cash_eur REAL NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_positions (
                agent_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                quantity REAL NOT NULL,
                avg_cost_eur REAL NOT NULL,
                avg_cost_native REAL NOT NULL,
                currency TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (agent_id, symbol)
            );
            CREATE TABLE IF NOT EXISTS agent_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                price_native REAL NOT NULL,
                price_eur REAL NOT NULL,
                currency TEXT NOT NULL,
                gross_value_eur REAL NOT NULL,
                cash_after_eur REAL NOT NULL,
                realized_pnl_eur REAL NOT NULL,
                confidence REAL NOT NULL,
                reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                symbol TEXT NOT NULL,
                action TEXT NOT NULL,
                score REAL NOT NULL,
                confidence REAL NOT NULL,
                price_native REAL NOT NULL,
                price_eur REAL NOT NULL,
                target_eur REAL,
                upside_pct REAL,
                rationale TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS agent_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                cash_eur REAL NOT NULL,
                positions_value_eur REAL NOT NULL,
                total_equity_eur REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS company_fundamentals (
                symbol TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                provider TEXT NOT NULL,
                data_json TEXT NOT NULL,
                errors_json TEXT NOT NULL
            );
            """
        )
        row = conn.execute("SELECT id FROM account WHERE id = 1").fetchone()
        if not row:
            conn.execute(
                "INSERT INTO account (id, cash_eur, starting_cash_eur, created_at) VALUES (1, ?, ?, ?)",
                (config["starting_cash_eur"], config["starting_cash_eur"], utc_now()),
            )
        ensure_agent_rows(conn, config)


def reset_db(agent_id=None):
    config = load_config()
    if agent_id is None:
        if DB_PATH.exists():
            DB_PATH.unlink()
        init_db()
        return
    init_db()
    cfg = agent_config(config, agent_id)
    starting_cash = float(cfg.get("starting_cash_eur", config.get("starting_cash_eur", 1000.0)))
    with connect() as conn:
        conn.execute("DELETE FROM agent_positions WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM agent_trades WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM agent_decisions WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM agent_snapshots WHERE agent_id = ?", (agent_id,))
        conn.execute(
            "REPLACE INTO agent_accounts (agent_id, name, cash_eur, starting_cash_eur, created_at) VALUES (?, ?, ?, ?, ?)",
            (agent_id, cfg.get("name", agent_id), starting_cash, starting_cash, utc_now()),
        )
        if agent_id == "conservative":
            conn.execute("DELETE FROM positions")
            conn.execute("DELETE FROM trades")
            conn.execute("DELETE FROM decisions")
            conn.execute("DELETE FROM snapshots")
            conn.execute(
                "UPDATE account SET cash_eur = ?, starting_cash_eur = ? WHERE id = 1",
                (starting_cash, starting_cash),
            )


class MarketDataProvider:
    def __init__(self, config):
        self.config = config
        self.fx = config.get("market_data", {}).get("fx_rates_to_eur", {"EUR": 1.0})
        self.timeout = config.get("market_data", {}).get("request_timeout_seconds", 8)
        self.use_demo = config.get("market_data", {}).get("use_demo_on_error", True)

    def get_quote(self, symbol, allow_demo=None):
        if allow_demo is None:
            allow_demo = self.use_demo
        try:
            return self._get_yahoo_quote(symbol)
        except Exception as exc:
            if not allow_demo:
                raise
            return self._demo_quote(symbol, str(exc))

    def _ssl_contexts(self):
        contexts = []
        try:
            import certifi
            contexts.append(ssl.create_default_context(cafile=certifi.where()))
        except Exception:
            contexts.append(ssl.create_default_context())
        if self.config.get("market_data", {}).get("allow_insecure_ssl_fallback", True):
            contexts.append(ssl._create_unverified_context())
        return contexts

    def _get_yahoo_quote(self, symbol):
        encoded = urllib.parse.quote(symbol, safe="")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range=6mo&interval=1d"
        req = urllib.request.Request(url, headers={"User-Agent": "paper-trading-agent/1.0"})
        last_error = None
        data = None
        for context in self._ssl_contexts():
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=context) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except Exception as exc:
                last_error = exc
        if data is None:
            raise last_error or RuntimeError("No se pudo obtener Yahoo Chart")
        result = data.get("chart", {}).get("result") or []
        if not result:
            raise RuntimeError("Yahoo no devolvio datos")
        result = result[0]
        meta = result.get("meta", {})
        currency = meta.get("currency", "EUR")
        price = meta.get("regularMarketPrice") or meta.get("previousClose")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        closes = [c for c in quote.get("close", []) if isinstance(c, (int, float))]
        if not price and closes:
            price = closes[-1]
        if not price:
            raise RuntimeError("Precio no disponible")
        price = float(price)
        fx = float(self.fx.get(currency, 1.0))
        change_pct = None
        if prev:
            change_pct = (price / float(prev) - 1.0) * 100.0
        return {
            "symbol": symbol,
            "ts": utc_now(),
            "price_native": price,
            "price_eur": price * fx,
            "currency": currency,
            "previous_close_native": float(prev) if prev else None,
            "change_pct": change_pct,
            "closes": closes[-120:],
            "source": "yahoo_chart",
        }

    def _demo_quote(self, symbol, error):
        seed = sum(ord(ch) for ch in symbol)
        rng = random.Random(seed)
        base = 20 + (seed % 420)
        closes = []
        price = float(base)
        for i in range(120):
            drift = math.sin((i + seed) / 13) * 0.004
            noise = rng.uniform(-0.018, 0.018)
            price = max(2.0, price * (1 + drift + noise))
            closes.append(round(price, 2))
        current = closes[-1]
        prev = closes[-2]
        return {
            "symbol": symbol,
            "ts": utc_now(),
            "price_native": current,
            "price_eur": current,
            "currency": "EUR",
            "previous_close_native": prev,
            "change_pct": (current / prev - 1) * 100,
            "closes": closes,
            "source": f"demo_fallback: {error[:90]}",
        }


def moving_average(values, window):
    if not values:
        return None
    values = values[-window:]
    return sum(values) / len(values)


def pct_change(a, b):
    if not a or not b:
        return None
    return (a / b - 1.0) * 100.0


def volatility_pct(closes, window=30):
    values = closes[-window:]
    if len(values) < 3:
        return 0.0
    returns = []
    for prev, cur in zip(values, values[1:]):
        if prev:
            returns.append((cur / prev) - 1.0)
    if len(returns) < 2:
        return 0.0
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return math.sqrt(variance) * 100.0


def as_float(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("%", "").replace(",", "")
    if not text or text.lower() in {"none", "null", "nan", "-"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def first_number(data, keys):
    if not isinstance(data, dict):
        return None
    for key in keys:
        value = as_float(data.get(key))
        if value is not None:
            return value
    return None


def first_item(payload):
    if isinstance(payload, list):
        return payload[0] if payload else {}
    return payload if isinstance(payload, dict) else {}


def trend_from_values(values, positive_threshold=0.02):
    values = [v for v in values if v is not None]
    if len(values) < 2:
        return None
    latest = values[0]
    older = values[-1]
    if older == 0:
        return None
    change = (latest - older) / abs(older)
    if change > positive_threshold:
        return "improving"
    if change < -positive_threshold:
        return "declining"
    return "stable"


class FMPFundamentalsProvider:
    def __init__(self, config):
        cfg = config.get("fundamentals", {})
        self.config = cfg
        self.base_url = cfg.get("fmp_base_url", "https://financialmodelingprep.com/stable").rstrip("/")
        self.api_key = cfg.get("fmp_api_key") or os.environ.get(cfg.get("fmp_api_key_env", "FMP_API_KEY"))
        self.timeout = int(cfg.get("request_timeout_seconds", 12))
        self.enabled = cfg.get("provider") == "fmp" and bool(self.api_key)

    def fetch_json(self, endpoint, symbol, **params):
        query = {"symbol": symbol, "apikey": self.api_key}
        query.update({k: v for k, v in params.items() if v is not None})
        url = f"{self.base_url}/{endpoint.lstrip('/')}?{urllib.parse.urlencode(query)}"
        req = urllib.request.Request(url, headers={"User-Agent": "paper-trading-agent/1.0"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def fetch_symbol(self, symbol):
        if not self.enabled:
            return None, ["FMP no configurado: falta FMP_API_KEY o fundamentals.provider=fmp"]

        errors = []

        def get(endpoint, **params):
            try:
                return self.fetch_json(endpoint, symbol, **params)
            except Exception as exc:
                errors.append(f"{endpoint}: {str(exc)[:120]}")
                return None

        income_growth = get("income-statement-growth", period="annual", limit=5)
        income_statement = get("income-statement", period="annual", limit=5)
        ratios_ttm = first_item(get("ratios-ttm"))
        key_metrics_ttm = first_item(get("key-metrics-ttm"))
        balance = first_item(get("balance-sheet-statement", period="annual", limit=1))
        target = first_item(get("price-target-consensus"))
        dcf = first_item(get("levered-discounted-cash-flow"))

        growth_row = first_item(income_growth)
        revenue_growth = first_number(growth_row, [
            "growthRevenue", "revenueGrowth", "growthRevenuePercentage", "revenueGrowthPercentage"
        ])
        if revenue_growth is not None and abs(revenue_growth) <= 1:
            revenue_growth *= 100

        ebitda_growth_values = []
        if isinstance(income_growth, list):
            for row in income_growth[:5]:
                value = first_number(row, ["growthEBITDA", "ebitdaGrowth", "growthEbitda"])
                if value is not None and abs(value) <= 1:
                    value *= 100
                ebitda_growth_values.append(value)
        ebitda_margin_values = []
        net_margin_values = []
        if isinstance(income_statement, list):
            for row in income_statement[:5]:
                revenue = first_number(row, ["revenue"])
                ebitda = first_number(row, ["ebitda"])
                net_income = first_number(row, ["netIncome"])
                if revenue:
                    ebitda_margin_values.append(ebitda / revenue if ebitda is not None else None)
                    net_margin_values.append(net_income / revenue if net_income is not None else None)

        roa = first_number(ratios_ttm, ["returnOnAssetsTTM", "returnOnAssets"])
        if roa is None:
            roa = first_number(key_metrics_ttm, ["roaTTM", "returnOnAssetsTTM"])
        if roa is not None and abs(roa) <= 1:
            roa *= 100

        roe = first_number(ratios_ttm, ["returnOnEquityTTM", "returnOnEquity"])
        if roe is None:
            roe = first_number(key_metrics_ttm, ["roeTTM", "returnOnEquityTTM"])
        if roe is not None and abs(roe) <= 1:
            roe *= 100

        leverage = first_number(ratios_ttm, ["debtEquityRatioTTM", "debtEquityRatio"])
        if leverage is None:
            leverage = first_number(key_metrics_ttm, ["debtToEquityTTM", "debtToEquity"])

        total_debt = first_number(balance, ["totalDebt", "shortTermDebt", "longTermDebt"])
        total_assets = first_number(balance, ["totalAssets"])
        debt_assets = (total_debt / total_assets * 100) if total_debt is not None and total_assets else None

        target_price = first_number(target, [
            "targetConsensus", "targetMedian", "priceTargetAverage", "priceTargetConsensus", "targetMean"
        ])
        intrinsic_value = first_number(dcf, ["dcf", "dcfValue", "intrinsicValue"])

        assumptions = {
            "source_note": "FMP automatic fundamentals",
            "revenue_growth_pct": revenue_growth,
            "ebitda_margin_trend": trend_from_values(ebitda_margin_values) or trend_from_values(ebitda_growth_values),
            "net_margin_trend": trend_from_values(net_margin_values),
            "roa_pct": roa,
            "roe_pct": roe,
            "financial_leverage": leverage,
            "debt_to_assets_pct": debt_assets,
            "target_price_eur": target_price,
            "intrinsic_value_eur": intrinsic_value,
        }
        assumptions = {k: v for k, v in assumptions.items() if v is not None}
        return assumptions, errors


class SECFundamentalsProvider:
    def __init__(self, config):
        cfg = config.get("fundamentals", {})
        self.config = cfg
        self.timeout = int(cfg.get("request_timeout_seconds", 12))
        self.enabled = cfg.get("provider") in {"public_filings", "sec_edgar"}
        self.user_agent = cfg.get("sec_user_agent", "paper-trading-agent local educational project")
        self._ticker_map = None

    def _contexts(self):
        contexts = []
        try:
            import certifi
            contexts.append(ssl.create_default_context(cafile=certifi.where()))
        except Exception:
            contexts.append(ssl.create_default_context())
        if self.config.get("allow_insecure_ssl_fallback", True):
            contexts.append(ssl._create_unverified_context())
        return contexts

    def fetch_json_url(self, url):
        req = urllib.request.Request(url, headers={
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        })
        last_error = None
        for context in self._contexts():
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=context) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except Exception as exc:
                last_error = exc
        raise last_error or RuntimeError("SEC request failed")

    def ticker_map(self):
        if self._ticker_map is None:
            payload = self.fetch_json_url("https://www.sec.gov/files/company_tickers.json")
            self._ticker_map = {
                row["ticker"].upper(): {
                    "cik": str(row["cik_str"]).zfill(10),
                    "title": row.get("title"),
                }
                for row in payload.values()
            }
        return self._ticker_map

    def companyfacts(self, cik):
        return self.fetch_json_url(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json")

    def fact_series(self, facts, tags, units=("USD",), annual=True):
        us_gaap = facts.get("facts", {}).get("us-gaap", {})
        by_period = {}
        for tag in tags:
            tag_payload = us_gaap.get(tag, {})
            for unit in units:
                for item in tag_payload.get("units", {}).get(unit, []):
                    form = item.get("form")
                    if form not in {"10-K", "20-F", "40-F"}:
                        continue
                    if annual and item.get("fp") != "FY":
                        continue
                    if item.get("val") is None:
                        continue
                    if item.get("start") and item.get("end"):
                        start = parse_iso_ts(item["start"] + "T00:00:00+00:00")
                        end = parse_iso_ts(item["end"] + "T00:00:00+00:00")
                        if annual and start and end and not (250 <= (end - start).days <= 400):
                            continue
                    period = item.get("fy") or item.get("end")
                    existing = by_period.get(period)
                    if existing and str(existing.get("filed", "")) > str(item.get("filed", "")):
                        continue
                    by_period[period] = item
        rows = sorted(by_period.values(), key=lambda x: x.get("end", ""), reverse=True)
        return [as_float(row.get("val")) for row in rows if as_float(row.get("val")) is not None]

    def shares_series(self, facts):
        dei = facts.get("facts", {}).get("dei", {})
        us_gaap = facts.get("facts", {}).get("us-gaap", {})
        rows = []
        for source, tag in [(dei, "EntityCommonStockSharesOutstanding"), (us_gaap, "WeightedAverageNumberOfDilutedSharesOutstanding")]:
            for unit in ("shares",):
                rows.extend(source.get(tag, {}).get("units", {}).get(unit, []))
        rows = [row for row in rows if row.get("val") is not None]
        rows.sort(key=lambda x: x.get("end", ""), reverse=True)
        return [as_float(row.get("val")) for row in rows if as_float(row.get("val")) is not None]

    def dcf_intrinsic_value_eur(self, fcf_values, debt, cash, shares, fx_usd_eur):
        latest_fcf = fcf_values[0] if fcf_values else None
        if latest_fcf is None or latest_fcf <= 0 or not shares:
            return None
        if len(fcf_values) >= 2 and fcf_values[1]:
            raw_growth = (latest_fcf / abs(fcf_values[1]) - 1) if fcf_values[1] > 0 else 0.03
        else:
            raw_growth = 0.03
        growth = max(0.02, min(0.08, raw_growth))
        wacc = float(self.config.get("sec_default_wacc_pct", 10.0)) / 100.0
        terminal_growth = float(self.config.get("sec_terminal_growth_pct", 2.5)) / 100.0
        value = 0.0
        fcf = latest_fcf
        for year in range(1, 6):
            fcf *= (1 + growth)
            value += fcf / ((1 + wacc) ** year)
        terminal = fcf * (1 + terminal_growth) / max(0.01, wacc - terminal_growth)
        value += terminal / ((1 + wacc) ** 5)
        equity_value = value + (cash or 0.0) - (debt or 0.0)
        if equity_value <= 0:
            return None
        return equity_value / shares * fx_usd_eur

    def fetch_symbol(self, symbol):
        if not self.enabled:
            return None, ["SEC EDGAR no configurado"]
        if "." in symbol:
            return None, ["SEC EDGAR no cubre este ticker europeo en el universo actual"]

        sec_symbol = symbol.upper().replace(".", "-")
        errors = []
        try:
            entry = self.ticker_map().get(sec_symbol)
            if not entry:
                return None, [f"sin CIK SEC para {symbol}"]
            facts = self.companyfacts(entry["cik"])
        except Exception as exc:
            return None, [f"SEC EDGAR: {str(exc)[:140]}"]

        revenue = self.fact_series(facts, [
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "Revenues",
            "SalesRevenueNet",
        ])
        net_income = self.fact_series(facts, ["NetIncomeLoss", "ProfitLoss"])
        operating_income = self.fact_series(facts, ["OperatingIncomeLoss"])
        assets = self.fact_series(facts, ["Assets"])
        equity = self.fact_series(facts, [
            "StockholdersEquity",
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        ])
        debt_total = self.fact_series(facts, [
            "LongTermDebtAndFinanceLeaseObligations",
            "LongTermDebt",
        ])
        debt_current = self.fact_series(facts, [
            "LongTermDebtAndFinanceLeaseObligationsCurrent",
            "LongTermDebtCurrent",
            "ShortTermBorrowings",
        ])
        debt_noncurrent = self.fact_series(facts, [
            "LongTermDebtAndFinanceLeaseObligationsNoncurrent",
            "LongTermDebtNoncurrent",
        ])
        cash = self.fact_series(facts, [
            "CashAndCashEquivalentsAtCarryingValue",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        ])
        operating_cash = self.fact_series(facts, ["NetCashProvidedByUsedInOperatingActivities"])
        capex = self.fact_series(facts, ["PaymentsToAcquirePropertyPlantAndEquipment"])
        shares = self.shares_series(facts)

        latest_revenue = revenue[0] if revenue else None
        latest_net_income = net_income[0] if net_income else None
        latest_assets = assets[0] if assets else None
        latest_equity = equity[0] if equity else None
        latest_debt = (debt_total[0] if debt_total else None)
        if latest_debt is None and (debt_current or debt_noncurrent):
            latest_debt = (debt_current[0] if debt_current else 0.0) + (debt_noncurrent[0] if debt_noncurrent else 0.0)

        revenue_growth = None
        if len(revenue) >= 2 and revenue[1]:
            revenue_growth = (revenue[0] / revenue[1] - 1) * 100

        net_margin_values = [
            ni / rev for ni, rev in zip(net_income, revenue) if ni is not None and rev
        ]
        operating_margin_values = [
            op / rev for op, rev in zip(operating_income, revenue) if op is not None and rev
        ]
        fcf_values = [
            ocf - cap for ocf, cap in zip(operating_cash, capex) if ocf is not None and cap is not None
        ]

        fx_usd_eur = float(self.config.get("usd_to_eur", self.config.get("fx_usd_eur", 0.92)))
        intrinsic = self.dcf_intrinsic_value_eur(
            fcf_values,
            latest_debt,
            cash[0] if cash else None,
            shares[0] if shares else None,
            fx_usd_eur,
        )

        assumptions = {
            "name": facts.get("entityName") or entry.get("title") or symbol,
            "source_note": "SEC EDGAR automatic fundamentals",
            "revenue_growth_pct": revenue_growth,
            "ebitda_margin_trend": trend_from_values(operating_margin_values),
            "net_margin_trend": trend_from_values(net_margin_values),
            "roa_pct": (latest_net_income / latest_assets * 100) if latest_net_income is not None and latest_assets else None,
            "roe_pct": (latest_net_income / latest_equity * 100) if latest_net_income is not None and latest_equity else None,
            "financial_leverage": (latest_assets / latest_equity) if latest_assets and latest_equity else None,
            "debt_to_assets_pct": (latest_debt / latest_assets * 100) if latest_debt is not None and latest_assets else None,
            "wacc_pct": float(self.config.get("sec_default_wacc_pct", 10.0)),
            "intrinsic_value_eur": intrinsic,
            "_sec_cik": entry["cik"],
        }
        assumptions = {k: v for k, v in assumptions.items() if v is not None}
        if len(revenue) < 2:
            errors.append("revenue history insufficient for growth")
        if not fcf_values:
            errors.append("free cash flow insufficient for DCF")
        return assumptions, errors


class ESEFFundamentalsProvider:
    def __init__(self, config):
        cfg = config.get("fundamentals", {})
        self.config = cfg
        self.timeout = int(cfg.get("request_timeout_seconds", 12))
        self.enabled = cfg.get("provider") in {"public_filings", "esef"}
        self.user_agent = cfg.get("sec_user_agent", "paper-trading-agent local educational project")
        self.lei_map = cfg.get("europe_lei_map", {})

    def _contexts(self):
        contexts = []
        try:
            import certifi
            contexts.append(ssl.create_default_context(cafile=certifi.where()))
        except Exception:
            contexts.append(ssl.create_default_context())
        if self.config.get("allow_insecure_ssl_fallback", True):
            contexts.append(ssl._create_unverified_context())
        return contexts

    def fetch_json_url(self, url, accept="application/json"):
        req = urllib.request.Request(url, headers={
            "User-Agent": self.user_agent,
            "Accept": accept,
        })
        last_error = None
        for context in self._contexts():
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=context) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except Exception as exc:
                last_error = exc
        raise last_error or RuntimeError("ESEF request failed")

    def latest_filing_json(self, lei):
        url = f"https://filings.xbrl.org/api/entities/{lei}/filings?page[size]=1&sort=-processed"
        payload = self.fetch_json_url(url, accept="application/vnd.api+json")
        filings = payload.get("data") or []
        if not filings:
            raise RuntimeError(f"sin filings ESEF para LEI {lei}")
        json_url = filings[0].get("attributes", {}).get("json_url")
        if not json_url:
            raise RuntimeError(f"filing ESEF sin json_url para LEI {lei}")
        return self.fetch_json_url("https://filings.xbrl.org" + json_url), filings[0].get("attributes", {})

    def xbrl_values(self, payload, concept_suffixes, duration=None):
        by_period = {}
        for fact in (payload.get("facts") or {}).values():
            dims = fact.get("dimensions") or {}
            concept = dims.get("concept", "")
            suffix = concept.split(":")[-1]
            if suffix not in concept_suffixes:
                continue
            period = dims.get("period")
            unit = dims.get("unit", "")
            if not period or not unit.startswith("iso4217:"):
                continue
            is_duration = "/" in period
            if duration is not None and is_duration != duration:
                continue
            value = as_float(fact.get("value"))
            if value is None:
                continue
            dim_count = len(dims)
            existing = by_period.get(period)
            if existing is None or dim_count < existing[1]:
                by_period[period] = (value, dim_count)
        periods = sorted(by_period.keys(), reverse=True)
        return [by_period[p][0] for p in periods]

    def fetch_symbol(self, symbol):
        if not self.enabled:
            return None, ["ESEF no configurado"]
        lei = self.lei_map.get(symbol.upper())
        if not lei:
            return None, [f"sin LEI mapeado para {symbol}"]
        try:
            payload, filing = self.latest_filing_json(lei)
        except Exception as exc:
            return None, [f"ESEF: {str(exc)[:140]}"]

        revenue = self.xbrl_values(payload, [
            "RevenueFromContractsWithCustomers",
            "Revenue",
        ], duration=True)
        net_income = self.xbrl_values(payload, ["ProfitLoss"], duration=True)
        operating_income = self.xbrl_values(payload, [
            "ProfitLossFromOperatingActivities",
            "OperatingProfitLoss",
        ], duration=True)
        assets = self.xbrl_values(payload, ["Assets"], duration=False)
        equity = self.xbrl_values(payload, ["Equity"], duration=False)
        cash = self.xbrl_values(payload, ["CashAndCashEquivalents"], duration=False)
        borrowings_current = self.xbrl_values(payload, [
            "CurrentPortionOfLongtermBorrowings",
            "CurrentBorrowings",
        ], duration=False)
        borrowings_noncurrent = self.xbrl_values(payload, [
            "LongtermBorrowings",
            "NoncurrentBorrowings",
        ], duration=False)
        operating_cash = self.xbrl_values(payload, ["CashFlowsFromUsedInOperatingActivities"], duration=True)
        capex = self.xbrl_values(payload, [
            "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
            "PaymentsToAcquirePropertyPlantAndEquipment",
            "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",
        ], duration=True)

        latest_revenue = revenue[0] if revenue else None
        latest_net_income = net_income[0] if net_income else None
        latest_assets = assets[0] if assets else None
        latest_equity = equity[0] if equity else None
        latest_debt = None
        if borrowings_current or borrowings_noncurrent:
            latest_debt = (borrowings_current[0] if borrowings_current else 0.0) + (borrowings_noncurrent[0] if borrowings_noncurrent else 0.0)

        revenue_growth = None
        if len(revenue) >= 2 and revenue[1]:
            revenue_growth = (revenue[0] / revenue[1] - 1) * 100

        net_margin_values = [
            ni / rev for ni, rev in zip(net_income, revenue) if ni is not None and rev
        ]
        operating_margin_values = [
            op / rev for op, rev in zip(operating_income, revenue) if op is not None and rev
        ]

        assumptions = {
            "source_note": "ESEF filings.xbrl.org automatic fundamentals",
            "revenue_growth_pct": revenue_growth,
            "ebitda_margin_trend": trend_from_values(operating_margin_values),
            "net_margin_trend": trend_from_values(net_margin_values),
            "roa_pct": (latest_net_income / latest_assets * 100) if latest_net_income is not None and latest_assets else None,
            "roe_pct": (latest_net_income / latest_equity * 100) if latest_net_income is not None and latest_equity else None,
            "financial_leverage": (latest_assets / latest_equity) if latest_assets and latest_equity else None,
            "debt_to_assets_pct": (latest_debt / latest_assets * 100) if latest_debt is not None and latest_assets else None,
            "wacc_pct": float(self.config.get("esef_default_wacc_pct", 10.0)),
            "_esef_lei": lei,
            "_esef_period_end": filing.get("period_end"),
        }
        assumptions = {k: v for k, v in assumptions.items() if v is not None}
        errors = []
        if not revenue:
            errors.append("ESEF revenue concept not found")
        if not latest_assets or not latest_equity:
            errors.append("ESEF balance sheet concepts incomplete")
        if not operating_cash or not capex:
            errors.append("ESEF free cash flow incomplete")
        return assumptions, errors


class PublicFilingsFundamentalsProvider:
    def __init__(self, config):
        self.sec = SECFundamentalsProvider(config)
        self.esef = ESEFFundamentalsProvider(config)
        self.enabled = self.sec.enabled or self.esef.enabled

    def fetch_symbol(self, symbol):
        if "." in symbol:
            return self.esef.fetch_symbol(symbol)
        return self.sec.fetch_symbol(symbol)


def cached_fundamental_row(conn, symbol):
    return conn.execute("SELECT * FROM company_fundamentals WHERE symbol = ?", (symbol,)).fetchone()


def cached_fundamentals_are_fresh(row, max_age_hours):
    if not row:
        return False
    try:
        if not json.loads(row["data_json"]):
            return False
    except json.JSONDecodeError:
        return False
    ts = parse_iso_ts(row["ts"])
    if not ts:
        return False
    return (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds() < max_age_hours * 3600


def save_fundamentals(conn, symbol, provider, data, errors):
    conn.execute(
        "REPLACE INTO company_fundamentals (symbol, ts, provider, data_json, errors_json) VALUES (?, ?, ?, ?, ?)",
        (symbol, utc_now(), provider, json.dumps(data), json.dumps(errors)),
    )


def load_fundamentals(conn, symbol):
    if conn is None:
        return {}
    row = cached_fundamental_row(conn, symbol)
    if not row:
        return {}
    try:
        data = json.loads(row["data_json"])
    except json.JSONDecodeError:
        data = {}
    if data:
        data["_fundamental_provider"] = row["provider"]
        data["_fundamental_ts"] = row["ts"]
    return data


def company_assumptions(config, symbol, conn=None):
    auto = load_fundamentals(conn, symbol)
    manual = config.get("company_assumptions", {}).get(symbol, {})
    merged = dict(auto)
    merged.update(manual)
    return merged


def refresh_fundamentals(conn, config, symbols):
    cfg = config.get("fundamentals", {})
    provider_name = cfg.get("provider")
    if provider_name == "public_filings":
        provider = PublicFilingsFundamentalsProvider(config)
    elif provider_name == "sec_edgar":
        provider = SECFundamentalsProvider(config)
    elif provider_name == "esef":
        provider = ESEFFundamentalsProvider(config)
    else:
        provider = FMPFundamentalsProvider(config)
    if not provider.enabled:
        return {"enabled": False, "updated": 0, "reason": f"{provider_name} no configurado"}
    max_age = float(cfg.get("cache_hours", 24))
    max_refreshes = int(cfg.get("max_refreshes_per_cycle", 3))
    updated = 0
    for symbol in stable_unique(symbols):
        if updated >= max_refreshes:
            break
        row = cached_fundamental_row(conn, symbol)
        if cached_fundamentals_are_fresh(row, max_age):
            continue
        data, errors = provider.fetch_symbol(symbol)
        if data is None:
            save_fundamentals(conn, symbol, provider_name, {}, errors)
        else:
            save_fundamentals(conn, symbol, provider_name, data, errors)
        updated += 1
    return {"enabled": True, "updated": updated}


def score_company(symbol, quote, config, conn=None):
    assumptions = company_assumptions(config, symbol, conn)
    strategy = config.get("strategy", {})
    closes = quote.get("closes") or []
    price_eur = quote["price_eur"]

    score = 0.0
    max_score = 0.0
    reasons = []

    def add(points, possible, text=None):
        nonlocal score, max_score
        score += points
        max_score += possible
        if text:
            reasons.append(text)

    growth = assumptions.get("revenue_growth_pct")
    if growth is not None:
        add(14 if growth >= 10 else max(-8, growth), 14, f"crecimiento ingresos {growth:.1f}%")
    else:
        add(0, 8, "sin crecimiento informado")

    ebitda_trend = assumptions.get("ebitda_margin_trend")
    if ebitda_trend:
        add({"improving": 10, "stable": 6, "declining": -6}.get(ebitda_trend, 0), 10, f"margen EBITDA {ebitda_trend}")
    else:
        add(0, 5, "sin tendencia EBITDA")

    net_trend = assumptions.get("net_margin_trend")
    if net_trend:
        add({"improving": 10, "stable": 6, "declining": -6}.get(net_trend, 0), 10, f"margen neto {net_trend}")
    else:
        add(0, 5, "sin tendencia margen neto")

    roa = assumptions.get("roa_pct")
    if roa is not None:
        add(10 if roa >= 6 else -5, 10, f"ROA {roa:.1f}%")
    else:
        add(0, 5, "sin ROA")

    roe = assumptions.get("roe_pct")
    if roe is not None:
        add(10 if roe >= 10 else -5, 10, f"ROE {roe:.1f}%")
    else:
        add(0, 5, "sin ROE")

    leverage = assumptions.get("financial_leverage")
    if leverage is not None:
        add(8 if 1.2 <= leverage <= 4.0 else -8, 8, f"apalancamiento {leverage:.1f}")
    else:
        add(0, 4, "sin apalancamiento")

    debt_assets = assumptions.get("debt_to_assets_pct")
    if debt_assets is not None:
        add(10 if debt_assets < 50 else -10, 10, f"deuda/activos {debt_assets:.1f}%")
    else:
        add(0, 5, "sin deuda/activos")

    moat = assumptions.get("moat", "none")
    add({"significant": 10, "moderate": 6, "weak": 2, "none": 0}.get(moat, 0), 10, f"moat {moat}")

    wacc = assumptions.get("wacc_pct")
    if wacc is not None:
        if wacc <= 10:
            add(6, 6, f"WACC {wacc:.1f}%")
        elif wacc <= 14:
            add(1, 6, f"WACC {wacc:.1f}%")
        else:
            add(-6, 6, f"WACC alto {wacc:.1f}%")
    else:
        add(0, 3, "sin WACC")

    target = assumptions.get("target_price_eur") or assumptions.get("intrinsic_value_eur")
    upside_pct = None
    if target:
        target = float(target)
        upside_pct = pct_change(target, price_eur)
    elif assumptions.get("expected_upside_pct") is not None:
        upside_pct = float(assumptions["expected_upside_pct"])
        target = price_eur * (1 + upside_pct / 100)

    if upside_pct is not None:
        if upside_pct >= strategy.get("buy_upside_pct", 25.0):
            add(22, 22, f"upside {upside_pct:.1f}% superior a 25%")
        elif upside_pct >= strategy.get("hold_upside_pct", 10.0):
            add(10, 22, f"upside {upside_pct:.1f}% en zona hold")
        else:
            add(-18, 22, f"upside {upside_pct:.1f}% inferior a 10%")
    else:
        add(0, 8, "sin target intrinseco")

    provider_name = assumptions.get("_fundamental_provider")
    if provider_name:
        reasons.insert(0, f"fundamentales {provider_name} cargados")
    elif config.get("fundamentals", {}).get("provider"):
        reasons.insert(0, f"sin fundamentales {config.get('fundamentals', {}).get('provider')} cargados")

    ma20 = moving_average(closes, 20)
    ma60 = moving_average(closes, 60)
    mom20 = pct_change(price_eur, ma20) if ma20 else None
    mom60 = pct_change(price_eur, ma60) if ma60 else None
    vol = volatility_pct(closes, 30)

    technical = 50.0
    if mom20 is not None:
        technical += max(-18, min(18, mom20 * 1.4))
    if mom60 is not None:
        technical += max(-12, min(12, mom60 * 0.7))
    technical -= max(0, vol - strategy.get("max_volatility_pct", 8.0)) * 1.5
    technical = max(0, min(100, technical))

    fundamental_score = (score / max_score) * 100 if max_score else 45.0
    combined = fundamental_score * 0.72 + technical * 0.28
    confidence = min(100.0, 45 + max_score * 0.45)

    return {
        "symbol": symbol,
        "name": assumptions.get("name", symbol),
        "score": round(combined, 1),
        "fundamental_score": round(fundamental_score, 1),
        "technical_score": round(technical, 1),
        "confidence": round(confidence, 1),
        "target_eur": round(target, 4) if target else None,
        "upside_pct": round(upside_pct, 2) if upside_pct is not None else None,
        "momentum_20d_pct": round(mom20, 2) if mom20 is not None else None,
        "momentum_60d_pct": round(mom60, 2) if mom60 is not None else None,
        "volatility_30d_pct": round(vol, 2),
        "fundamental_provider": assumptions.get("_fundamental_provider") or ("manual" if assumptions else None),
        "fundamental_ts": assumptions.get("_fundamental_ts"),
        "rationale": "; ".join(reasons[:8]),
    }


def score_short_term(symbol, quote, config):
    closes = quote.get("closes") or []
    price = quote["price_eur"]
    strategy = merged_strategy(config, "short_term")
    if len(closes) < 12:
        return {
            "symbol": symbol,
            "name": config.get("company_assumptions", {}).get(symbol, {}).get("name", symbol),
            "score": 45.0,
            "fundamental_score": None,
            "technical_score": 45.0,
            "confidence": 35.0,
            "target_eur": None,
            "upside_pct": None,
            "momentum_20d_pct": None,
            "momentum_60d_pct": None,
            "volatility_30d_pct": 0.0,
            "rationale": "historial insuficiente para estrategia short term",
        }

    ma5 = moving_average(closes, 5)
    ma10 = moving_average(closes, 10)
    ma20 = moving_average(closes, 20)
    mom1 = pct_change(price, closes[-2]) if len(closes) >= 2 else 0.0
    mom5 = pct_change(price, ma5) if ma5 else 0.0
    mom10 = pct_change(price, ma10) if ma10 else 0.0
    mom20 = pct_change(price, ma20) if ma20 else 0.0
    vol = volatility_pct(closes, 20)
    recent_high = max(closes[-20:]) if len(closes) >= 20 else max(closes)
    recent_low = min(closes[-20:]) if len(closes) >= 20 else min(closes)

    score = 50.0
    score += max(-18, min(18, mom1 * 4.0))
    score += max(-18, min(18, mom5 * 2.5))
    score += max(-12, min(12, mom10 * 1.5))
    if price >= recent_high * 0.995:
        score += 10
    if price <= recent_low * 1.015:
        score -= 10
    if 1.0 <= vol <= strategy.get("max_intraday_volatility_pct", 7.0):
        score += 6
    elif vol > strategy.get("panic_volatility_pct", 12.0):
        score -= 18
    elif vol < 0.5:
        score -= 5

    score = max(0.0, min(100.0, score))
    confidence = min(92.0, 45.0 + min(len(closes), 120) * 0.35)
    rationale = (
        f"short term: mom1 {mom1:.1f}%, mom5 {mom5:.1f}%, mom10 {mom10:.1f}%, "
        f"precio {'cerca de maximo 20d' if price >= recent_high * 0.995 else 'sin breakout 20d'}, "
        f"volatilidad {vol:.1f}%"
    )
    return {
        "symbol": symbol,
        "name": config.get("company_assumptions", {}).get(symbol, {}).get("name", symbol),
        "score": round(score, 1),
        "fundamental_score": None,
        "technical_score": round(score, 1),
        "confidence": round(confidence, 1),
        "target_eur": None,
        "upside_pct": None,
        "momentum_20d_pct": round(mom20, 2) if mom20 is not None else None,
        "momentum_60d_pct": None,
        "volatility_30d_pct": round(vol, 2),
        "rationale": rationale,
    }


def save_price_cache(conn, quote):
    conn.execute(
        "REPLACE INTO price_cache (symbol, ts, price_native, price_eur, currency, previous_close_native, change_pct, closes_json, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            quote["symbol"],
            quote["ts"],
            quote["price_native"],
            quote["price_eur"],
            quote["currency"],
            quote.get("previous_close_native"),
            quote.get("change_pct"),
            json.dumps(quote.get("closes", [])),
            quote["source"],
        ),
    )


def should_refresh_price(cached, min_age_seconds):
    if not cached:
        return True
    ts = parse_iso_ts(cached["ts"])
    if not ts:
        return True
    age = datetime.now(timezone.utc) - ts.astimezone(timezone.utc)
    return age.total_seconds() >= min_age_seconds


def refresh_open_position_prices(conn, config, agent_ids=None):
    market_cfg = config.get("market_data", {})
    if not market_cfg.get("refresh_positions_on_state", True):
        return
    min_age = int(market_cfg.get("position_price_refresh_seconds", 60))
    params = []
    where = ""
    if agent_ids:
        placeholders = ",".join("?" for _ in agent_ids)
        where = f"WHERE agent_id IN ({placeholders})"
        params.extend(agent_ids)
    symbols = [
        row["symbol"]
        for row in conn.execute(
            f"SELECT DISTINCT symbol FROM agent_positions {where} ORDER BY symbol",
            params,
        ).fetchall()
    ]
    if not symbols:
        return
    provider = MarketDataProvider(config)
    for symbol in symbols:
        cached = conn.execute("SELECT * FROM price_cache WHERE symbol = ?", (symbol,)).fetchone()
        if not should_refresh_price(cached, min_age):
            continue
        try:
            quote = provider.get_quote(symbol, allow_demo=False)
            save_price_cache(conn, quote)
        except Exception:
            continue


class PaperBroker:
    def __init__(self, config, agent_id):
        self.config = config
        self.agent_id = agent_id

    def account(self, conn):
        return conn.execute(
            "SELECT * FROM agent_accounts WHERE agent_id = ?",
            (self.agent_id,),
        ).fetchone()

    def positions(self, conn):
        return conn.execute(
            "SELECT * FROM agent_positions WHERE agent_id = ? ORDER BY symbol",
            (self.agent_id,),
        ).fetchall()

    def position(self, conn, symbol):
        return conn.execute(
            "SELECT * FROM agent_positions WHERE agent_id = ? AND symbol = ?",
            (self.agent_id, symbol),
        ).fetchone()

    def portfolio_value(self, conn):
        cash = self.account(conn)["cash_eur"]
        positions_value = 0.0
        for pos in self.positions(conn):
            cached = conn.execute("SELECT price_eur FROM price_cache WHERE symbol = ?", (pos["symbol"],)).fetchone()
            if cached:
                positions_value += pos["quantity"] * cached["price_eur"]
            else:
                positions_value += pos["quantity"] * pos["avg_cost_eur"]
        return cash, positions_value, cash + positions_value

    def buy(self, conn, symbol, quote, eur_amount, reason, confidence):
        risk = merged_risk(self.config, self.agent_id)
        cash = self.account(conn)["cash_eur"]
        min_trade = risk.get("min_trade_eur", 25.0)
        eur_amount = min(eur_amount, cash - risk.get("min_cash_reserve_eur", 50.0))
        if eur_amount < min_trade:
            return None
        qty = eur_amount / quote["price_eur"]
        pos = self.position(conn, symbol)
        if pos:
            old_qty = pos["quantity"]
            new_qty = old_qty + qty
            avg_eur = ((old_qty * pos["avg_cost_eur"]) + eur_amount) / new_qty
            avg_native = ((old_qty * pos["avg_cost_native"]) + qty * quote["price_native"]) / new_qty
            conn.execute(
                "UPDATE agent_positions SET quantity = ?, avg_cost_eur = ?, avg_cost_native = ?, currency = ?, updated_at = ? WHERE agent_id = ? AND symbol = ?",
                (new_qty, avg_eur, avg_native, quote["currency"], utc_now(), self.agent_id, symbol),
            )
        else:
            conn.execute(
                "INSERT INTO agent_positions (agent_id, symbol, quantity, avg_cost_eur, avg_cost_native, currency, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self.agent_id, symbol, qty, quote["price_eur"], quote["price_native"], quote["currency"], utc_now()),
            )
        new_cash = cash - eur_amount
        conn.execute("UPDATE agent_accounts SET cash_eur = ? WHERE agent_id = ?", (new_cash, self.agent_id))
        conn.execute(
            "INSERT INTO agent_trades (agent_id, ts, symbol, side, quantity, price_native, price_eur, currency, gross_value_eur, cash_after_eur, realized_pnl_eur, confidence, reason) VALUES (?, ?, ?, 'BUY', ?, ?, ?, ?, ?, ?, 0, ?, ?)",
            (self.agent_id, utc_now(), symbol, qty, quote["price_native"], quote["price_eur"], quote["currency"], eur_amount, new_cash, confidence, reason),
        )
        return qty

    def sell(self, conn, symbol, quote, reason, confidence):
        pos = self.position(conn, symbol)
        if not pos:
            return None
        qty = pos["quantity"]
        gross = qty * quote["price_eur"]
        pnl = gross - qty * pos["avg_cost_eur"]
        cash = self.account(conn)["cash_eur"] + gross
        conn.execute("DELETE FROM agent_positions WHERE agent_id = ? AND symbol = ?", (self.agent_id, symbol))
        conn.execute("UPDATE agent_accounts SET cash_eur = ? WHERE agent_id = ?", (cash, self.agent_id))
        conn.execute(
            "INSERT INTO agent_trades (agent_id, ts, symbol, side, quantity, price_native, price_eur, currency, gross_value_eur, cash_after_eur, realized_pnl_eur, confidence, reason) VALUES (?, ?, ?, 'SELL', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.agent_id, utc_now(), symbol, qty, quote["price_native"], quote["price_eur"], quote["currency"], gross, cash, pnl, confidence, reason),
        )
        return qty


def choose_action(conn, broker, symbol, quote, analysis, config, agent_id):
    strategy = merged_strategy(config, agent_id)
    risk = merged_risk(config, agent_id)
    mode = agent_config(config, agent_id).get("mode", "fundamental")
    pos = broker.position(conn, symbol)
    score = analysis["score"]
    upside = analysis.get("upside_pct")
    action = "WATCH"
    reason = analysis["rationale"]

    if pos:
        pnl_pct = (quote["price_eur"] / pos["avg_cost_eur"] - 1.0) * 100.0
        if pnl_pct <= risk.get("stop_loss_pct", -8.0):
            return "SELL", f"stop loss {pnl_pct:.1f}% activado; {reason}"
        if pnl_pct >= risk.get("take_profit_pct", 18.0) and (upside is None or upside < strategy.get("buy_upside_pct", 25.0)):
            return "SELL", f"take profit {pnl_pct:.1f}% y sin upside suficiente; {reason}"
        if mode == "short_term" and score < strategy.get("sell_score", 52):
            return "SELL", f"salida short term: score {score:.1f} pierde momentum; P/L {pnl_pct:.1f}%; {reason}"
        if upside is not None and upside < strategy.get("hold_upside_pct", 10.0):
            return "SELL", f"upside {upside:.1f}% menor que 10%; regla de slides indica vender; {reason}"
        if score < strategy.get("sell_score", 42):
            return "SELL", f"score {score:.1f} por debajo del umbral de venta; {reason}"
        return "HOLD", f"posicion abierta, score {score:.1f}; {reason}"

    if mode == "short_term":
        if score >= strategy.get("buy_score", 72):
            return "BUY", f"entrada short term agresiva: score tecnico {score:.1f}; {reason}"
        return "WATCH", f"short term sin setup suficiente; score {score:.1f}; {reason}"

    if upside is not None and upside >= strategy.get("buy_upside_pct", 25.0) and score >= 58:
        return "BUY", f"upside {upside:.1f}% mayor que 25%; regla de slides indica compra; {reason}"

    if score >= strategy.get("buy_score", 70):
        if config.get("strategy", {}).get("require_positive_momentum_for_buy") and (analysis.get("momentum_20d_pct") or 0) < 0:
            return "WATCH", f"score alto pero momentum 20d negativo; {reason}"
        return "BUY", f"score combinado {score:.1f} supera umbral de compra; {reason}"

    return action, f"sin margen de seguridad suficiente; score {score:.1f}; {reason}"


def run_agent_once(agent_id=None):
    config = load_config()
    init_db()
    provider = MarketDataProvider(config)
    decisions = []
    with connect() as conn:
        agents = get_agents_config(config)
        agent_ids = [agent_id] if agent_id else list(agents.keys())
        for current_agent_id in agent_ids:
            cfg = agent_config(config, current_agent_id)
            if not cfg.get("enabled", True):
                continue
            broker = PaperBroker(config, current_agent_id)
            symbols = discover_symbols(config, provider, current_agent_id, conn)
            mode = cfg.get("mode", "fundamental")
            risk = merged_risk(config, current_agent_id)
            if mode == "fundamental":
                refresh_fundamentals(conn, config, symbols)
            for symbol in symbols:
                try:
                    quote = provider.get_quote(symbol, allow_demo=config.get("market_data", {}).get("use_demo_for_trading", False))
                except Exception as exc:
                    reason = f"precio real no disponible; no se opera con datos demo: {str(exc)[:120]}"
                    conn.execute(
                        "INSERT INTO agent_decisions (agent_id, ts, symbol, action, score, confidence, price_native, price_eur, target_eur, upside_pct, rationale) VALUES (?, ?, ?, 'WATCH', 0, 0, 0, 0, NULL, NULL, ?)",
                        (current_agent_id, utc_now(), symbol, reason),
                    )
                    decisions.append({"agent_id": current_agent_id, "agent_name": agent_name(config, current_agent_id), "symbol": symbol, "action": "WATCH", "reason": reason, "analysis": {"score": 0, "confidence": 0}, "quote": None, "executed_quantity": None})
                    continue
                save_price_cache(conn, quote)
                analysis = score_short_term(symbol, quote, config) if mode == "short_term" else score_company(symbol, quote, config, conn)
                action, reason = choose_action(conn, broker, symbol, quote, analysis, config, current_agent_id)
                session = market_status(symbol)
                if action in {"BUY", "SELL"} and not session["is_open"]:
                    original_action = action
                    action = "WATCH" if original_action == "BUY" else "HOLD"
                    reason = (
                        f"mercado cerrado ({session['timezone']} {session['local_time']}, "
                        f"horario {session['open_time']}-{session['close_time']}); "
                        f"senal {original_action} no ejecutada; {reason}"
                    )
                executed = None
                if action == "BUY":
                    open_positions = len(broker.positions(conn))
                    already = broker.position(conn, symbol)
                    cash, positions_value, total = broker.portfolio_value(conn)
                    max_position_value = total * risk.get("max_position_pct", 0.25)
                    current_position_value = (already["quantity"] * quote["price_eur"]) if already else 0.0
                    room = max_position_value - current_position_value
                    eur_amount = min(cash * risk.get("trade_fraction_of_available_cash", 0.35), room)
                    if already or open_positions < risk.get("max_open_positions", 6):
                        executed = broker.buy(conn, symbol, quote, eur_amount, reason, analysis["confidence"])
                    if not executed:
                        action = "WATCH"
                        reason = "compra omitida por limites de cash, posicion o trade minimo; " + reason
                elif action == "SELL":
                    executed = broker.sell(conn, symbol, quote, reason, analysis["confidence"])
                    if not executed:
                        action = "WATCH"
                        reason = "venta omitida porque no hay posicion abierta; " + reason
                conn.execute(
                    "INSERT INTO agent_decisions (agent_id, ts, symbol, action, score, confidence, price_native, price_eur, target_eur, upside_pct, rationale) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (current_agent_id, utc_now(), symbol, action, analysis["score"], analysis["confidence"], quote["price_native"], quote["price_eur"], analysis.get("target_eur"), analysis.get("upside_pct"), reason),
                )
                decisions.append({"agent_id": current_agent_id, "agent_name": agent_name(config, current_agent_id), "symbol": symbol, "action": action, "reason": reason, "analysis": analysis, "quote": quote, "executed_quantity": executed})
            cash, positions_value, total = broker.portfolio_value(conn)
            conn.execute(
                "INSERT INTO agent_snapshots (agent_id, ts, cash_eur, positions_value_eur, total_equity_eur) VALUES (?, ?, ?, ?, ?)",
                (current_agent_id, utc_now(), cash, positions_value, total),
            )
        conn.commit()
    return decisions


def rows_to_dicts(rows):
    return [dict(r) for r in rows]


def get_agent_summary(conn, agent_id):
    account = conn.execute(
        "SELECT * FROM agent_accounts WHERE agent_id = ?",
        (agent_id,),
    ).fetchone()
    if not account:
        return None
    positions_value = 0.0
    for pos in conn.execute(
        "SELECT * FROM agent_positions WHERE agent_id = ?",
        (agent_id,),
    ).fetchall():
        cached = conn.execute("SELECT price_eur FROM price_cache WHERE symbol = ?", (pos["symbol"],)).fetchone()
        positions_value += pos["quantity"] * (cached["price_eur"] if cached else pos["avg_cost_eur"])
    total = account["cash_eur"] + positions_value
    realized = conn.execute(
        "SELECT COALESCE(SUM(realized_pnl_eur), 0) AS pnl FROM agent_trades WHERE agent_id = ? AND side = 'SELL'",
        (agent_id,),
    ).fetchone()["pnl"]
    return {
        "agent_id": agent_id,
        "cash_eur": account["cash_eur"],
        "positions_value_eur": positions_value,
        "total_equity_eur": total,
        "total_pnl_eur": total - account["starting_cash_eur"],
        "total_pnl_pct": (total / account["starting_cash_eur"] - 1) * 100 if account["starting_cash_eur"] else 0,
        "realized_pnl_eur": realized,
    }


def get_state(agent_id="conservative"):
    init_db()
    config = load_config()
    if agent_id not in get_agents_config(config):
        agent_id = "conservative"
    with connect() as conn:
        refresh_open_position_prices(conn, config, list(get_agents_config(config).keys()))
        conn.commit()
        account = dict(conn.execute("SELECT * FROM agent_accounts WHERE agent_id = ?", (agent_id,)).fetchone())
        price_rows = {r["symbol"]: dict(r) for r in conn.execute("SELECT * FROM price_cache").fetchall()}
        target_rows = {}
        for target_row in conn.execute(
            "SELECT symbol, target_eur, upside_pct, ts FROM agent_decisions WHERE agent_id = ? AND target_eur IS NOT NULL ORDER BY id DESC",
            (agent_id,),
        ).fetchall():
            target_rows.setdefault(target_row["symbol"], dict(target_row))
        positions = []
        positions_value = 0.0
        unrealized = 0.0
        for row in conn.execute("SELECT * FROM agent_positions WHERE agent_id = ? ORDER BY symbol", (agent_id,)).fetchall():
            pos = dict(row)
            quote = price_rows.get(pos["symbol"])
            current = quote["price_eur"] if quote else pos["avg_cost_eur"]
            value = pos["quantity"] * current
            pnl = value - pos["quantity"] * pos["avg_cost_eur"]
            target = target_rows.get(pos["symbol"])
            positions_value += value
            unrealized += pnl
            pos.update({
                "current_price_eur": current,
                "market_value_eur": value,
                "unrealized_pnl_eur": pnl,
                "unrealized_pnl_pct": (current / pos["avg_cost_eur"] - 1) * 100 if pos["avg_cost_eur"] else 0,
                "source": quote["source"] if quote else "avg_cost",
                "price_ts": quote["ts"] if quote else None,
                "target_price_eur": target["target_eur"] if target else None,
                "target_upside_pct": target["upside_pct"] if target else None,
                "target_ts": target["ts"] if target else None,
            })
            positions.append(pos)
        trades = rows_to_dicts(conn.execute("SELECT * FROM agent_trades WHERE agent_id = ? ORDER BY id DESC LIMIT 80", (agent_id,)).fetchall())
        decisions = rows_to_dicts(conn.execute("SELECT * FROM agent_decisions WHERE agent_id = ? ORDER BY id DESC LIMIT 80", (agent_id,)).fetchall())
        prices = rows_to_dicts(conn.execute("SELECT symbol, ts, price_native, price_eur, currency, change_pct, source FROM price_cache ORDER BY symbol").fetchall())
        snapshots = rows_to_dicts(conn.execute("SELECT * FROM agent_snapshots WHERE agent_id = ? ORDER BY id DESC LIMIT 80", (agent_id,)).fetchall())
        realized = conn.execute("SELECT COALESCE(SUM(realized_pnl_eur), 0) AS pnl FROM agent_trades WHERE agent_id = ? AND side = 'SELL'", (agent_id,)).fetchone()["pnl"]
        total = account["cash_eur"] + positions_value
        agents = get_agents_config(config)
        compare = []
        for current_agent_id, cfg in agents.items():
            summary = get_agent_summary(conn, current_agent_id)
            if summary:
                summary.update({
                    "name": cfg.get("name", current_agent_id),
                    "mode": cfg.get("mode", "fundamental"),
                    "enabled": cfg.get("enabled", True),
                })
                compare.append(summary)
        return {
            "ts": utc_now(),
            "selected_agent_id": agent_id,
            "agents": [
                {
                    "agent_id": current_agent_id,
                    "name": cfg.get("name", current_agent_id),
                    "mode": cfg.get("mode", "fundamental"),
                    "enabled": cfg.get("enabled", True),
                }
                for current_agent_id, cfg in agents.items()
            ],
            "compare": compare,
            "config": {
                "base_currency": config.get("base_currency", "EUR"),
                "watchlist": config.get("watchlist", []),
                "dynamic_universe": config.get("dynamic_universe", {}),
                "poll_interval_seconds": agent_config(config, agent_id).get("poll_interval_seconds", config.get("poll_interval_seconds")),
                "agent_enabled": agent_config(config, agent_id).get("enabled", True),
            },
            "account": account,
            "summary": {
                "cash_eur": account["cash_eur"],
                "positions_value_eur": positions_value,
                "total_equity_eur": total,
                "total_pnl_eur": total - account["starting_cash_eur"],
                "total_pnl_pct": (total / account["starting_cash_eur"] - 1) * 100 if account["starting_cash_eur"] else 0,
                "realized_pnl_eur": realized,
                "unrealized_pnl_eur": unrealized,
            },
            "positions": positions,
            "trades": trades,
            "decisions": decisions,
            "prices": prices,
            "snapshots": list(reversed(snapshots)),
        }


class AppHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC_DIR), **kwargs)

    def end_headers(self):
        # The dashboard is local and changes while the agent is running; never
        # let the browser keep an older HTML or JavaScript version.
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        super().end_headers()

    def json_response(self, status, payload):
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        agent_id = query.get("agent", ["conservative"])[0]
        if parsed.path == "/api/state":
            self.json_response(200, get_state(agent_id))
            return
        if parsed.path == "/api/config":
            self.json_response(200, load_config())
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        agent_id = query.get("agent", ["all"])[0]
        selected_agent = None if agent_id == "all" else agent_id
        if parsed.path == "/api/tick":
            decisions = run_agent_once(selected_agent)
            state_agent = "conservative" if selected_agent is None else selected_agent
            self.json_response(200, {"ok": True, "decisions": decisions, "state": get_state(state_agent)})
            return
        if parsed.path == "/api/toggle-agent":
            config = load_config()
            target_agent = "conservative" if selected_agent is None else selected_agent
            config.setdefault("agents", {}).setdefault(target_agent, {"name": target_agent})
            config["agents"][target_agent]["enabled"] = not config["agents"][target_agent].get("enabled", True)
            save_config(config)
            self.json_response(200, {"ok": True, "agent_enabled": config["agents"][target_agent]["enabled"]})
            return
        if parsed.path == "/api/reset":
            reset_target = None if agent_id == "all" else agent_id
            reset_db(reset_target)
            self.json_response(200, {"ok": True, "state": get_state("conservative" if reset_target is None else reset_target)})
            return
        self.json_response(404, {"error": "not found"})


class AgentLoop(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.last_run = {}

    def run(self):
        while True:
            try:
                config = load_config()
                for agent_id, cfg in get_agents_config(config).items():
                    if not cfg.get("enabled", True):
                        continue
                    interval = max(30, int(cfg.get("poll_interval_seconds", config.get("poll_interval_seconds", 300))))
                    if time.time() - self.last_run.get(agent_id, 0) >= interval:
                        run_agent_once(agent_id)
                        self.last_run[agent_id] = time.time()
                time.sleep(5)
            except Exception as exc:
                print(f"[agent-loop] error: {exc}")
                time.sleep(15)


def print_tick_summary(agent_id, decisions):
    counts = {}
    for decision in decisions:
        counts[decision["action"]] = counts.get(decision["action"], 0) + 1
    state = get_state(agent_id if agent_id != "all" else "conservative")
    summary = state["summary"]
    print(json.dumps({
        "ok": True,
        "agent": agent_id,
        "decisions": len(decisions),
        "actions": counts,
        "cash_eur": round(summary["cash_eur"], 2),
        "total_equity_eur": round(summary["total_equity_eur"], 2),
        "total_pnl_eur": round(summary["total_pnl_eur"], 2),
    }, indent=2))


def run_tick_with_lock(requested):
    DATA_DIR.mkdir(exist_ok=True)
    lock_path = DATA_DIR / "agent_tick.lock"
    with lock_path.open("w") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        agent_id = None if requested == "all" else requested
        decisions = run_agent_once(agent_id)
        print_tick_summary(requested, decisions)
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--tick":
        requested = sys.argv[2] if len(sys.argv) >= 3 else "all"
        run_tick_with_lock(requested)
        return

    init_db()
    if load_config().get("dashboard_runs_agents", False):
        AgentLoop().start()
    host = "127.0.0.1"
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"Dashboard: http://{host}:{port}")
    print("Agente local activo mientras este proceso siga abierto.")
    server.serve_forever()


if __name__ == "__main__":
    main()
