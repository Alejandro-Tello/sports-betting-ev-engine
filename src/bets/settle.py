"""
MeewMa 4.0 - Paso 3b/3c: liquidar apuestas y medir CLV.

Une la bitacora (bets) con los resultados finales (results, ambos en
data/bitacora.db) y con la linea de cierre de Pinnacle (data/meewma.db).
No modifica ninguna fila: todo se calcula al consultar.

Conceptos:
- Liquidar: decidir si la apuesta gano, perdio o fue empate (push) con el total real.
  Ej.: over 224.5 y el partido termina 227 -> gana. Over 224.0 y termina 224 -> empate
  (te devuelven el monto).
- Ganancia: gana -> monto x (cuota - 1); pierde -> -monto; empate -> 0.
  Ej.: $100 a 1.91 -> +$91 o -$100.
- ROI (retorno sobre lo apostado): ganancia total / monto total. Ej.: +$45 en $1,000 -> +4.5%.
- Linea de cierre: la ultima linea de Pinnacle capturada antes de que empiece el partido.
  Es el precio mas "sabio" del mercado, porque ya incorpora toda la informacion.
- CLV (Closing Line Value): el EV de tu apuesta medido con el precio de CIERRE, no con el
  de cuando apostaste. Ej.: tomaste over 222.5 a 1.91; al cierre la cuota justa de ese over
  era 1.80 -> CLV = 1.91 / 1.80 - 1 = +6.1%. Con lineas enteras se cuenta el empate:
  CLV = p_gana_cierre x cuota + p_empate_cierre - 1.
  Por que importa: el resultado de 20 apuestas es casi pura suerte, pero un CLV positivo
  constante indica que si le ganas al mercado. Es la validacion antes de usar dinero real.

Uso:
    python src/bets/settle.py                 # todas las apuestas + resumen
    python src/bets/settle.py --solo papel
    python src/bets/settle.py --prueba        # comprobaciones con bases temporales
"""

import argparse
import sqlite3
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.bets.journal import (BITACORA_PATH, connect_journal, list_bets,  # noqa: E402
                              price_snapshot, reference_line_at)
from src.pricing.config import get_sigma  # noqa: E402
from src.results.final_scores import ensure_results_table  # noqa: E402
from src.storage.db import DB_PATH  # noqa: E402

MARCA_PRUEBA = "prueba"  # una apuesta con esta palabra en la nota no cuenta para ROI ni CLV


# --------------------------------- liquidar ----------------------------------
def outcome(total_real: int, line: float, side: str) -> str:
    """
    'gana', 'pierde' o 'empate' de un over/under.

    Ejemplo: outcome(227, 224.5, 'over') -> 'gana'; outcome(224, 224.0, 'under') -> 'empate'.
    """
    if total_real == line:
        return "empate"
    over_gana = total_real > line
    return "gana" if over_gana == (side == "over") else "pierde"


def profit(stake: float, odds: float, resultado: str) -> float:
    """
    Ganancia en pesos. Ejemplo: profit(100, 1.91, 'gana') -> 91.0; 'pierde' -> -100.0.
    """
    return {"gana": stake * (odds - 1), "pierde": -stake, "empate": 0.0}[resultado]


# ----------------------------------- CLV -------------------------------------
def closing_value(snap_conn: sqlite3.Connection, bet: dict) -> dict:
    """
    Precio justo de cierre de la apuesta y su CLV.

    Usa la ultima linea de Pinnacle antes del inicio y la lleva a la linea de Draftea con
    la distribucion Normal (igual que la foto al apostar). Sin linea de cierre -> None.
    Ejemplo: cierre Pinnacle 226.0 a 1.88/1.98 (mu ~ 226.6), over 222.5 a 1.91
             -> cuota justa cierre ~ 1.696, CLV ~ +12.6%.
    """
    ref = reference_line_at(snap_conn, bet["league"], bet["game_id"], bet["commence_time"])
    foto = price_snapshot(ref, bet["line"], bet["side"], bet["odds"], get_sigma(bet["league"]))
    return {"close_line": foto["ref_line"], "close_mu": foto["mu"],
            "close_fair_odds": foto["fair_odds"], "clv": foto["ev"]}


