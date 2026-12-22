"""
MeewMa 4.0 - Piezas compartidas por todas las paginas de la app Streamlit.

Aqui solo se abren las bases y se leen datos de estado; los calculos viven en
src/ (pricing, bets, results). La app los llama, nunca los duplica.

Conceptos:
- Conexion de solo lectura: meewma.db la escribe el robot de GitHub Actions.
  La app la abre en modo "ro" (read only) para no tocarla jamas; asi `git pull`
  nunca choca. Ej.: un INSERT por error daria "attempt to write a readonly database".
- bitacora.db si se escribe desde la app (registrar apuestas), porque es tuya.
"""

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from src.bets.journal import BITACORA_PATH, connect_journal  # noqa: E402
from src.pricing.daily_table import CDMX, parse_utc  # noqa: E402
from src.storage.db import DB_PATH  # noqa: E402

HORAS_CAPTURA_VIEJA = 12  # avisar si la ultima captura tiene mas de 12 h


def connect_snapshots(path: Path = DB_PATH) -> sqlite3.Connection:
    """
    Abre data/meewma.db en modo solo lectura.

    Ejemplo: conn = connect_snapshots(); conn.execute("SELECT COUNT(*) FROM snapshots")
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"No existe {path}. Primero guarda una captura: python src/capture/capture_odds.py --league nba --type pre_apuesta")
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def connect_bets(path: Path = BITACORA_PATH) -> sqlite3.Connection:
    """Abre (o crea) data/bitacora.db; es la misma funcion que usa journal.py."""
    return connect_journal(path)


def last_capture(conn: sqlite3.Connection) -> dict | None:
    """
    Ultima captura guardada y cuantas horas han pasado.

    Ejemplo: {'captured_at': datetime(2026-12-19 04:10 UTC), 'snapshot_type': 'cierre',
              'league': 'nba', 'horas': 2.5}   (None si la tabla esta vacia)
    """
    fila = conn.execute(
        "SELECT captured_at, snapshot_type, league FROM snapshots "
        "ORDER BY captured_at DESC LIMIT 1"
    ).fetchone()
    if fila is None:
        return None
    momento = parse_utc(fila["captured_at"])
    horas = (datetime.now(timezone.utc) - momento).total_seconds() / 3600
    return {"captured_at": momento, "snapshot_type": fila["snapshot_type"],
            "league": fila["league"], "horas": horas}


def describe_capture(info: dict | None) -> tuple[str, bool]:
    """
    Texto para mostrar y si la captura es vieja (mas de HORAS_CAPTURA_VIEJA).

    Ejemplo: ('Ultima captura: NBA cierre, 18-dic 10:10 pm CDMX (hace 2.5 h)', False)
    """
    if info is None:
        return "No hay capturas en data/meewma.db.", True
    local = info["captured_at"].astimezone(CDMX)
    hora = local.strftime("%I:%M %p").lstrip("0").lower()
    texto = (f"Ultima captura: {info['league'].upper()} {info['snapshot_type']}, "
             f"{local:%d-%m} {hora} CDMX (hace {info['horas']:.1f} h)")
    return texto, info["horas"] > HORAS_CAPTURA_VIEJA
