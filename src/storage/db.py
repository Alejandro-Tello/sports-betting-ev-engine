"""
MeewMa 4.0 - Almacenamiento historico en SQLite.

SQLite es una base de datos que vive en un solo archivo (data/meewma.db),
sin servidor. Aqui se guardan las capturas de lineas, los resultados reales
y la bitacora de apuestas. Regla de oro: solo se AGREGAN filas, nunca se
borran ni se sobrescriben, para no perder historia.

Tablas:
- snapshots: una fila por linea de una casa en una captura.
- results:   una fila por partido terminado (total real de puntos).
- bets:      una fila por apuesta en Draftea, real o en papel (is_paper).
"""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "meewma.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    captured_at   TEXT NOT NULL,             -- UTC, ISO 8601
    league        TEXT NOT NULL CHECK (league IN ('nba', 'wnba')),
    game_id       TEXT NOT NULL,             -- id de The Odds API
    commence_time TEXT NOT NULL,             -- UTC, ISO 8601
    home          TEXT NOT NULL,
    away          TEXT NOT NULL,
    bookmaker     TEXT NOT NULL,             -- clave: pinnacle, lowvig, betonlineag
    line          REAL NOT NULL,             -- ej. 224.5
    over_odds     REAL NOT NULL,             -- cuota decimal
    under_odds    REAL NOT NULL,
    snapshot_type TEXT NOT NULL CHECK (snapshot_type IN ('apertura', 'pre_apuesta', 'cierre'))
);
CREATE INDEX IF NOT EXISTS idx_snapshots_game ON snapshots (league, game_id, captured_at);

CREATE TABLE IF NOT EXISTS results (
    league     TEXT NOT NULL CHECK (league IN ('nba', 'wnba')),
    game_id    TEXT NOT NULL,
    total_real INTEGER NOT NULL,
    PRIMARY KEY (league, game_id)
);

CREATE TABLE IF NOT EXISTS bets (
    bet_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    league    TEXT NOT NULL CHECK (league IN ('nba', 'wnba')),
    game_id   TEXT NOT NULL,
    line      REAL NOT NULL,
    side      TEXT NOT NULL CHECK (side IN ('over', 'under')),
    odds      REAL NOT NULL,
    stake     REAL NOT NULL,
    placed_at TEXT NOT NULL,                 -- UTC, ISO 8601
    is_paper  INTEGER NOT NULL CHECK (is_paper IN (0, 1))  -- 1 = en papel, 0 = dinero real
);
"""

SNAPSHOT_COLUMNS = (
    "captured_at", "league", "game_id", "commence_time", "home", "away",
    "bookmaker", "line", "over_odds", "under_odds", "snapshot_type",
)


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """
    Abre la base (la crea si no existe) y se asegura de que las tablas existan.

    Ejemplo: conn = connect()  ->  data/meewma.db con snapshots, results y bets.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    return conn


def insert_snapshots(conn: sqlite3.Connection, rows: list[dict]) -> int:
    """
    Agrega filas a snapshots (nunca sobrescribe). Regresa cuantas agrego.

    Ejemplo: 10 partidos x 3 casas = 30 filas por captura.
    """
    if not rows:
        return 0
    placeholders = ", ".join("?" for _ in SNAPSHOT_COLUMNS)
    sql = f"INSERT INTO snapshots ({', '.join(SNAPSHOT_COLUMNS)}) VALUES ({placeholders})"
    with conn:  # transaccion: o se guardan todas las filas, o ninguna
        conn.executemany(sql, [tuple(r[c] for c in SNAPSHOT_COLUMNS) for r in rows])
    return len(rows)


# --------------------------- comprobaciones locales ---------------------------
if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:  # nunca toca la base real
        conn = connect(Path(tmp) / "prueba.db")
        fila = {
            "captured_at": "2026-12-11T15:00:00Z", "league": "nba", "game_id": "abc123",
            "commence_time": "2026-12-12T00:00:00Z", "home": "Boston Celtics",
            "away": "Miami Heat", "bookmaker": "pinnacle", "line": 224.5,
            "over_odds": 1.95, "under_odds": 1.89, "snapshot_type": "apertura",
        }
        assert insert_snapshots(conn, [fila, fila]) == 2
        assert conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2

        # Una liga invalida debe rechazarse y no dejar filas a medias
        try:
            insert_snapshots(conn, [fila, {**fila, "league": "nfl"}])
            raise AssertionError("deberia rechazar league='nfl'")
        except sqlite3.IntegrityError:
            pass
        assert conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2

        tablas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"snapshots", "results", "bets"} <= tablas
        conn.close()
    print("OK: db.py crea las 3 tablas, agrega filas y rechaza datos invalidos sin dejar filas a medias.")
