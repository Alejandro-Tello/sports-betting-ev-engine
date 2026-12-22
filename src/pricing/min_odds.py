"""
MeewMa 4.0 - Motor de precios, paso 2b: probabilidad por linea, EV y cuota minima.

Con el total justo mu (de fair_total.py) y sigma (de config.py) ya podemos
calcular la probabilidad de over/under en CUALQUIER linea, no solo en la de
Pinnacle. Eso permite comparar contra las lineas de Draftea, que suelen ser
distintas (ej. Pinnacle 226.0 y Draftea 224.5).

Conceptos:
- Cuota justa: la cuota con la que, a la larga, ni ganas ni pierdes.
  En una linea .5 es 1 / p. Ej.: p = 0.55 -> cuota justa 1.818.
- EV (valor esperado): cuanto ganas en promedio por cada peso apostado.
  EV = p_gana * cuota + p_empate * 1 - 1   (en un empate te devuelven el peso).
  Ej.: p = 0.55 a cuota 1.90 -> 0.55 * 1.90 - 1 = +4.5%.
- Cuota minima: la cuota mas baja que todavia deja EV >= margen (1%).
  Despejando de la formula del EV: cuota_min = (1 + margen - p_empate) / p_gana.
  Ej.: p = 0.55 en linea .5 -> 1.01 / 0.55 = 1.836. Si Draftea paga 1.87, apuesta;
  si paga 1.83, no.
"""

import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.pricing.fair_total import outcome_probabilities  # noqa: E402

MARGEN_EV = 0.01          # EV minimo para apostar (decision 4 del diseno; era 2% hasta el 22-dic-2026)


def expected_value(p_win: float, odds: float, p_push: float = 0.0) -> float:
    """
    EV por cada peso apostado. En un empate (push) se devuelve el peso.

    Ejemplo: p_win 0.55, cuota 1.90 -> 0.045 (+4.5%)
    Ejemplo con empate: p_win 0.48, p_push 0.02, cuota 2.10 -> 0.028
    """
    return p_win * odds + p_push - 1.0


def fair_odds(p_win: float, p_push: float = 0.0) -> float:
    """
    Cuota justa (EV = 0). Con empate posible: (1 - p_push) / p_win.

    Ejemplo: p_win 0.55 -> 1.818
    """
    return min_odds(p_win, p_push, margin=0.0)


def min_odds(p_win: float, p_push: float = 0.0, margin: float = MARGEN_EV) -> float:
    """
    Cuota minima para que el EV sea al menos `margin`.

    Ejemplo: p_win 0.55, margen 1% -> 1.01 / 0.55 = 1.836
    """
    if not 0.0 < p_win < 1.0:
        raise ValueError(f"p_win debe estar entre 0 y 1; se recibio {p_win}")
    return (1.0 + margin - p_push) / p_win


def line_prices(line: float, mu: float, sigma: float, margin: float = MARGEN_EV) -> dict:
    """
    Todo lo de una linea: probabilidades, cuotas justas y cuotas minimas de over y under.

    Ejemplo: linea 222.5, mu 225, sigma 18 -> p_over 0.555, cuota_min_over 1.819
    """
    p_over, p_under, p_push = outcome_probabilities(line, mu, sigma)
    return {
        "linea": line,
        "dist_mu": round(line - mu, 2),
        "p_over": p_over,
        "p_under": p_under,
        "p_empate": p_push,
        "justa_over": fair_odds(p_over, p_push),
        "min_over": min_odds(p_over, p_push, margin),
        "justa_under": fair_odds(p_under, p_push),
        "min_under": min_odds(p_under, p_push, margin),
    }


def min_odds_table(mu: float, sigma: float, half_width: int = 6,
                   include_integers: bool = False, margin: float = MARGEN_EV) -> pd.DataFrame:
    """
    Tabla de cuotas minimas para las lineas alrededor de mu.

    Por defecto solo lineas .5 (las que usa Draftea), de mu - half_width a mu + half_width.
    Ejemplo: mu 225.3 -> lineas 219.5, 220.5, ..., 230.5 (12 lineas).
    """
    paso = 0.5 if include_integers else 1.0
    primera = math.ceil((mu - half_width - 0.5) / paso) * paso + 0.5  # primera linea de la rejilla >= mu - half_width
    if primera < mu - half_width:
        primera += paso
    lineas = []
    x = primera
    while x <= mu + half_width:
        lineas.append(x)
        x += paso
    return pd.DataFrame([line_prices(x, mu, sigma, margin) for x in lineas])


