"""
MeewMa 4.0 - Motor de precios, paso 1: quitar la comision (de-vig).

Convierte las cuotas de un mercado over/under en probabilidades "justas",
es decir, sin el margen que cobra la casa de apuestas.

Metodo: multiplicativo (proporcional). Cada probabilidad implicita se divide
entre la suma de ambas, para que juntas sumen exactamente 100%.
"""


def implied_probability(decimal_odds: float) -> float:
    """
    Probabilidad implicita de una cuota decimal: 1 / cuota.
    Incluye la comision de la casa, asi que NO es la probabilidad real.

    Ejemplo: cuota 1.95 -> 0.5128 (51.28%)
    """
    if decimal_odds <= 1.0:
        raise ValueError(f"Una cuota decimal debe ser mayor a 1.0; se recibio {decimal_odds}")
    return 1.0 / decimal_odds


def overround(over_odds: float, under_odds: float) -> float:
    """
    Suma de las dos probabilidades implicitas.
    El exceso sobre 1.0 es el margen de la casa.

    Ejemplo: 1.95 / 1.89 -> 1.0419 (margen de 4.19%)
    """
    return implied_probability(over_odds) + implied_probability(under_odds)


def remove_vig(over_odds: float, under_odds: float) -> tuple[float, float]:
    """
    Probabilidades justas del over y del under (suman exactamente 1.0).

    Ejemplo: 1.95 / 1.89 -> (0.4922, 0.5078)
    """
    total = overround(over_odds, under_odds)
    p_over = implied_probability(over_odds) / total
    p_under = implied_probability(under_odds) / total
    return p_over, p_under


# --------------------------- prueba rapida ----------------------------------
if __name__ == "__main__":
    over, under = 1.95, 1.89
    p_over, p_under = remove_vig(over, under)

    print(f"Cuotas Pinnacle: over {over} / under {under}")
    print(f"Probabilidad implicita over:  {implied_probability(over):.2%}")
    print(f"Probabilidad implicita under: {implied_probability(under):.2%}")
    print(f"Suma (overround): {overround(over, under):.2%}  -> margen {overround(over, under) - 1:.2%}")
    print(f"Probabilidad justa over:  {p_over:.2%}")
    print(f"Probabilidad justa under: {p_under:.2%}")

    # Comprobaciones: si algo sale mal, el programa se detiene con un mensaje
    assert abs((p_over + p_under) - 1.0) < 1e-12, "Las probabilidades justas deben sumar 100%"
    assert abs(p_over - 0.4922) < 0.0001, "El over justo deberia ser 49.22%"
    p_a, p_b = remove_vig(1.90, 1.90)
    assert abs(p_a - 0.5) < 1e-12, "Cuotas iguales deben dar 50% / 50%"
    print("\nTodas las comprobaciones pasaron.")
