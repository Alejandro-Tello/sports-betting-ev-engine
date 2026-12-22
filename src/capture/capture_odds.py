"""
MeewMa 4.0 - Captura de lineas de totales (over/under) desde The Odds API.

Pide solo el mercado `totals` de Pinnacle, LowVig y BetOnline. Con
`bookmakers=` (hasta 10 casas) y un solo mercado, cada consulta cuesta 1 credito.
Cada captura se AGREGA a data/meewma.db (tabla snapshots) con su fecha y hora UTC.

Uso:
    python src/capture/capture_odds.py --league nba --type apertura
    python src/capture/capture_odds.py --league nba --type pre_apuesta
    python src/capture/capture_odds.py --league nba --type cierre

Necesita la variable de entorno ODDS_API_KEY (en local viene del .env;
en GitHub Actions, de un secreto del repositorio).
"""

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # permite correrlo como script desde cualquier carpeta

from src.storage.db import connect, insert_snapshots  # noqa: E402

SPORT_KEYS = {"nba": "basketball_nba", "wnba": "basketball_wnba"}
BOOKMAKERS = "pinnacle,lowvig,betonlineag"
API_URL = "https://api.the-odds-api.com/v4/sports/{sport_key}/odds"


def fetch_totals(league: str, api_key: str) -> list[dict]:
    """
    Descarga los totales de una liga. Cuesta 1 credito por llamada.

    Ejemplo: fetch_totals("nba", key) -> lista de ~10 partidos, cada uno con sus casas.
    """
    params = {
        "apiKey": api_key,
        "bookmakers": BOOKMAKERS,
        "markets": "totals",
        "oddsFormat": "decimal",
        "dateFormat": "iso",
    }
    resp = requests.get(API_URL.format(sport_key=SPORT_KEYS[league]), params=params, timeout=30)
    if resp.status_code != 200:
        # No se imprime la URL completa porque lleva la API key
        raise RuntimeError(f"The Odds API respondio {resp.status_code}: {resp.text[:200]}")
    print(f"Creditos usados: {resp.headers.get('x-requests-used')}, "
          f"restantes: {resp.headers.get('x-requests-remaining')}")
    return resp.json()


def flatten_totals(events: list[dict], league: str, snapshot_type: str, captured_at: str) -> list[dict]:
    """
    Convierte la respuesta anidada de la API en filas para la tabla snapshots.
    Una fila por (partido, casa, linea), con la cuota del over y la del under juntas.

    Solo guarda partidos que aun no empiezan (commence_time posterior a captured_at);
    ambas fechas van en formato ISO UTC ("2026-12-11T15:00:00Z"), asi que se comparan como texto.

    Ejemplo: partido con Pinnacle 224.5 (over 1.95 / under 1.89) -> 1 fila con
    line=224.5, over_odds=1.95, under_odds=1.89.
    """
    rows = []
    for ev in events:
        if ev["commence_time"] <= captured_at:
            continue  # ya empezo: sus lineas son en vivo y no sirven como apertura ni cierre
        for book in ev.get("bookmakers", []):
            for market in book.get("markets", []):
                if market.get("key") != "totals":
                    continue
                # Agrupa por linea: normalmente hay una, pero puede haber varias
                por_linea: dict[float, dict] = {}
                for out in market.get("outcomes", []):
                    lado = out.get("name", "").lower()
                    if lado in ("over", "under") and out.get("point") is not None:
                        por_linea.setdefault(float(out["point"]), {})[lado] = float(out["price"])
                for line, precios in por_linea.items():
                    if "over" not in precios or "under" not in precios:
                        continue  # linea incompleta: no sirve para quitar la comision
                    rows.append({
                        "captured_at": captured_at,
                        "league": league,
                        "game_id": ev["id"],
                        "commence_time": ev["commence_time"],
                        "home": ev["home_team"],
                        "away": ev["away_team"],
                        "bookmaker": book["key"],
                        "line": line,
                        "over_odds": precios["over"],
                        "under_odds": precios["under"],
                        "snapshot_type": snapshot_type,
                    })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Captura de totales para MeewMa")
    parser.add_argument("--league", choices=sorted(SPORT_KEYS), required=True)
    parser.add_argument("--type", dest="snapshot_type",
                        choices=["apertura", "pre_apuesta", "cierre"], required=True)
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    api_key = os.getenv("ODDS_API_KEY")
    if not api_key:
        sys.exit("Falta ODDS_API_KEY (en .env o como secreto de GitHub).")

    captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    events = fetch_totals(args.league, api_key)
    rows = flatten_totals(events, args.league, args.snapshot_type, captured_at)
    conn = connect()
    n = insert_snapshots(conn, rows)
    conn.close()
    print(f"{captured_at} | {args.league} | {args.snapshot_type}: "
          f"{len(events)} partidos, {n} filas guardadas.")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        main()
    else:
        # Comprobaciones sin gastar creditos: respuesta de ejemplo con la forma real de la API
        ejemplo = [{
            "id": "abc123", "sport_key": "basketball_nba",
            "commence_time": "2026-12-12T00:00:00Z",
            "home_team": "Boston Celtics", "away_team": "Miami Heat",
            "bookmakers": [
                {"key": "pinnacle", "markets": [{"key": "totals", "outcomes": [
                    {"name": "Over", "price": 1.95, "point": 224.5},
                    {"name": "Under", "price": 1.89, "point": 224.5}]}]},
                {"key": "lowvig", "markets": [{"key": "totals", "outcomes": [
                    {"name": "Over", "price": 1.93, "point": 225.0},
                    {"name": "Under", "price": 1.93, "point": 225.0},
                    {"name": "Over", "price": 2.10, "point": 228.5}]}]},  # 228.5 sin under
            ],
        }, {
            "id": "sin_lineas", "sport_key": "basketball_nba",
            "commence_time": "2026-12-12T03:00:00Z",
            "home_team": "LA Lakers", "away_team": "Denver Nuggets", "bookmakers": [],
        }, {
            "id": "en_vivo", "sport_key": "basketball_nba",
            "commence_time": "2026-12-11T14:00:00Z",  # empezo antes de la captura
            "home_team": "Dallas Mavericks", "away_team": "Portland Trail Blazers",
            "bookmakers": [{"key": "pinnacle", "markets": [{"key": "totals", "outcomes": [
                {"name": "Over", "price": 1.90, "point": 246.0},
                {"name": "Under", "price": 1.88, "point": 246.0}]}]}],
        }]
        filas = flatten_totals(ejemplo, "nba", "apertura", "2026-12-11T15:00:00Z")
        assert len(filas) == 2, filas  # pinnacle 224.5 y lowvig 225.0; 228.5 y el partido en vivo se descartan
        p = filas[0]
        assert (p["bookmaker"], p["line"], p["over_odds"], p["under_odds"]) == ("pinnacle", 224.5, 1.95, 1.89)
        assert filas[1]["line"] == 225.0 and filas[1]["bookmaker"] == "lowvig"

        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect(Path(tmp) / "prueba.db")
            assert insert_snapshots(conn, filas) == 2
            conn.close()
        print("OK: capture_odds.py aplana la respuesta, descarta lineas incompletas y partidos en vivo, y guarda en SQLite.")