def settle_bets(bets_conn: sqlite3.Connection, snap_conn: sqlite3.Connection,
                is_paper: bool | None = None) -> pd.DataFrame:
    """
    La bitacora con resultado, ganancia y CLV de cada apuesta (pensado para Streamlit).

    Columnas nuevas: total_real, resultado ('pendiente' si aun no hay marcador), ganancia,
    close_line, close_mu, close_fair_odds, clv. El CLV existe aunque no haya marcador:
    solo depende de la linea de cierre.
    """
    ensure_results_table(bets_conn)
    df = list_bets(bets_conn, is_paper)
    if df.empty:
        return df
    totales = pd.read_sql_query("SELECT league, game_id, total_real FROM results", bets_conn)
    df = df.merge(totales, on=["league", "game_id"], how="left")
    df["resultado"] = [
        "pendiente" if pd.isna(t) else outcome(int(t), line, side)
        for t, line, side in zip(df["total_real"], df["line"], df["side"])
    ]
    df["ganancia"] = [
        None if r == "pendiente" else profit(s, o, r)
        for s, o, r in zip(df["stake"], df["odds"], df["resultado"])
    ]
    cierre = pd.DataFrame([closing_value(snap_conn, b) for b in df.to_dict("records")])
    return pd.concat([df, cierre], axis=1)


def is_test_bet(notes) -> bool:
    """
    True si la nota marca la apuesta como de prueba (sin importar mayusculas).

    Ejemplo: 'PRUEBA' -> True; 'prueba de la app' -> True; 'linea movida' -> False; None -> False.
    """
    return isinstance(notes, str) and MARCA_PRUEBA in notes.lower()


def exclude_tests(df: pd.DataFrame) -> pd.DataFrame:
    """
    Quita las apuestas de prueba antes de calcular ROI y CLV (se conservan en la bitacora).

    Ejemplo: 3 apuestas, una con nota 'PRUEBA' -> quedan 2.
    """
    if df.empty:
        return df
    return df[~df["notes"].map(is_test_bet)]


def summary(df: pd.DataFrame) -> dict:
    """
    Resumen de apuestas liquidadas: conteos, ganancia, ROI y CLV promedio.

    Ejemplo: 2 apuestas de $100 (una gana a 1.91, otra pierde) -> ganancia -9, ROI -4.5%.
    """
    hechas = df[df["resultado"] != "pendiente"] if not df.empty else df
    con_clv = df["clv"].dropna() if not df.empty else pd.Series(dtype=float)
    monto = float(hechas["stake"].sum()) if not hechas.empty else 0.0
    ganancia = float(hechas["ganancia"].sum()) if not hechas.empty else 0.0
    conteo = hechas["resultado"].value_counts() if not hechas.empty else {}
    return {
        "apuestas": len(df), "liquidadas": len(hechas),
        "ganadas": int(conteo.get("gana", 0)), "perdidas": int(conteo.get("pierde", 0)),
        "empates": int(conteo.get("empate", 0)),
        "monto": monto, "ganancia": ganancia, "roi": ganancia / monto if monto else None,
        "clv_promedio": float(con_clv.mean()) if len(con_clv) else None,
        "clv_positivo": float((con_clv > 0).mean()) if len(con_clv) else None,
    }


def bankroll_curve(df: pd.DataFrame) -> pd.DataFrame:
    """
    Ganancia acumulada apuesta por apuesta (solo liquidadas, en orden de inicio del partido).

    Para la grafica de bankroll. Ej.: +91, -100, +95 -> acumulada 91, -9, 86.
    """
    hechas = df[df["resultado"] != "pendiente"] if not df.empty else df
    if hechas.empty:
        return pd.DataFrame(columns=["bet_id", "commence_time", "n", "ganancia", "ganancia_acum"])
    hechas = hechas.sort_values(["commence_time", "bet_id"]).reset_index(drop=True)
    hechas["n"] = range(1, len(hechas) + 1)  # numero de apuesta: eje x de la grafica
    hechas["ganancia_acum"] = hechas["ganancia"].astype(float).cumsum()
    return hechas


def clv_trend(df: pd.DataFrame) -> pd.DataFrame:
    """
    CLV de cada apuesta y su promedio acumulado (en orden de inicio del partido).

    El promedio acumulado muestra si el CLV se sostiene al crecer la muestra.
    Ej.: CLV +4%, -1%, +3% -> promedio acumulado +4.0%, +1.5%, +2.0%.
    """
    con_clv = df.dropna(subset=["clv"]) if not df.empty else df
    if con_clv.empty:
        return pd.DataFrame(columns=["bet_id", "commence_time", "n", "clv", "clv_prom_acum"])
    con_clv = con_clv.sort_values(["commence_time", "bet_id"]).reset_index(drop=True)
    con_clv["n"] = range(1, len(con_clv) + 1)
    con_clv["clv_prom_acum"] = con_clv["clv"].astype(float).expanding().mean()
    return con_clv


