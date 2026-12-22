"""
MeewMa 4.0 - Tabla de cuotas minimas del dia, leyendo data/meewma.db.

Para cada partido del dia:
  1. Toma el ULTIMO snapshot de Pinnacle antes de que empiece el partido.
  2. Calcula el total justo mu (fair_total.py) con la sigma de la liga (config.py).
  3. Imprime la tabla de cuotas minimas por linea .5 (min_odds.py).

Asi, al abrir Draftea solo hay que comparar: si Draftea paga MAS que la cuota
minima de esa linea y ese lado, la apuesta tiene EV >= 1% (MARGEN_EV en min_odds.py).

"Dia" = fecha en hora de la Ciudad de Mexico (UTC-6 todo el ano; Mexico ya no
cambia de horario desde 2022). Ej.: un partido a las 01:10 UTC del 13-dic es
a las 7:10 pm del 12-dic en CDMX, asi que sale en la tabla del 12.

Uso:
    python src/pricing/daily_table.py                     # hoy, NBA
    python src/pricing/daily_table.py --fecha 2026-12-12  # otro dia
    python src/pricing/daily_table.py --league wnba --ancho 8
    python src/pricing/daily_table.py --prueba            # comprobaciones con una base temporal
"""

import argparse
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.pricing.config import get_sigma  # noqa: E402
from src.pricing.fair_total import fair_total_from_odds  # noqa: E402
from src.pricing.min_odds import MARGEN_EV, min_odds_table  # noqa: E402
from src.storage.db import DB_PATH, connect  # noqa: E402

CDMX = timezone(timedelta(hours=-6), "CDMX")
REFERENCIA = "pinnacle"
APOYO = ("lowvig", "betonlineag")
HORAS_DATO_VIEJO = 3  # avisar si la ultima linea de Pinnacle tiene mas de 3 h


def parse_utc(texto: str) -> datetime:
    """'2026-12-13T01:10:00Z' -> datetime con zona UTC."""
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


def day_bounds_utc(dia: date) -> tuple[str, str]:
    """
    Inicio y fin (UTC, texto ISO) de un dia en hora CDMX.

    Ejemplo: 2026-12-12 -> ('2026-12-12T06:00:00Z', '2026-12-13T06:00:00Z')
    """
    inicio = datetime(dia.year, dia.month, dia.day, tzinfo=CDMX).astimezone(timezone.utc)
    fin = inicio + timedelta(days=1)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return inicio.strftime(fmt), fin.strftime(fmt)


def games_of_day(conn: sqlite3.Connection, league: str, dia: date) -> list[sqlite3.Row]:
    """
    Partidos (uno por game_id) que empiezan en ese dia CDMX, ordenados por hora.

    Las fechas se guardan como texto ISO UTC, asi que se pueden comparar como texto.
    """
    inicio, fin = day_bounds_utc(dia)
    return conn.execute(
        """
        SELECT game_id, MAX(commence_time) AS commence_time, home, away
        FROM snapshots
        WHERE league = ? AND commence_time >= ? AND commence_time < ?
        GROUP BY game_id
        ORDER BY commence_time, game_id
        """,
        (league, inicio, fin),
    ).fetchall()


def latest_line(conn: sqlite3.Connection, league: str, game_id: str,
                bookmaker: str) -> sqlite3.Row | None:
    """
    Ultima linea de una casa para un partido, capturada antes de que empiece.

    Si en esa captura la casa ofrecia varias lineas, se toma la principal:
    la de cuotas mas parejas (ej. 226.0 a 1.93/1.93 en vez de 230.0 a 2.40/1.60).
    """
    return conn.execute(
        """
        SELECT captured_at, commence_time, line, over_odds, under_odds, snapshot_type
        FROM snapshots
        WHERE league = ? AND game_id = ? AND bookmaker = ?
          AND captured_at < commence_time
          AND captured_at = (
              SELECT MAX(captured_at) FROM snapshots
              WHERE league = ? AND game_id = ? AND bookmaker = ? AND captured_at < commence_time
          )
        ORDER BY ABS(over_odds - under_odds)
        LIMIT 1
        """,
        (league, game_id, bookmaker, league, game_id, bookmaker),
    ).fetchone()