def side_to_check(draftea_center: float, mu: float) -> str | None:
    """
    Que lado revisar segun la linea central de Draftea (decision 5 del diseno).

    Solo dice el lado; si conviene apostar lo decide la cuota minima (EV), no la distancia.
    - Si es igual a mu: None (ningun lado tiene ventaja).
    - Si esta por DEBAJO de mu: "over" (Draftea espera menos puntos que el mercado).
    - Si esta por ENCIMA de mu: "under".

    Ejemplo: mu 225, Draftea 223.0 -> "over"; Draftea 226.5 -> "under".
    """
    distancia = draftea_center - mu
    if distancia == 0:
        return None
    return "over" if distancia < 0 else "under"


def format_table(table: pd.DataFrame) -> str:
    """Tabla lista para leer en la terminal (probabilidades en %, cuotas con 3 decimales)."""
    t = table.copy()
    for col in ("p_over", "p_under", "p_empate"):
        t[col] = (t[col] * 100).map("{:.1f}%".format)
    for col in ("justa_over", "min_over", "justa_under", "min_under"):
        t[col] = t[col].map("{:.3f}".format)
    return t.to_string(index=False)


# --------------------------- comprobaciones ----------------------------------
if __name__ == "__main__":
    from src.pricing.fair_total import fair_total_from_odds

    s = 18.0

    # 1) EV y cuota minima con numeros del docstring
    assert abs(expected_value(0.55, 1.90) - 0.045) < 1e-12
    assert abs(min_odds(0.55) - 1.01 / 0.55) < 1e-12
    assert abs(fair_odds(0.55) - 1 / 0.55) < 1e-12

    # 2) A la cuota minima el EV es exactamente MARGEN_EV (con y sin empate)
    for p, e in [(0.55, 0.0), (0.48, 0.022)]:
        assert abs(expected_value(p, min_odds(p, e), e) - MARGEN_EV) < 1e-12

    # 3) Linea igual a mu (.5): 50/50, cuota justa 2.00, minima 2.02
    r = line_prices(224.5, 224.5, s)
    assert abs(r["p_over"] - 0.5) < 1e-12 and abs(r["min_over"] - 2.02) < 1e-9

    # 4) Linea por debajo de mu -> el over es mas probable y su cuota minima mas baja
    r = line_prices(221.5, 224.5, s)
    assert r["p_over"] > 0.5 and r["min_over"] < r["min_under"]

    # 5) Linea entera: hay empate y la cuota justa lo descuenta
    r = line_prices(223.0, 223.0, s)
    assert r["p_empate"] > 0.02 and abs(r["justa_over"] - 2.0) < 1e-9

    # 6) Lado a revisar: solo depende de que lado de mu esta la linea, sin distancia minima
    assert side_to_check(221.5, 225.0) == "over"
    assert side_to_check(226.5, 225.0) == "under"
    assert side_to_check(225.0, 225.0) is None

    # 6b) A 2 puntos de mu y cuota 1.91 el EV es ~ +3.9%: pasa (la regla de 2.5 puntos lo tiraba)
    r = line_prices(222.5, 224.5, s)
    assert abs(expected_value(r["p_over"], 1.91) - 0.039) < 0.001 and r["min_over"] < 1.91
    # y a 0.7 puntos el EV es negativo: no pasa
    r = line_prices(222.5, 223.2, s)
    assert expected_value(r["p_over"], 1.91) < 0 and r["min_over"] > 1.91

    # 7) Partido real de la captura: Grizzlies-Bucks, Pinnacle 226.0 a 1.88 / 1.98
    mu = fair_total_from_odds(226.0, 1.88, 1.98, s)
    tabla = min_odds_table(mu, s)
    assert len(tabla) in (12, 13) and tabla["min_over"].is_monotonic_increasing
    print(f"Grizzlies vs Bucks - Pinnacle 226.0 a 1.88/1.98 -> mu = {mu:.2f}, sigma = {s}")
    print(format_table(tabla))

    print("\nTodas las comprobaciones pasaron.")
