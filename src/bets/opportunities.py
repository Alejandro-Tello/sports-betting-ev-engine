"""
MeewMa 4.0 - Mejor oportunidad del dia: ordena por EV lo que ofrece Draftea.

Tu escribes, por partido, la linea y la cuota que ves en Draftea. MeewMa calcula el EV
de cada una y las ordena de mejor a peor. El EV permite comparar partidos distintos:
over 220.5 a 1.95 contra under 231.5 a 1.80 se comparan con un solo numero.

Que la mejor del dia sea la mejor no la hace buena: si su EV no llega al minimo
(MARGEN_EV, 1%), el veredicto es 'papel' (anotarla sin dinero) y el monto es $0.

Uso:
    python src/bets/opportunities.py     # comprobaciones
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.bets.journal import EV_SOSPECHOSO  # noqa: E402
from src.bets.kelly import suggested_stake  # noqa: E402
from src.pricing.fair_total import outcome_probabilities  # noqa: E402
from src.pricing.min_odds import MARGEN_EV, expected_value, side_to_check  # noqa: E402


def evaluate_offer(partido: str, line: float, odds: float, mu: float, sigma: float,
                   linea_vieja: bool = False) -> dict | None:
    """
    EV de una oferta de Draftea, del lado que indica mu. None si la linea es igual a mu.

    Veredicto:
    - 'papel': EV menor al minimo; no apostar dinero.
    - 'revisar': EV >= 15% o linea de Pinnacle vieja; puede ser un error, confirmar antes.
    - 'apostar': EV entre el minimo y 15%, con linea reciente.
    Ejemplo: linea 222.5 a 1.91, mu 224.5, sigma 18 -> over, EV +3.9%, 'apostar'.
    """
    lado = side_to_check(line, mu)
    if lado is None:
        return None
    p_over, p_under, p_push = outcome_probabilities(line, mu, sigma)
    p_win = p_over if lado == "over" else p_under
    ev = expected_value(p_win, odds, p_push)
    if ev < MARGEN_EV - 1e-9:
        veredicto = "papel"
    elif ev >= EV_SOSPECHOSO or linea_vieja:
        veredicto = "revisar"
    else:
        veredicto = "apostar"
    return {"partido": partido, "lado": lado, "linea": line, "cuota": odds,
            "p_win": p_win, "p_push": p_push, "ev": ev, "veredicto": veredicto}


def rank_offers(ofertas: list[dict], bankroll: float | None = None) -> list[dict]:
    """
    Ofertas de mayor a menor EV, con el monto sugerido por Kelly (None si no hay bankroll).

    Ejemplo: EV -1%, +4% y +2% con bankroll 1000 -> orden +4%, +2%, -1%; el ultimo con monto 0.
    """
    orden = sorted(ofertas, key=lambda o: o["ev"], reverse=True)
    return [{**o, "monto": None if bankroll is None else
             suggested_stake(bankroll, o["p_win"], o["cuota"], o["p_push"])["monto"]} for o in orden]


# --------------------------- comprobaciones ----------------------------------
if __name__ == "__main__":
    s = 18.0

    # 1) Lado, EV y veredicto
    buena = evaluate_offer("A @ B", 222.5, 1.91, 224.5, s)
    assert buena["lado"] == "over" and abs(buena["ev"] - 0.039) < 0.001 and buena["veredicto"] == "apostar"
    mala = evaluate_offer("C @ D", 223.5, 1.91, 222.8, s)  # under a 0.7 puntos
    assert mala["lado"] == "under" and mala["ev"] < 0 and mala["veredicto"] == "papel"
    assert evaluate_offer("E @ F", 224.5, 1.91, 224.5, s) is None

    # 2) EV demasiado alto o linea vieja -> revisar; una mala sigue en papel aunque sea vieja
    rara = evaluate_offer("G @ H", 215.5, 1.95, 226.5, s)
    assert rara["ev"] >= EV_SOSPECHOSO and rara["veredicto"] == "revisar"
    assert evaluate_offer("A @ B", 222.5, 1.91, 224.5, s, linea_vieja=True)["veredicto"] == "revisar"
    assert evaluate_offer("C @ D", 223.5, 1.91, 222.8, s, linea_vieja=True)["veredicto"] == "papel"

    # 3) Orden y montos
    lista = rank_offers([mala, buena], bankroll=1000)
    assert [o["partido"] for o in lista] == ["A @ B", "C @ D"]
    assert lista[0]["monto"] == 10 and lista[1]["monto"] == 0
    assert rank_offers([buena])[0]["monto"] is None and rank_offers([]) == []
    for o in lista:
        print(f"{o['partido']}: {o['lado']} {o['linea']} a {o['cuota']} -> EV {o['ev']:+.1%}, "
              f"{o['veredicto']}, ${o['monto']}")

    print("\nTodas las comprobaciones pasaron.")
