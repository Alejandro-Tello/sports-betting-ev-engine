"""
MeewMa 4.0 - Paso 3b: resultados finales de los partidos.

Para cada partido capturado en data/meewma.db que ya termino, baja el marcador
final de nba_api (stats.nba.com, gratis, sin creditos de The Odds API) y guarda
el total real de puntos en la tabla `results`.

Conceptos:
- Total real: puntos del local + puntos del visitante, INCLUYENDO tiempos extra
  (asi liquidan las casas los totales). Ej.: 118 + 109 = 227.
- Unir dos fuentes ("matching"): The Odds API y nba_api usan ids distintos para
  el mismo partido (ej. 'e3f1...' vs '0022600412'). Se emparejan por
  liga + fecha + equipo local + equipo visitante.
- Fuzzy matching: comparar textos "parecidos" con un puntaje de 0 a 100
  (libreria thefuzz). Ej.: 'LA Clippers' vs 'Los Angeles Clippers' -> 86.
  Solo se usa si el nombre no coincide exacto.
- Fecha: nba_api da la fecha del partido en hora del Este de EE.UU. (UTC-5 en
  invierno, UTC-4 en verano). Se acepta +-1 dia de diferencia: un mismo par de
  equipos no juega dos dias seguidos en la misma cancha.

Donde se guarda: en data/bitacora.db (tu archivo), no en meewma.db. Este
script corre en tu PC y meewma.db la escribe el robot de GitHub Actions;
si los dos la modificaran, `git pull` chocaria (mismo motivo que la bitacora).

Uso:
    python src/results/final_scores.py              # NBA, partidos pendientes
    python src/results/final_scores.py --league wnba
    python src/results/final_scores.py --prueba     # comprobaciones sin internet
"""

import argparse
import sqlite3
import sys
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.storage.db import DB_PATH  # noqa: E402

BITACORA_PATH = DB_PATH.parent / "bitacora.db"
NBA_LEAGUE_ID = {"nba": "00", "wnba": "10"}
HORAS_PARA_TERMINAR = 4      # un partido se busca 4 h despues de su inicio
ESTE_EEUU = timedelta(hours=-5)  # hora del Este en invierno (verano -4, lo cubre la tolerancia)
TOLERANCIA_DIAS = 1
PUNTAJE_FUZZY = 80           # 0-100; por debajo no se acepta el nombre parecido

RESULTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    league      TEXT NOT NULL CHECK (league IN ('nba', 'wnba')),
    game_id     TEXT NOT NULL,              -- id de The Odds API (une con snapshots y bets)
    nba_game_id TEXT NOT NULL,              -- GAME_ID de nba_api, ej. '0022600412'
    game_date   TEXT NOT NULL,              -- fecha del partido segun nba_api (hora del Este)
    home        TEXT NOT NULL,
    away        TEXT NOT NULL,
    home_pts    INTEGER NOT NULL,
    away_pts    INTEGER NOT NULL,
    total_real  INTEGER NOT NULL,           -- home_pts + away_pts, con tiempos extra
    fetched_at  TEXT NOT NULL,              -- UTC, cuando se bajo
    PRIMARY KEY (league, game_id)
);
"""


def ensure_results_table(conn: sqlite3.Connection) -> None:
    """Crea la tabla results si no existe (en bitacora.db)."""
    conn.executescript(RESULTS_SCHEMA)


def _parse_utc(texto: str) -> datetime:
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


def _utc_text(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normaliza(texto: str) -> str:
    """Minusculas, sin acentos ni puntos: 'L.A. Clíppers' -> 'la clippers'."""
    sin_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_acentos.lower().replace(".", "").split())


def eastern_date(commence_time: str) -> date:
    """
    Fecha del partido en hora del Este (como la reporta nba_api).

    Ejemplo: '2026-12-13T01:10:00Z' (7:10 pm CDMX del 12) -> 2026-12-12.
    """
    return (_parse_utc(commence_time) + ESTE_EEUU).date()


# ----------------------------- partidos pendientes ---------------------------
def pending_games(snap_conn: sqlite3.Connection, res_conn: sqlite3.Connection, league: str,
                  ahora: datetime | None = None) -> list[dict]:
    """
    Partidos de snapshots que ya debieron terminar y aun no tienen resultado.

    Ejemplo: partido a las 01:10 UTC; a las 06:00 UTC ya pasaron 4 h -> pendiente.
    """
    ahora = ahora or datetime.now(timezone.utc)
    limite = _utc_text(ahora - timedelta(hours=HORAS_PARA_TERMINAR))
    juegos = snap_conn.execute(
        """
        SELECT game_id, MAX(commence_time) AS commence_time, home, away
        FROM snapshots
        WHERE league = ?
        GROUP BY game_id
        HAVING MAX(commence_time) <= ?
        ORDER BY commence_time, game_id
        """,
        (league, limite),
    ).fetchall()
    ya = {r[0] for r in res_conn.execute("SELECT game_id FROM results WHERE league = ?", (league,))}
    return [{"game_id": g[0], "commence_time": g[1], "home": g[2], "away": g[3]}
            for g in juegos if g[0] not in ya]


# --------------------------------- nba_api -----------------------------------
def fetch_nba_games(league: str, desde: date, hasta: date) -> pd.DataFrame:
    """
    Partidos TERMINADOS entre dos fechas, una fila por partido (1 llamada a nba_api).

    nba_api trae una fila por equipo: 'MEM vs. MIL' (local) y 'MIL @ MEM' (visitante).
    Aqui se juntan en una fila: nba_game_id, game_date, home, away, home_pts, away_pts.
    Ejemplo: Grizzlies 118 - Bucks 109 -> home 'Memphis Grizzlies', home_pts 118, away_pts 109.
    """
    from nba_api.stats.endpoints import leaguegamefinder  # solo se importa si se usa internet

    crudo = leaguegamefinder.LeagueGameFinder(
        player_or_team_abbreviation="T",
        league_id_nullable=NBA_LEAGUE_ID[league],
        date_from_nullable=desde.strftime("%m/%d/%Y"),
        date_to_nullable=hasta.strftime("%m/%d/%Y"),
        timeout=60,
    ).get_data_frames()[0]
    return team_rows_to_games(crudo)


def team_rows_to_games(crudo: pd.DataFrame) -> pd.DataFrame:
    """Junta las dos filas (local y visitante) de cada GAME_ID; ignora partidos sin terminar."""
    columnas = ["nba_game_id", "game_date", "home", "away", "home_pts", "away_pts"]
    if crudo.empty:
        return pd.DataFrame(columns=columnas)
    crudo = crudo[crudo["WL"].notna() & crudo["PTS"].notna()]
    local = crudo[crudo["MATCHUP"].str.contains(" vs. ", regex=False)]
    visita = crudo[crudo["MATCHUP"].str.contains(" @ ", regex=False)]
    juegos = local.merge(visita, on="GAME_ID", suffixes=("_h", "_a"))
    return pd.DataFrame({
        "nba_game_id": juegos["GAME_ID"],
        "game_date": pd.to_datetime(juegos["GAME_DATE_h"]).dt.date,
        "home": juegos["TEAM_NAME_h"],
        "away": juegos["TEAM_NAME_a"],
        "home_pts": juegos["PTS_h"].astype(int),
        "away_pts": juegos["PTS_a"].astype(int),
    })[columnas].reset_index(drop=True)


# --------------------------------- matching ----------------------------------
def match_team(nombre: str, oficiales: list[str]) -> str | None:
    """
    Nombre oficial de nba_api que corresponde a `nombre` de The Odds API.

    Primero exacto (sin mayusculas ni acentos); si no, fuzzy con puntaje >= 80.
    Ejemplo: 'LA Clippers' contra ['Los Angeles Clippers', 'Los Angeles Lakers']
             -> 'Los Angeles Clippers'.
    """
    exactos = {_normaliza(o): o for o in oficiales}
    if _normaliza(nombre) in exactos:
        return exactos[_normaliza(nombre)]
    from thefuzz import fuzz, process

    mejor = process.extractOne(_normaliza(nombre), list(exactos), scorer=fuzz.WRatio)
    if mejor and mejor[1] >= PUNTAJE_FUZZY:
        return exactos[mejor[0]]
    return None


def match_games(pendientes: list[dict], nba: pd.DataFrame) -> tuple[list[dict], list[dict]]:
    """
    Empareja cada partido de The Odds API con uno de nba_api (mismo local, visitante y fecha +-1).

    Regresa (emparejados, sin_pareja). Si hay dos candidatos, toma el de fecha mas cercana.
    """
    oficiales = sorted(set(nba["home"]) | set(nba["away"]))
    emparejados, sin_pareja = [], []
    for p in pendientes:
        home, away = match_team(p["home"], oficiales), match_team(p["away"], oficiales)
        fecha = eastern_date(p["commence_time"])
        cand = nba[(nba["home"] == home) & (nba["away"] == away)]
        dias = cand["game_date"].map(lambda d: abs((d - fecha).days))
        cand = cand[dias <= TOLERANCIA_DIAS]
        if home is None or away is None or cand.empty:
            sin_pareja.append(p)
            continue
        fila = cand.loc[dias[cand.index].idxmin()]
        emparejados.append({
            "game_id": p["game_id"], "nba_game_id": fila["nba_game_id"],
            "game_date": fila["game_date"].isoformat(), "home": p["home"], "away": p["away"],
            "home_pts": int(fila["home_pts"]), "away_pts": int(fila["away_pts"]),
            "total_real": int(fila["home_pts"] + fila["away_pts"]),
        })
    return emparejados, sin_pareja


# --------------------------------- guardar -----------------------------------
def save_results(res_conn: sqlite3.Connection, league: str, filas: list[dict],
                 ahora: datetime | None = None) -> int:
    """
    Agrega resultados; si el partido ya tenia resultado, no lo toca. Regresa cuantos agrego.
    """
    momento = _utc_text(ahora or datetime.now(timezone.utc))
    columnas = ("league", "game_id", "nba_game_id", "game_date", "home", "away",
                "home_pts", "away_pts", "total_real", "fetched_at")
    sql = (f"INSERT OR IGNORE INTO results ({', '.join(columnas)}) "
           f"VALUES ({', '.join('?' for _ in columnas)})")
    antes = res_conn.total_changes
    with res_conn:
        res_conn.executemany(sql, [(league, f["game_id"], f["nba_game_id"], f["game_date"], f["home"],
                                    f["away"], f["home_pts"], f["away_pts"], f["total_real"], momento)
                                   for f in filas])
    return res_conn.total_changes - antes


def update_results(snap_conn: sqlite3.Connection, res_conn: sqlite3.Connection, league: str,
                   fetcher: Callable[[str, date, date], pd.DataFrame] = fetch_nba_games,
                   ahora: datetime | None = None) -> tuple[int, list[dict]]:
    """
    Todo el paso: pendientes -> nba_api (una sola llamada para todo el rango) -> emparejar -> guardar.

    Regresa (cuantos guardo, partidos sin pareja). `fetcher` se puede cambiar en pruebas.
    """
    ensure_results_table(res_conn)
    pendientes = pending_games(snap_conn, res_conn, league, ahora)
    if not pendientes:
        return 0, []
    fechas = [eastern_date(p["commence_time"]) for p in pendientes]
    nba = fetcher(league, min(fechas) - timedelta(days=1), max(fechas) + timedelta(days=1))
    emparejados, sin_pareja = match_games(pendientes, nba)
    return save_results(res_conn, league, emparejados, ahora), sin_pareja


# ------------------------------ comprobaciones -------------------------------
def _comprobaciones() -> None:
    import tempfile

    from src.storage.db import connect, insert_snapshots

    def snap(game_id, home, away, commence):
        return {"captured_at": "2026-12-12T15:07:00Z", "league": "nba", "game_id": game_id,
                "commence_time": commence, "home": home, "away": away, "bookmaker": "pinnacle",
                "line": 224.5, "over_odds": 1.91, "under_odds": 1.91, "snapshot_type": "apertura"}

    filas = [
        snap("g1", "Memphis Grizzlies", "Milwaukee Bucks", "2026-12-13T01:10:00Z"),
        snap("g2", "LA Clippers", "Denver Nuggets", "2026-12-13T03:30:00Z"),     # nombre distinto
        snap("g3", "Utah Jazz", "Phoenix Suns", "2026-12-13T02:00:00Z"),         # nba_api no lo tiene
        snap("g4", "Boston Celtics", "Miami Heat", "2026-12-14T00:30:00Z"),      # aun no termina
    ]
    # Asi llegan de nba_api: una fila por equipo (WL vacio = partido sin terminar)
    crudo = pd.DataFrame([
        {"GAME_ID": "0022600001", "GAME_DATE": "2026-12-12", "TEAM_NAME": "Memphis Grizzlies",
         "MATCHUP": "MEM vs. MIL", "WL": "W", "PTS": 118},
        {"GAME_ID": "0022600001", "GAME_DATE": "2026-12-12", "TEAM_NAME": "Milwaukee Bucks",
         "MATCHUP": "MIL @ MEM", "WL": "L", "PTS": 109},
        {"GAME_ID": "0022600002", "GAME_DATE": "2026-12-12", "TEAM_NAME": "Los Angeles Clippers",
         "MATCHUP": "LAC vs. DEN", "WL": "L", "PTS": 112},
        {"GAME_ID": "0022600002", "GAME_DATE": "2026-12-12", "TEAM_NAME": "Denver Nuggets",
         "MATCHUP": "DEN @ LAC", "WL": "W", "PTS": 121},   # 233 con tiempo extra
        {"GAME_ID": "0022600003", "GAME_DATE": "2026-12-12", "TEAM_NAME": "Los Angeles Lakers",
         "MATCHUP": "LAL vs. SAC", "WL": None, "PTS": 60},  # en juego: se ignora
        {"GAME_ID": "0022600003", "GAME_DATE": "2026-12-12", "TEAM_NAME": "Sacramento Kings",
         "MATCHUP": "SAC @ LAL", "WL": None, "PTS": 58},
    ])
    llamadas = []

    def fetcher_falso(league, desde, hasta):
        llamadas.append((league, desde, hasta))
        return team_rows_to_games(crudo)

    # 1) Fecha del Este y armado de partidos
    assert eastern_date("2026-12-13T01:10:00Z") == date(2026, 12, 12)
    juegos = team_rows_to_games(crudo)
    assert len(juegos) == 2 and juegos.loc[0, "home_pts"] == 118

    # 2) Nombres: exacto, fuzzy y sin pareja
    oficiales = ["Los Angeles Clippers", "Los Angeles Lakers", "Memphis Grizzlies"]
    assert match_team("memphis grizzlies", oficiales) == "Memphis Grizzlies"
    assert match_team("LA Clippers", oficiales) == "Los Angeles Clippers"
    assert match_team("Utah Jazz", oficiales) is None

    ahora = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory() as tmp:  # nunca toca las bases reales
        s = connect(Path(tmp) / "meewma.db")
        insert_snapshots(s, filas)
        r = sqlite3.connect(Path(tmp) / "bitacora.db")

        # 3) Flujo completo: g1 y g2 se guardan, g3 queda sin pareja, g4 aun no se busca
        guardados, sin_pareja = update_results(s, r, "nba", fetcher_falso, ahora)
        assert guardados == 2 and [p["game_id"] for p in sin_pareja] == ["g3"]
        assert len(llamadas) == 1  # una sola llamada para todos los partidos
        totales = dict(r.execute("SELECT game_id, total_real FROM results"))
        assert totales == {"g1": 227, "g2": 233}

        # 4) Segunda corrida: solo reintenta g3; no duplica ni sobrescribe
        guardados, sin_pareja = update_results(s, r, "nba", fetcher_falso, ahora)
        assert guardados == 0 and len(sin_pareja) == 1
        assert r.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 2
        s.close()
        r.close()
    print("Ejemplo: Bucks 109 @ Grizzlies 118 -> total_real 227; 'LA Clippers' se empareja con "
          "'Los Angeles Clippers'.")
    print("Todas las comprobaciones pasaron.")


# ------------------------------ linea de comandos ----------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Resultados finales desde nba_api (MeewMa 4.0).")
    parser.add_argument("--league", choices=["nba", "wnba"], default="nba")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="base de lineas (meewma.db)")
    parser.add_argument("--bitacora", type=Path, default=BITACORA_PATH, help="donde se guardan")
    parser.add_argument("--prueba", action="store_true", help="corre las comprobaciones y sale")
    args = parser.parse_args()
    if args.prueba:
        _comprobaciones()
        return
    if not args.db.exists():
        sys.exit(f"No existe {args.db}. Haz 'git pull' para traer la base mas reciente.")

    snap = sqlite3.connect(args.db)
    res = sqlite3.connect(args.bitacora)
    try:
        guardados, sin_pareja = update_results(snap, res, args.league)
    except Exception as e:  # red caida, stats.nba.com lento, etc.
        sys.exit(f"No se pudieron bajar resultados de nba_api: {e}")
    print(f"{guardados} resultado(s) nuevo(s) guardado(s) en {args.bitacora.name}.")
    for p in sin_pareja:
        print(f"  Sin resultado todavia: {p['away']} @ {p['home']} ({p['commence_time']} UTC)")


if __name__ == "__main__":
    main()