def game_pricing(conn: sqlite3.Connection, league: str, game: sqlite3.Row,
                 sigma: float, ancho: int, ahora: datetime) -> dict:
    """
    Datos de precio de un partido, sin formato (los usan la terminal y la app Streamlit).

    Ejemplo de salida (resumida): {'away': 'Hawks', 'home': 'Nuggets', 'inicio': datetime UTC,
    'ya_empezo': False, 'ref': fila de Pinnacle o None, 'mu': 226.4, 'edad_h': 1.2,
    'linea_vieja': False, 'apoyo': [('lowvig', 226.5, 226.6)], 'tabla': DataFrame}
    Si no hay linea de Pinnacle antes del inicio: ref, mu y tabla quedan en None.
    """
    inicio = parse_utc(game["commence_time"])
    datos = {"game_id": game["game_id"], "away": game["away"], "home": game["home"],
             "inicio": inicio, "ya_empezo": inicio <= ahora, "ref": None, "mu": None,
             "capturada": None, "edad_h": None, "linea_vieja": False, "apoyo": [], "tabla": None}
    ref = latest_line(conn, league, game["game_id"], REFERENCIA)
    if ref is None:
        return datos
    mu = fair_total_from_odds(ref["line"], ref["over_odds"], ref["under_odds"], sigma)
    capturada = parse_utc(ref["captured_at"])
    edad_h = (min(ahora, inicio) - capturada).total_seconds() / 3600
    apoyo = []
    for casa in APOYO:
        r = latest_line(conn, league, game["game_id"], casa)
        if r is not None:
            mu_casa = fair_total_from_odds(r["line"], r["over_odds"], r["under_odds"], sigma)
            apoyo.append((casa, r["line"], mu_casa))
    datos.update(ref=ref, mu=mu, capturada=capturada, edad_h=edad_h,
                 linea_vieja=edad_h > HORAS_DATO_VIEJO, apoyo=apoyo,
                 tabla=min_odds_table(mu, sigma, half_width=ancho))
    return datos


def game_report(conn: sqlite3.Connection, league: str, game: sqlite3.Row,
                sigma: float, ancho: int, ahora: datetime) -> str:
    """Bloque de texto de un partido: encabezado, mu, lado a revisar y tabla."""
    d = game_pricing(conn, league, game, sigma, ancho, ahora)
    hora = d["inicio"].astimezone(CDMX).strftime("%H:%M")
    lineas = [f"{d['away']} @ {d['home']}  -  {hora} CDMX"]
    if d["ya_empezo"]:
        lineas[0] += "  (ya empezo)"

    ref, mu = d["ref"], d["mu"]
    if ref is None:
        lineas.append("  Sin linea de Pinnacle antes del inicio: no hay precio justo, no apostar.")
        return "\n".join(lineas)

    lineas.append(
        f"  Pinnacle {ref['line']:.1f} a {ref['over_odds']:.2f}/{ref['under_odds']:.2f} "
        f"({ref['snapshot_type']}, {d['capturada'].astimezone(CDMX):%d-%b %H:%M} CDMX)"
        f"  ->  mu = {mu:.1f}"
    )
    if d["linea_vieja"]:
        lineas.append(f"  AVISO: la linea tiene {d['edad_h']:.0f} h; corre una captura pre_apuesta antes de apostar.")

    if d["apoyo"]:
        lineas.append("  Apoyo: " + ", ".join(f"{casa} {linea:.1f} (mu {m:.1f})"
                                              for casa, linea, m in d["apoyo"]))

    lineas.append(
        f"  Linea central de Draftea debajo de {mu:.1f}: revisa OVER; arriba: UNDER. "
        f"Apuesta solo si paga igual o mas que la cuota minima."
    )
    lineas.append(format_compact(d["tabla"]))
    return "\n".join(lineas)


def format_compact(tabla) -> str:
    """
    Tabla corta para usar junto a Draftea: linea, probabilidad y cuota minima de cada lado.
    """
    filas = ["    linea   p_over  min_over   p_under  min_under"]
    for _, r in tabla.iterrows():
        filas.append(
            f"    {r['linea']:6.1f}  {r['p_over'] * 100:5.1f}%  {r['min_over']:8.3f}"
            f"   {r['p_under'] * 100:5.1f}%  {r['min_under']:9.3f}"
        )
    return "\n".join(filas)


def daily_report(conn: sqlite3.Connection, league: str, dia: date,
                 ancho: int = 6, ahora: datetime | None = None) -> str:
    """Reporte completo del dia: un bloque por partido."""
    conn.row_factory = sqlite3.Row
    ahora = ahora or datetime.now(timezone.utc)
    sigma = get_sigma(league)
    juegos = games_of_day(conn, league, dia)
    encabezado = (f"MeewMa - cuotas minimas (EV >= {MARGEN_EV:.0%}) - {league.upper()} {dia:%Y-%m-%d}"
                  f" - sigma {sigma:g} - {len(juegos)} partido(s)")
    if not juegos:
        return encabezado + "\n\nNo hay partidos capturados para ese dia en data/meewma.db."
    bloques = [game_report(conn, league, g, sigma, ancho, ahora) for g in juegos]
    return "\n\n".join([encabezado, *bloques])