def format_settled(df: pd.DataFrame) -> str:
    """Tabla corta para la terminal."""
    if df.empty:
        return "La bitacora esta vacia."
    t = pd.DataFrame({
        "id": df["bet_id"],
        "partido": df["away"].str.split().str[-1] + " @ " + df["home"].str.split().str[-1],
        "apuesta": df["side"] + " " + df["line"].map("{:.1f}".format),
        "cuota": df["odds"].map("{:.2f}".format),
        "tipo": df["is_paper"].map({1: "papel", 0: "REAL"}),
        "total": df["total_real"].map(lambda x: "-" if pd.isna(x) else f"{int(x)}"),
        "resultado": df["resultado"],
        "ganancia": df["ganancia"].map(lambda x: "-" if pd.isna(x) else f"{x:+,.0f}"),
        "EV apostar": df["ev"].map(lambda x: "-" if pd.isna(x) else f"{x:+.1%}"),
        "justa cierre": df["close_fair_odds"].map(lambda x: "-" if pd.isna(x) else f"{x:.3f}"),
        "CLV": df["clv"].map(lambda x: "-" if pd.isna(x) else f"{x:+.1%}"),
    })
    return t.to_string(index=False)


def format_summary(r: dict, titulo: str) -> str:
    """Resumen en una linea por concepto."""
    def pct(x, fmt="+.1%"):
        return "-" if x is None else format(x, fmt)

    return (f"{titulo}: {r['liquidadas']} de {r['apuestas']} liquidadas "
            f"({r['ganadas']} G, {r['perdidas']} P, {r['empates']} E). "
            f"Ganancia {'+' if r['ganancia'] >= 0 else '-'}${abs(r['ganancia']):,.0f} sobre ${r['monto']:,.0f} (ROI {pct(r['roi'])}). "
            f"CLV promedio {pct(r['clv_promedio'])}, "
            f"CLV positivo en {pct(r['clv_positivo'], '.0%')} de las apuestas.")


