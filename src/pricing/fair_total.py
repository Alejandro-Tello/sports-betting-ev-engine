"""
MeewMa 4.0 - Motor de precios, paso 2: total justo (mu).

Idea: el total real de un partido se modela con una distribucion Normal
(la "campana") centrada en mu, con ancho sigma. Pinnacle nos da una linea y su
probabilidad justa de over (ya sin comision); buscamos el mu que reproduce
exactamente esa probabilidad.

Lineas .5 y lineas enteras:
- Los puntos son numeros enteros, asi que "over 224.5" = total de 225 o mas.
- En una linea entera (ej. 223.0) puede haber EMPATE: si el total es 223 te
  devuelven el dinero. Over gana con 224+, under con 222-.
- Correccion de continuidad: como la Normal es continua y los puntos enteros,
  "225 o mas" se aproxima como "mas de 224.5". Asi:
      P(over L)  = 1 - Phi((piso(L) + 0.5 - mu) / sigma)
      P(under L) = Phi((techo(L) - 0.5 - mu) / sigma)
  En una linea .5 ambas fronteras coinciden en L y el empate vale 0.
- Al quitar la comision a una linea entera, la probabilidad justa sale
  "sin contar empates": p_over / (p_over + p_under). Por eso mu se despeja
  igualando esa proporcion, no p_over sola.
"""

import math
import sys
from pathlib import Path

from scipy.optimize import brentq
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.pricing.devig import remove_vig  # noqa: E402


def outcome_probabilities(line: float, mu: float, sigma: float) -> tuple[float, float, float]:
    """
    Probabilidades de over, under y empate para una linea, segun la Normal(mu, sigma).

    Ejemplo (.5): linea 224.5, mu 224.5, sigma 18 -> (0.5, 0.5, 0.0)
    Ejemplo (entera): linea 223, mu 223, sigma 18 -> (0.489, 0.489, 0.022)
    """
    if sigma <= 0:
        raise ValueError("sigma debe ser positiva")
    over = 1.0 - norm.cdf((math.floor(line) + 0.5 - mu) / sigma)
    under = norm.cdf((math.ceil(line) - 0.5 - mu) / sigma)
    push = max(0.0, 1.0 - over - under)
    return over, under, push


def fair_total(line: float, p_over_fair: float, sigma: float) -> float:
    """
    Total justo mu: el centro de la Normal que reproduce la probabilidad justa
    del over de Pinnacle (sin comision y sin contar empates) en su linea.

    Ejemplo: linea 224.5 con p_over justa 0.4922 y sigma 18 -> mu = 224.15
    (el mercado espera un poco menos que la linea, por eso el over vale < 50%).
    """
    if not 0.0 < p_over_fair < 1.0:
        raise ValueError(f"p_over_fair debe estar entre 0 y 1; se recibio {p_over_fair}")

    def diferencia(mu: float) -> float:
        over, under, _ = outcome_probabilities(line, mu, sigma)
        return over / (over + under) - p_over_fair

    # La proporcion sube cuando sube mu, asi que hay una sola solucion; se busca
    # entre linea - 6 sigmas y linea + 6 sigmas (cubre cualquier cuota razonable).
    return brentq(diferencia, line - 6 * sigma, line + 6 * sigma, xtol=1e-9)


def fair_total_from_odds(line: float, over_odds: float, under_odds: float, sigma: float) -> float:
    """
    Atajo: quita la comision a las cuotas de Pinnacle y calcula mu.

    Ejemplo: 224.5 a 1.95 / 1.89, sigma 18 -> mu = 224.15
    """
    p_over_fair, _ = remove_vig(over_odds, under_odds)
    return fair_total(line, p_over_fair, sigma)


# --------------------------- comprobaciones ----------------------------------
if __name__ == "__main__":
    s = 18.0

    # 1) Linea .5 con cuotas iguales: mu es la linea misma
    assert abs(fair_total(224.5, 0.5, s) - 224.5) < 1e-6

    # 2) Linea .5: coincide con la formula cerrada mu = L + sigma * Phi^-1(p_over)
    p_over, _ = remove_vig(1.95, 1.89)
    mu = fair_total_from_odds(224.5, 1.95, 1.89, s)
    cerrada = 224.5 + s * norm.ppf(p_over)
    assert abs(mu - cerrada) < 1e-6, (mu, cerrada)
    assert abs(mu - 224.15) < 0.01, mu
    print(f"224.5 a 1.95/1.89 -> p_over justa {p_over:.4f}, mu = {mu:.2f}")

    # 3) Linea entera con cuotas iguales: mu es la linea, y el empate ~2.2%
    assert abs(fair_total(223.0, 0.5, s) - 223.0) < 1e-6
    o, u, e = outcome_probabilities(223.0, 223.0, s)
    assert abs(e - 0.0222) < 0.0005 and abs(o - u) < 1e-12
    print(f"223.0 con mu 223: over {o:.3f}, under {u:.3f}, empate {e:.3f}")

    # 4) Linea entera con cuotas reales de la primera captura (Suns-Thunder, Pinnacle)
    mu_e = fair_total_from_odds(223.0, 2.00, 1.89, s)
    o, u, e = outcome_probabilities(223.0, mu_e, s)
    assert abs(o / (o + u) - remove_vig(2.00, 1.89)[0]) < 1e-9
    assert mu_e < 223.0  # over paga mas -> el mercado espera menos puntos
    print(f"223.0 a 2.00/1.89 -> mu = {mu_e:.2f} (over {o:.3f}, under {u:.3f}, empate {e:.3f})")

    # 5) Mas probabilidad de over -> mu mas alto
    assert fair_total(220.5, 0.55, s) > fair_total(220.5, 0.50, s)

    print("\nTodas las comprobaciones pasaron.")