# --------------------------- comprobaciones ----------------------------------
def _comprobaciones() -> None:
    import tempfile

    from src.storage.db import insert_snapshots

    # 1) Limites del dia CDMX
    assert day_bounds_utc(date(2026, 12, 12)) == ("2026-12-12T06:00:00Z", "2026-12-13T06:00:00Z")

    base = {"league": "nba", "home": "Memphis Grizzlies", "away": "Milwaukee Bucks",
            "game_id": "g1", "commence_time": "2026-12-13T01:10:00Z"}  # 7:10 pm CDMX del 12
    filas = [
        # apertura vieja
        {**base, "captured_at": "2026-12-12T15:07:00Z", "bookmaker": "pinnacle", "line": 224.5,
         "over_odds": 1.95, "under_odds": 1.89, "snapshot_type": "apertura"},
        # cierre: linea principal y una alterna en la misma captura
        {**base, "captured_at": "2026-12-12T23:27:00Z", "bookmaker": "pinnacle", "line": 226.0,
         "over_odds": 1.88, "under_odds": 1.98, "snapshot_type": "cierre"},
        {**base, "captured_at": "2026-12-12T23:27:00Z", "bookmaker": "pinnacle", "line": 230.0,
         "over_odds": 2.40, "under_odds": 1.60, "snapshot_type": "cierre"},
        # captura DESPUES del inicio: debe ignorarse
        {**base, "captured_at": "2026-12-13T01:42:00Z", "bookmaker": "pinnacle", "line": 240.0,
         "over_odds": 1.90, "under_odds": 1.90, "snapshot_type": "cierre"},
        {**base, "captured_at": "2026-12-12T23:27:00Z", "bookmaker": "lowvig", "line": 226.5,
         "over_odds": 1.93, "under_odds": 1.93, "snapshot_type": "cierre"},
        # partido sin Pinnacle, del mismo dia
        {**base, "game_id": "g2", "home": "Utah Jazz", "away": "Denver Nuggets",
         "commence_time": "2026-12-13T02:40:00Z", "captured_at": "2026-12-12T23:27:00Z",
         "bookmaker": "lowvig", "line": 231.5, "over_odds": 1.91, "under_odds": 1.91,
         "snapshot_type": "cierre"},
        # partido del dia siguiente (13-dic 7:10 pm CDMX): no debe salir
        {**base, "game_id": "g3", "commence_time": "2026-12-14T01:10:00Z",
         "captured_at": "2026-12-12T23:27:00Z", "bookmaker": "pinnacle", "line": 220.5,
         "over_odds": 1.91, "under_odds": 1.91, "snapshot_type": "cierre"},
    ]
    with tempfile.TemporaryDirectory() as tmp:  # nunca toca la base real
        conn = connect(Path(tmp) / "prueba.db")
        insert_snapshots(conn, filas)
        conn.row_factory = sqlite3.Row

        # 2) Solo partidos del 12-dic CDMX
        assert [g["game_id"] for g in games_of_day(conn, "nba", date(2026, 12, 12))] == ["g1", "g2"]

        # 3) Ultima linea ANTES del inicio, y la principal (cuotas mas parejas)
        r = latest_line(conn, "nba", "g1", "pinnacle")
        assert (r["line"], r["captured_at"]) == (226.0, "2026-12-12T23:27:00Z"), dict(r)

        ahora = datetime(2026, 12, 13, 0, 30, tzinfo=timezone.utc)
        reporte = daily_report(conn, "nba", date(2026, 12, 12), ahora=ahora)
        mu = fair_total_from_odds(226.0, 1.88, 1.98, 18.0)
        assert f"mu = {mu:.1f}" in reporte
        assert "Sin linea de Pinnacle" in reporte and "Apoyo: lowvig 226.5" in reporte
        assert "AVISO" not in reporte  # la linea tiene ~1 h

        # 4) Dato viejo: a las 01:00 UTC con solo la apertura de las 15:07 -> aviso
        conn.execute("DELETE FROM snapshots WHERE captured_at = '2026-12-12T23:27:00Z'")
        assert "AVISO" in daily_report(conn, "nba", date(2026, 12, 12), ahora=ahora)

        # 5) Dia sin partidos
        assert "No hay partidos" in daily_report(conn, "nba", date(2026, 12, 20), ahora=ahora)
        conn.close()

    print(reporte)
    print("\nTodas las comprobaciones pasaron.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tabla de cuotas minimas del dia (MeewMa 4.0).")
    parser.add_argument("--league", choices=["nba", "wnba"], default="nba")
    parser.add_argument("--fecha", type=date.fromisoformat,
                        help="AAAA-MM-DD en hora CDMX (por defecto, hoy)")
    parser.add_argument("--ancho", type=int, default=6,
                        help="puntos arriba y abajo de mu que cubre la tabla (default 6)")
    parser.add_argument("--db", type=Path, default=DB_PATH)
    parser.add_argument("--prueba", action="store_true", help="corre las comprobaciones y sale")
    args = parser.parse_args()

    if args.prueba:
        _comprobaciones()
        return
    if not args.db.exists():
        sys.exit(f"No existe {args.db}. Haz 'git pull' para traer la base mas reciente.")
    dia = args.fecha or datetime.now(CDMX).date()
    conn = sqlite3.connect(args.db)
    print(daily_report(conn, args.league, dia, ancho=args.ancho))
    conn.close()


if __name__ == "__main__":
    main()
