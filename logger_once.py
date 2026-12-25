#!/usr/bin/env python3
"""LaLiga pre-match odds logger with daily favorite filter (schedule.json)."""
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
SCHEDULE_PATH = Path("schedule.json")
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()
MAX_FAV = 2.15
FILTER_MARGIN = 2.25  # Margen diario por si un equipo baja a <= 2.15 antes del KO
SCAN_INTERVAL_HOURS = 24
WINDOW_MINS = 120  # Solo capturar en las 2 horas previas al saque inicial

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


def load_schedule():
    if not SCHEDULE_PATH.exists():
        return {"last_scan_utc": None, "events": []}
    try:
        return json.loads(SCHEDULE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"last_scan_utc": None, "events": []}


def save_schedule(now, events):
    filtered = []
    for ev in events:
        ko = parse_dt(ev.get("commence_time"))
        if not ko or ko < now:
            continue
        books = {b.get("key"): b for b in ev.get("bookmakers", [])}
        bf_m = {m.get("key"): m for m in books.get("betfair_ex_eu", {}).get("markets", [])}
        bf_back = {
            norm_name(o.get("name")): float(o["price"])
            for o in bf_m.get("h2h", {}).get("outcomes", [])
            if o.get("price")
        }
        has_fav = any(
            price <= FILTER_MARGIN
            for name, price in bf_back.items()
            if name not in {"draw", "empate", "tie"}
        )
        if has_fav:
            filtered.append({
                "id": ev.get("id"),
                "event_name": f"{ev.get('home_team', '')} v {ev.get('away_team', '')}",
                "kickoff_utc": iso(ko),
            })
    data = {"last_scan_utc": iso(now), "events": filtered}
    SCHEDULE_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"schedule.json actualizado: {len(filtered)} partidos con favorito <= {FILTER_MARGIN}.")
    return data


def fetch_odds():
    if not ODDS_API_KEY:
        raise RuntimeError("Falta ODDS_API_KEY en GitHub Secrets.")
    url = "https://api.the-odds-api.com/v4/sports/soccer_spain_la_liga/odds"
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": "eu,uk",
        "markets": "h2h,h2h_lay",
        "bookmakers": "pinnacle,betfair_ex_eu"
    }
    req = Request(f"{url}?{urlencode(params)}", headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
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
    sched = load_schedule()
    last_scan = parse_dt(sched.get("last_scan_utc"))
    need_daily_scan = (last_scan is None) or ((now - last_scan).total_seconds() >= SCAN_INTERVAL_HOURS * 3600)

    # Comprobar localmente si algún partido filtrado está en la ventana de 2 horas
    in_window = False
    for ev in sched.get("events", []):
        ko = parse_dt(ev.get("kickoff_utc"))
        if ko:
            mins = (ko - now).total_seconds() / 60.0
            if 0 <= mins <= WINDOW_MINS:
                in_window = True
                break

    if not need_daily_scan and not in_window:
        print("0 créditos gastados: ni toca escaneo diario ni hay favoritos en ventana de 2 horas.")
        return

    events = fetch_odds()
    if need_daily_scan:
        save_schedule(now, events)

    rows = []
    for ev in events:
        ko = parse_dt(ev.get("commence_time"))
        if not ko:
            continue
        mins_to_ko = (ko - now).total_seconds() / 60.0
        if mins_to_ko < 0 or mins_to_ko > WINDOW_MINS:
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
        print("Escaneo completado: ningún favorito <= 2.15 dentro de las próximas 2 horas.")


if __name__ == "__main__":
    main()
