"""
MeewMa 4.0 - Paso 3a: bitacora de apuestas.

Cada apuesta hecha en Draftea (real o en papel) se guarda con una "foto" del
precio justo en ese momento: mu, la probabilidad de ganar, la cuota justa y el
EV. Asi despues se puede medir si el sistema funciona sin depender de la memoria.

Conceptos:
- Bitacora: registro de todas las apuestas, nunca se borra ni se edita una fila.
  Si te equivocas, se anota en `notes` (corregir/anular se agregara despues).
- Foto del precio: se usa la ULTIMA linea de Pinnacle capturada antes de apostar
  (y antes del inicio del partido). Ej.: apuestas a las 6:50 pm, la ultima captura
  fue a las 5:27 pm -> se usa esa, nunca una posterior (eso seria hacer trampa
  con informacion del futuro).
- EV al apostar: p_gana * cuota + p_empate - 1. Ej.: p 0.55 a cuota 1.90 -> +4.5%.

Por que un archivo aparte (data/bitacora.db) y no la tabla bets de meewma.db:
meewma.db la modifica el robot de GitHub Actions varias veces al dia. Si tu
tambien la modificas en tu PC, al hacer `git pull` git no puede mezclar los dos
archivos binarios y se atora. Con dos archivos, cada quien escribe el suyo:
el robot meewma.db (lineas) y tu bitacora.db (apuestas).

Las funciones reciben conexiones abiertas para que la futura app de Streamlit
las reutilice tal cual; la linea de comandos es solo una envoltura.

Uso:
    python src/bets/journal.py agregar --equipo grizzlies --lado over --linea 224.5 \\
        --cuota 1.91 --monto 100 --papel
    python src/bets/journal.py listar
    python src/bets/journal.py --prueba        # comprobaciones con bases temporales
"""

import argparse
import sqlite3
import sys
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.pricing.config import get_sigma  # noqa: E402
from src.pricing.daily_table import CDMX, REFERENCIA, games_of_day, parse_utc  # noqa: E402
from src.pricing.fair_total import fair_total_from_odds, outcome_probabilities  # noqa: E402
from src.pricing.min_odds import MARGEN_EV, expected_value, fair_odds  # noqa: E402
from src.storage.db import DB_PATH  # noqa: E402

BITACORA_PATH = DB_PATH.parent / "bitacora.db"
EV_SOSPECHOSO = 0.15  # un EV de +15% o mas casi siempre es error o linea vieja

BITACORA_SCHEMA = """
CREATE TABLE IF NOT EXISTS bets (
    bet_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    league        TEXT NOT NULL CHECK (league IN ('nba', 'wnba')),
    game_id       TEXT NOT NULL,             -- id de The Odds API (une con snapshots)
    commence_time TEXT NOT NULL,             -- UTC; copia para no depender de meewma.db
    home          TEXT NOT NULL,
    away          TEXT NOT NULL,
    line          REAL NOT NULL,             -- linea de Draftea, ej. 224.5
    side          TEXT NOT NULL CHECK (side IN ('over', 'under')),
    odds          REAL NOT NULL CHECK (odds > 1),   -- cuota decimal de Draftea
    stake         REAL NOT NULL CHECK (stake > 0),  -- pesos
    placed_at     TEXT NOT NULL,             -- UTC, ISO 8601
    is_paper      INTEGER NOT NULL CHECK (is_paper IN (0, 1)),  -- 1 = papel, 0 = dinero real
    -- foto del precio justo al apostar (NULL si no habia linea de Pinnacle)
    ref_captured_at TEXT,                    -- captura de Pinnacle usada
    ref_line      REAL,                      -- linea de Pinnacle, ej. 226.0
    ref_over_odds REAL,
    ref_under_odds REAL,
    sigma         REAL,
    mu            REAL,                      -- total justo
    p_win         REAL,                      -- probabilidad de ganar en la linea de Draftea
    p_push        REAL,                      -- probabilidad de empate (solo lineas enteras)
    fair_odds     REAL,                      -- cuota justa
    ev            REAL,                      -- EV al apostar, ej. 0.031 = +3.1%
    notes         TEXT
);
"""