# ------------------------------ comprobaciones -------------------------------
def _comprobaciones() -> None:
    import tempfile
    from datetime import datetime, timezone

    from src.bets.journal import record_bet
    from src.pricing.fair_total import fair_total_from_odds, outcome_probabilities
    from src.results.final_scores import save_results
    from src.storage.db import connect, insert_snapshots

    # 1) Liquidar y ganancia
    assert outcome(227, 224.5, "over") == "gana" and outcome(227, 224.5, "under") == "pierde"
    assert outcome(224, 224.0, "under") == "empate" and outcome(220, 224.5, "under") == "gana"
    assert abs(profit(100, 1.91, "gana") - 91.0) < 1e-9 and profit(100, 1.91, "pierde") == -100
    assert profit(100, 1.91, "empate") == 0

    base = {"league": "nba", "home": "Memphis Grizzlies", "away": "Milwaukee Bucks",
            "game_id": "g1", "commence_time": "2026-12-13T01:10:00Z"}
    filas = [
        {**base, "captured_at": "2026-12-12T15:07:00Z", "bookmaker": "pinnacle", "line": 224.5,
         "over_odds": 1.95, "under_odds": 1.89, "snapshot_type": "apertura"},
        {**base, "captured_at": "2026-12-13T00:42:00Z", "bookmaker": "pinnacle", "line": 226.0,
         "over_odds": 1.88, "under_odds": 1.98, "snapshot_type": "cierre"},
        {**base, "captured_at": "2026-12-13T02:00:00Z", "bookmaker": "pinnacle", "line": 240.5,
         "over_odds": 1.91, "under_odds": 1.91, "snapshot_type": "cierre"},  # en vivo: se ignora
        {**base, "game_id": "g2", "home": "Utah Jazz", "away": "Denver Nuggets",
         "commence_time": "2026-12-13T02:40:00Z", "captured_at": "2026-12-12T15:07:00Z",
         "bookmaker": "pinnacle", "line": 231.5, "over_odds": 1.91, "under_odds": 1.91,
         "snapshot_type": "apertura"},
    ]
    with tempfile.TemporaryDirectory() as tmp:  # nunca toca las bases reales
        snap = connect(Path(tmp) / "meewma.db")
        insert_snapshots(snap, filas)
        snap.row_factory = sqlite3.Row
        g1, g2 = (snap.execute("SELECT * FROM snapshots WHERE game_id = ?", (g,)).fetchone()
                  for g in ("g1", "g2"))
        bets = connect_journal(Path(tmp) / "bitacora.db")
        apostar = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)  # antes del cierre
        record_bet(bets, snap, league="nba", game=g1, line=222.5, side="over", odds=1.91,
                   stake=100, is_paper=True, placed_at=apostar)
        record_bet(bets, snap, league="nba", game=g2, line=230.5, side="under", odds=1.87,
                   stake=100, is_paper=True, placed_at=apostar)

        # 2) Sin resultados: todo pendiente, pero el CLV ya existe
        df = settle_bets(bets, snap)
        assert list(df["resultado"]) == ["pendiente", "pendiente"]
        fila_g1 = df[df["game_id"] == "g1"].iloc[0]
        mu_cierre = fair_total_from_odds(226.0, 1.88, 1.98, 18.0)
        p_over, _, _ = outcome_probabilities(222.5, mu_cierre, 18.0)
        assert fila_g1["close_line"] == 226.0  # la de 02:00 (ya empezado) no cuenta
        assert abs(fila_g1["clv"] - (p_over * 1.91 - 1)) < 1e-12
        assert abs(fila_g1["close_fair_odds"] - 1 / p_over) < 1e-12

        # 3) Con resultados: g1 termina 227 (over gana), g2 termina 233 (under pierde)
        save_results(bets, "nba", [
            {"game_id": "g1", "nba_game_id": "0022600001", "game_date": "2026-12-12",
             "home": "Memphis Grizzlies", "away": "Milwaukee Bucks", "home_pts": 118,
             "away_pts": 109, "total_real": 227},
            {"game_id": "g2", "nba_game_id": "0022600002", "game_date": "2026-12-12",
             "home": "Utah Jazz", "away": "Denver Nuggets", "home_pts": 120,
             "away_pts": 113, "total_real": 233}])
        df = settle_bets(bets, snap)
        r = summary(df)
        assert (r["ganadas"], r["perdidas"], r["liquidadas"]) == (1, 1, 2)
        assert abs(r["ganancia"] - (91 - 100)) < 1e-9 and abs(r["roi"] - (-0.045)) < 1e-9
        print(format_settled(df))
        print(format_summary(r, "Papel"))
        print(f"\nEjemplo: over 222.5 a 1.91; cierre Pinnacle 226.0 -> mu {mu_cierre:.1f}, "
              f"cuota justa {1 / p_over:.3f}, CLV {fila_g1['clv']:+.1%}")
        snap.close()
        bets.close()
    # apuestas de prueba: se reconocen por la nota y se quitan del resumen
    assert is_test_bet("PRUEBA") and is_test_bet("prueba de la app")
    assert not is_test_bet("linea movida") and not is_test_bet(None)
    assert len(exclude_tests(pd.DataFrame({"notes": ["PRUEBA", None, "ok"]}))) == 2
    # curvas para las graficas de la app
    ej = pd.DataFrame({"bet_id": [1, 2, 3, 4], "commence_time": ["b", "a", "c", "d"],
                       "resultado": ["pierde", "gana", "gana", "pendiente"],
                       "ganancia": [-100, 91, 95, None], "clv": [-0.01, 0.04, 0.03, None]})
    assert bankroll_curve(ej)["ganancia_acum"].tolist() == [91, -9, 86]
    prom = clv_trend(ej)["clv_prom_acum"].tolist()
    assert all(abs(a - b) < 1e-12 for a, b in zip(prom, [0.04, 0.015, 0.02]))
    print("Todas las comprobaciones pasaron.")


# ------------------------------ linea de comandos ----------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Liquidar apuestas y CLV (MeewMa 4.0).")
    parser.add_argument("--solo", choices=["papel", "real"])
    parser.add_argument("--db", type=Path, default=DB_PATH, help="base de lineas (meewma.db)")
    parser.add_argument("--bitacora", type=Path, default=BITACORA_PATH)
    parser.add_argument("--prueba", action="store_true", help="corre las comprobaciones y sale")
    parser.add_argument("--incluir-pruebas", action="store_true",
                        help="cuenta en el resumen las apuestas con nota 'PRUEBA'")
    args = parser.parse_args()
    if args.prueba:
        _comprobaciones()
        return
    if not args.db.exists():
        sys.exit(f"No existe {args.db}. Haz 'git pull' para traer la base mas reciente.")

    bets = connect_journal(args.bitacora)
    snap = sqlite3.connect(args.db)
    df = settle_bets(bets, snap, None if args.solo is None else args.solo == "papel")
    print(format_settled(df))
    if df.empty:
        return
    print()
    metricas = df if args.incluir_pruebas else exclude_tests(df)
    if len(metricas) < len(df):
        print(f"({len(df) - len(metricas)} apuesta(s) de prueba fuera del resumen; usa --incluir-pruebas para contarlas)")
    for valor, nombre in ((1, "Papel"), (0, "REAL")):
        parte = metricas[metricas["is_paper"] == valor]
        if not parte.empty:
            print(format_summary(summary(parte), nombre))


if __name__ == "__main__":
    main()
