#!/usr/bin/env python3
"""LaLiga pre-match odds logger (single-shot mode for GitHub Actions)."""
from __future__ import annotations
import csv
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CSV_PATH = Path("resumen_laliga.csv")
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
MAX_FAV = 2.15
FIELDS = [
    "ts_utc", "mins_to_ko", "market_id", "event_name", "kickoff_utc",
    "runner_name", "back_1_p", "lay_1_p", "pin_odds", "pin_fair_odds"
]


def utcnow():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_dt(v):
    if not v:
        return None
    try:
        s = str(v).replace("Z", "+00:00")
        d = datetime.fromisoformat(s)
        return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
    except Exception:
        return None


def norm_name(s):
    s = str(s or "").lower()
    s = s.replace("fc", " ").replace("cf", " ").replace("ud", " ")
    s = re.sub(r"[^a-z0-9áéíóúüñ ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def fetch_odds():
    if not ODDS_API_KEY:
        raise RuntimeError("Falta la variable de entorno ODDS_API_KEY (configúrala en GitHub Secrets).")
    url = "https://api.the-odds-api.com/v4/sports/soccer_spain_la_liga/odds"
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": "eu,uk",
        "markets": "h2h,h2h_lay",
        "bookmakers": "pinnacle,betfair_ex_eu"
    }
    full_url = f"{url}?{urlencode(params)}"
    req = Request(full_url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    with urlopen(req, timeout=25) as r:
        data = json.loads(r.read().decode("utf-8"))
        remaining = r.headers.get("x-requests-remaining", "?")
        print(f"HTTP {r.status} | Créditos restantes: {remaining} | Eventos recibidos: {len(data)}")
        return data


def append_rows(rows):
    file_exists = CSV_PATH.exists() and CSV_PATH.stat().st_size > 0
    with CSV_PATH.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerows(rows)


def main():
    now = utcnow()
    events = fetch_odds()
    rows = []

    for ev in events:
        ko = parse_dt(ev.get("commence_time"))
        if not ko:
            continue
        mins_to_ko = (ko - now).total_seconds() / 60.0
        # Solo pre-partido dentro de las próximas 48 horas
        if mins_to_ko < 0 or mins_to_ko > 2880:
            continue

        books = {b.get("key"): b for b in ev.get("bookmakers", [])}
        pin_m = {m.get("key"): m for m in books.get("pinnacle", {}).get("markets", [])}
        bf_m = {m.get("key"): m for m in books.get("betfair_ex_eu", {}).get("markets", [])}

        pin_odds = {
            norm_name(o.get("name")): float(o["price"])
            for o in pin_m.get("h2h", {}).get("outcomes", [])
            if o.get("price")
        }
        inv_sum = sum(1.0 / x for x in pin_odds.values())
        pin_fair = {k: v * inv_sum for k, v in pin_odds.items()} if inv_sum > 0 else {}

        bf_back = {
            norm_name(o.get("name")): float(o["price"])
            for o in bf_m.get("h2h", {}).get("outcomes", [])
            if o.get("price")
        }
        bf_lay = {
            norm_name(o.get("name")): float(o["price"])
            for o in bf_m.get("h2h_lay", {}).get("outcomes", [])
            if o.get("price")
        }

        event_name = f"{ev.get('home_team', '')} v {ev.get('away_team', '')}"
        for team in (ev.get("home_team"), ev.get("away_team")):
            t_norm = norm_name(team)
            if t_norm in {"draw", "empate", "tie"}:
                continue
            b_price = bf_back.get(t_norm)
            if b_price is None or b_price > MAX_FAV:
                continue

            rows.append({
                "ts_utc": iso(now),
                "mins_to_ko": round(mins_to_ko, 2),
                "market_id": ev.get("id"),
                "event_name": event_name,
                "kickoff_utc": iso(ko),
                "runner_name": team,
                "back_1_p": b_price,
                "lay_1_p": bf_lay.get(t_norm),
                "pin_odds": pin_odds.get(t_norm),
                "pin_fair_odds": round(pin_fair[t_norm], 6) if t_norm in pin_fair else None,
            })

    if rows:
        append_rows(rows)
        print(f"Guardadas {len(rows)} filas nuevas en {CSV_PATH}.")
    else:
        print("Ningún favorito <= 2.15 dentro de las próximas 48 horas.")


if __name__ == "__main__":
    main()