# ------------------------------- conexion ------------------------------------
def connect_journal(path: Path = BITACORA_PATH) -> sqlite3.Connection:
    """
    Abre (o crea) data/bitacora.db con la tabla bets.

    Ejemplo: conn = connect_journal()  ->  archivo nuevo de ~20 KB si no existia.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(BITACORA_SCHEMA)
    return conn


def to_utc_text(momento: datetime) -> str:
    """datetime -> '2026-12-13T00:50:00Z' (el formato de todas las tablas)."""
    return momento.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------ buscar partido -------------------------------
def _normaliza(texto: str) -> str:
    """Minusculas y sin acentos: 'Pelícans' -> 'pelicans'."""
    sin_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sin_acentos.lower().strip()


def find_game(snap_conn: sqlite3.Connection, league: str, equipo: str, dia: date) -> sqlite3.Row:
    """
    Busca el partido del dia (hora CDMX) en el que juega `equipo` (basta un pedazo del nombre).

    Ejemplo: 'grizz' el 12-dic -> Milwaukee Bucks @ Memphis Grizzlies.
    Lanza ValueError si no hay partido o si el texto coincide con mas de uno.
    """
    snap_conn.row_factory = sqlite3.Row
    buscado = _normaliza(equipo)
    juegos = [g for g in games_of_day(snap_conn, league, dia)
              if buscado in _normaliza(g["home"]) or buscado in _normaliza(g["away"])]
    if not juegos:
        raise ValueError(f"No hay partido de '{equipo}' el {dia} en {league.upper()}.")
    if len(juegos) > 1:
        nombres = "; ".join(f"{g['away']} @ {g['home']}" for g in juegos)
        raise ValueError(f"'{equipo}' coincide con varios partidos: {nombres}. Escribe mas del nombre.")
    return juegos[0]


# ---------------------------- foto del precio --------------------------------
def reference_line_at(snap_conn: sqlite3.Connection, league: str, game_id: str,
                      momento: str) -> sqlite3.Row | None:
    """
    Ultima linea principal de Pinnacle capturada en o antes de `momento` (y antes del inicio).

    Ejemplo: capturas a las 15:07 y 23:27 UTC, apuesta a las 20:00 -> usa la de 15:07.
    Si la captura tiene varias lineas, toma la de cuotas mas parejas (la principal).
    """
    snap_conn.row_factory = sqlite3.Row
    filtro = ("league = ? AND game_id = ? AND bookmaker = ? "
              "AND captured_at <= ? AND captured_at < commence_time")
    params = (league, game_id, REFERENCIA, momento)
    return snap_conn.execute(
        f"""
        SELECT captured_at, line, over_odds, under_odds
        FROM snapshots
        WHERE {filtro} AND captured_at = (SELECT MAX(captured_at) FROM snapshots WHERE {filtro})
        ORDER BY ABS(over_odds - under_odds)
        LIMIT 1
        """,
        params + params,
    ).fetchone()


def price_snapshot(ref: sqlite3.Row | None, line: float, side: str, odds: float,
                   sigma: float) -> dict:
    """
    Calcula mu, p_gana, p_empate, cuota justa y EV de una apuesta con la linea de referencia.

    Ejemplo: Pinnacle 226.0 a 1.88/1.98 (mu ~ 226.6), over 222.5 a 1.91, sigma 18
             -> p_win ~ 0.589, fair_odds ~ 1.696, ev ~ +12.6%.
    Sin referencia regresa todo en None (la apuesta se guarda igual, sin foto).
    """
    vacio = dict.fromkeys(["ref_captured_at", "ref_line", "ref_over_odds", "ref_under_odds",
                           "sigma", "mu", "p_win", "p_push", "fair_odds", "ev"])
    if ref is None:
        return vacio
    mu = fair_total_from_odds(ref["line"], ref["over_odds"], ref["under_odds"], sigma)
    p_over, p_under, p_push = outcome_probabilities(line, mu, sigma)
    p_win = p_over if side == "over" else p_under
    return {
        "ref_captured_at": ref["captured_at"], "ref_line": ref["line"],
        "ref_over_odds": ref["over_odds"], "ref_under_odds": ref["under_odds"],
        "sigma": sigma, "mu": mu, "p_win": p_win, "p_push": p_push,
        "fair_odds": fair_odds(p_win, p_push),
        "ev": expected_value(p_win, odds, p_push),
    }


# ------------------------------- registrar -----------------------------------
def record_bet(bets_conn: sqlite3.Connection, snap_conn: sqlite3.Connection, *,
               league: str, game: sqlite3.Row, line: float, side: str, odds: float,
               stake: float, is_paper: bool, placed_at: datetime | None = None,
               notes: str | None = None, permitir_segunda: bool = False) -> tuple[int, dict, list[str]]:
    """
    Guarda una apuesta con la foto del precio. Regresa (bet_id, foto, avisos).

    Reglas:
    - Lado 'over' o 'under', cuota > 1, monto > 0, linea terminada en .0 o .5.
    - No se registra una apuesta despues de que empezo el partido.
    - Una apuesta por partido (las lineas de un mismo partido estan correlacionadas):
      una segunda del mismo tipo (papel/real) se rechaza salvo permitir_segunda=True.
    - Avisa (no bloquea) si el EV es < 1% (MARGEN_EV) o sospechosamente alto (>= 15%), o si no hay foto.

    Ejemplo: over 222.5 a 1.91 por $100 en papel -> (1, {"mu": 226.6, "ev": 0.126, ...}, [])
    """
    side = side.lower()
    if side not in ("over", "under"):
        raise ValueError("lado debe ser 'over' o 'under'")
    if odds <= 1:
        raise ValueError(f"la cuota decimal debe ser mayor que 1; se recibio {odds}")
    if stake <= 0:
        raise ValueError(f"el monto debe ser positivo; se recibio {stake}")
    if (line * 2) != int(line * 2):
        raise ValueError(f"la linea debe terminar en .0 o .5; se recibio {line}")

    momento = to_utc_text(placed_at or datetime.now(timezone.utc))
    if momento >= game["commence_time"]:
        raise ValueError(f"el partido ya empezo ({game['commence_time']} UTC); no se registra.")

    previas = bets_conn.execute(
        "SELECT COUNT(*) FROM bets WHERE league = ? AND game_id = ? AND is_paper = ?",
        (league, game["game_id"], int(is_paper)),
    ).fetchone()[0]
    if previas and not permitir_segunda:
        raise ValueError("ya hay una apuesta de este partido (una por partido). "
                         "Si de verdad quieres otra, permite una segunda apuesta (--segunda en la terminal).")

    foto = price_snapshot(reference_line_at(snap_conn, league, game["game_id"], momento),
                          line, side, odds, get_sigma(league))
    avisos = []
    if foto["ev"] is None:
        avisos.append("Sin linea de Pinnacle antes de apostar: se guarda sin foto del precio.")
    elif foto["ev"] < MARGEN_EV:
        avisos.append(f"EV {foto['ev']:+.1%} es menor que el {MARGEN_EV:.0%} minimo.")
    elif foto["ev"] >= EV_SOSPECHOSO:
        avisos.append(f"EV {foto['ev']:+.1%} es sospechosamente alto: revisa la linea y la captura.")
    if previas:
        avisos.append("Segunda apuesta del mismo partido (riesgo correlacionado).")

    fila = {
        "league": league, "game_id": game["game_id"], "commence_time": game["commence_time"],
        "home": game["home"], "away": game["away"], "line": line, "side": side,
        "odds": odds, "stake": stake, "placed_at": momento, "is_paper": int(is_paper),
        **foto, "notes": notes,
    }
    columnas = ", ".join(fila)
    marcas = ", ".join("?" for _ in fila)
    with bets_conn:  # transaccion: se guarda completa o nada
        cur = bets_conn.execute(f"INSERT INTO bets ({columnas}) VALUES ({marcas})", tuple(fila.values()))
    return cur.lastrowid, foto, avisos


def list_bets(bets_conn: sqlite3.Connection, is_paper: bool | None = None) -> pd.DataFrame:
    """
    Todas las apuestas como tabla (DataFrame), de la mas reciente a la mas vieja.

    is_paper=True solo papel, False solo real, None ambas. Streamlit puede mostrarla directo.
    """
    sql = "SELECT * FROM bets"
    params: tuple = ()
    if is_paper is not None:
        sql += " WHERE is_paper = ?"
        params = (int(is_paper),)
    return pd.read_sql_query(sql + " ORDER BY placed_at DESC, bet_id DESC", bets_conn, params=params)


def format_bets(df: pd.DataFrame) -> str:
    """Tabla corta para la terminal."""
    if df.empty:
        return "La bitacora esta vacia."
    t = pd.DataFrame({
        "id": df["bet_id"],
        "fecha CDMX": df["placed_at"].map(lambda s: parse_utc(s).astimezone(CDMX).strftime("%d-%b %H:%M")),
        "partido": df["away"].str.split().str[-1] + " @ " + df["home"].str.split().str[-1],
        "apuesta": df["side"] + " " + df["line"].map("{:.1f}".format),
        "cuota": df["odds"].map("{:.2f}".format),
        "monto": df["stake"].map("${:,.0f}".format),
        "tipo": df["is_paper"].map({1: "papel", 0: "REAL"}),
        "mu": df["mu"].map(lambda x: "-" if pd.isna(x) else f"{x:.1f}"),
        "justa": df["fair_odds"].map(lambda x: "-" if pd.isna(x) else f"{x:.3f}"),
        "EV": df["ev"].map(lambda x: "-" if pd.isna(x) else f"{x:+.1%}"),
    })
    return t.to_string(index=False)


# ------------------------------ comprobaciones -------------------------------
def _comprobaciones() -> None:
    import tempfile

    from src.storage.db import connect, insert_snapshots

    base = {"league": "nba", "home": "Memphis Grizzlies", "away": "Milwaukee Bucks",
            "game_id": "g1", "commence_time": "2026-12-13T01:10:00Z"}  # 7:10 pm CDMX del 12
    filas = [
        {**base, "captured_at": "2026-12-12T15:07:00Z", "bookmaker": "pinnacle", "line": 224.5,
         "over_odds": 1.95, "under_odds": 1.89, "snapshot_type": "apertura"},
        {**base, "captured_at": "2026-12-12T23:27:00Z", "bookmaker": "pinnacle", "line": 226.0,
         "over_odds": 1.88, "under_odds": 1.98, "snapshot_type": "cierre"},
        {**base, "captured_at": "2026-12-12T23:27:00Z", "bookmaker": "pinnacle", "line": 230.0,
         "over_odds": 2.40, "under_odds": 1.60, "snapshot_type": "cierre"},
        {**base, "game_id": "g2", "home": "Utah Jazz", "away": "Denver Nuggets",
         "commence_time": "2026-12-13T02:40:00Z", "captured_at": "2026-12-12T23:27:00Z",
         "bookmaker": "lowvig", "line": 231.5, "over_odds": 1.91, "under_odds": 1.91,
         "snapshot_type": "cierre"},
    ]
    dia = date(2026, 12, 12)
    with tempfile.TemporaryDirectory() as tmp:  # nunca toca las bases reales
        snap = connect(Path(tmp) / "meewma.db")
        insert_snapshots(snap, filas)
        bets = connect_journal(Path(tmp) / "bitacora.db")

        # 1) Buscar partido por pedazo del nombre, sin importar mayusculas
        g1 = find_game(snap, "nba", "GRIZZ", dia)
        assert g1["game_id"] == "g1"
        for malo in ("lakers",):
            try:
                find_game(snap, "nba", malo, dia)
                raise AssertionError("deberia fallar")
            except ValueError:
                pass

        # 2) La foto usa la ultima captura ANTES de apostar (nada del futuro)
        a_las_8pm = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)
        assert reference_line_at(snap, "nba", "g1", to_utc_text(a_las_8pm))["line"] == 224.5
        assert reference_line_at(snap, "nba", "g1", "2026-12-13T00:30:00Z")["line"] == 226.0

        # 3) Registrar: over 222.5 a 1.91 en papel a las 6:30 pm CDMX
        a_las_0030 = datetime(2026, 12, 13, 0, 30, tzinfo=timezone.utc)
        bet_id, foto, avisos = record_bet(bets, snap, league="nba", game=g1, line=222.5, side="over",
                                          odds=1.91, stake=100, is_paper=True, placed_at=a_las_0030)
        mu = fair_total_from_odds(226.0, 1.88, 1.98, 18.0)
        p_over, _, _ = outcome_probabilities(222.5, mu, 18.0)
        assert bet_id == 1 and abs(foto["mu"] - mu) < 1e-12
        assert abs(foto["ev"] - (p_over * 1.91 - 1)) < 1e-12 and avisos == []
        print(f"Ejemplo: mu {mu:.1f}, p_over(222.5) {p_over:.3f}, "
              f"cuota justa {foto['fair_odds']:.3f}, EV a 1.91 = {foto['ev']:+.1%}")

        # 4) Una por partido: la segunda en papel se rechaza; en real si se permite
        try:
            record_bet(bets, snap, league="nba", game=g1, line=223.5, side="over", odds=1.95,
                       stake=100, is_paper=True, placed_at=a_las_0030)
            raise AssertionError("deberia rechazar la segunda apuesta del partido")
        except ValueError:
            pass
        _, _, avisos = record_bet(bets, snap, league="nba", game=g1, line=226.5, side="over",
                                  odds=1.80, stake=50, is_paper=False, placed_at=a_las_0030)
        assert any("menor que el 1%" in a for a in avisos)

        # 5) Partido ya empezado y datos invalidos se rechazan sin dejar filas
        for kwargs in ({"placed_at": datetime(2026, 12, 13, 2, 0, tzinfo=timezone.utc)},
                       {"odds": 0.9}, {"stake": 0}, {"line": 222.3}, {"side": "empate"}):
            args = dict(league="nba", game=g1, line=222.5, side="under", odds=1.9, stake=100,
                        is_paper=True, placed_at=a_las_0030, permitir_segunda=True) | kwargs
            try:
                record_bet(bets, snap, **args)
                raise AssertionError(f"deberia rechazar {kwargs}")
            except ValueError:
                pass
        assert bets.execute("SELECT COUNT(*) FROM bets").fetchone()[0] == 2

        # 6) Partido sin Pinnacle: se guarda sin foto y avisa
        g2 = find_game(snap, "nba", "jazz", dia)
        _, foto, avisos = record_bet(bets, snap, league="nba", game=g2, line=228.5, side="over",
                                     odds=1.90, stake=100, is_paper=True, placed_at=a_las_0030)
        assert foto["mu"] is None and "Sin linea de Pinnacle" in avisos[0]

        # 7) Listar y filtrar
        assert len(list_bets(bets)) == 3 and len(list_bets(bets, is_paper=False)) == 1
        print(format_bets(list_bets(bets)))
        snap.close()
        bets.close()
    print("\nTodas las comprobaciones pasaron.")


# ------------------------------ linea de comandos ----------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Bitacora de apuestas (MeewMa 4.0).")
    parser.add_argument("--prueba", action="store_true", help="corre las comprobaciones y sale")
    parser.add_argument("--db", type=Path, default=DB_PATH, help="base de lineas (meewma.db)")
    parser.add_argument("--bitacora", type=Path, default=BITACORA_PATH)
    sub = parser.add_subparsers(dest="accion")

    ag = sub.add_parser("agregar", help="registra una apuesta ya hecha en Draftea")
    ag.add_argument("--league", choices=["nba", "wnba"], default="nba")
    ag.add_argument("--equipo", required=True, help="pedazo del nombre de cualquiera de los dos equipos")
    ag.add_argument("--lado", required=True, choices=["over", "under"])
    ag.add_argument("--linea", required=True, type=float, help="linea de Draftea, ej. 224.5")
    ag.add_argument("--cuota", required=True, type=float, help="cuota decimal de Draftea, ej. 1.91")
    ag.add_argument("--monto", required=True, type=float, help="pesos apostados")
    tipo = ag.add_mutually_exclusive_group(required=True)
    tipo.add_argument("--papel", action="store_true", help="apuesta en papel (sin dinero)")
    tipo.add_argument("--real", action="store_true", help="apuesta con dinero real")
    ag.add_argument("--fecha", type=date.fromisoformat, help="dia del partido AAAA-MM-DD CDMX (default hoy)")
    ag.add_argument("--nota", help="comentario libre")
    ag.add_argument("--segunda", action="store_true", help="permite una segunda apuesta del mismo partido")

    ls = sub.add_parser("listar", help="muestra la bitacora")
    ls.add_argument("--solo", choices=["papel", "real"])
    args = parser.parse_args()

    if args.prueba:
        _comprobaciones()
        return
    if args.accion is None:
        parser.print_help()
        return

    bets = connect_journal(args.bitacora)
    if args.accion == "listar":
        filtro = None if args.solo is None else args.solo == "papel"
        print(format_bets(list_bets(bets, filtro)))
        return

    if not args.db.exists():
        sys.exit(f"No existe {args.db}. Haz 'git pull' para traer la base mas reciente.")
    snap = sqlite3.connect(args.db)
    try:
        dia = args.fecha or datetime.now(CDMX).date()
        juego = find_game(snap, args.league, args.equipo, dia)
        bet_id, foto, avisos = record_bet(
            bets, snap, league=args.league, game=juego, line=args.linea, side=args.lado,
            odds=args.cuota, stake=args.monto, is_paper=args.papel, notes=args.nota,
            permitir_segunda=args.segunda)
    except ValueError as e:
        sys.exit(f"No se registro: {e}")
    print(f"Apuesta #{bet_id} guardada: {juego['away']} @ {juego['home']}, "
          f"{args.lado} {args.linea} a {args.cuota} por ${args.monto:,.0f} "
          f"({'papel' if args.papel else 'REAL'}).")
    if foto["mu"] is not None:
        print(f"  Pinnacle {foto['ref_line']:.1f} ({foto['ref_captured_at']}) -> mu {foto['mu']:.1f}, "
              f"p_gana {foto['p_win']:.1%}, cuota justa {foto['fair_odds']:.3f}, EV {foto['ev']:+.1%}")
    for a in avisos:
        print(f"  AVISO: {a}")


if __name__ == "__main__":
    main()
