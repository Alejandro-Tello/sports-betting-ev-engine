"""
MeewMa 4.0 - Kelly fraccionado: cuanto apostar segun la ventaja (EV).

Conceptos:
- Bankroll: el dinero que separaste solo para apostar. Ej.: $1,000.
- Kelly: la fraccion del bankroll que lo hace crecer mas rapido a la larga.
  En una linea .5 es EV / (cuota - 1). Ej.: EV +3.9% a cuota 1.91 -> 0.039 / 0.91 = 4.3%.
- Kelly fraccionado: se usa solo 1/4 de esa fraccion, porque nuestra probabilidad
  puede tener error y Kelly completo tiene bajones muy grandes. Ej.: 4.3% -> 1.1%.
- Tope: nunca mas de 2% del bankroll en una apuesta, aunque Kelly pida mas.

Con EV <= 0 Kelly es 0: apostar menos no arregla una apuesta mala, solo hace que
pierdas mas lento. Entre 0% y el EV minimo (MARGEN_EV) tambien se sugiere $0.

Uso:
    python src/bets/kelly.py     # comprobaciones
"""

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.pricing.min_odds import MARGEN_EV, expected_value  # noqa: E402
from src.storage.db import DB_PATH  # noqa: E402

FRACCION_KELLY = 0.25   # 1/4 de Kelly
TOPE_POR_APUESTA = 0.02  # maximo 2% del bankroll por apuesta
# El bankroll se guarda solo en esta PC: data/ esta en .gitignore, asi que no se sube a GitHub.
BANKROLL_PATH = DB_PATH.parent / "bankroll.json"


def kelly_fraction(p_win: float, odds: float, p_push: float = 0.0) -> float:
    """
    Fraccion de Kelly completa (0 si el EV no es positivo).

    Formula: EV / ((cuota - 1) x (1 - p_empate)). El empate cuenta porque ahi te
    devuelven el dinero: solo se arriesga cuando no hay empate.
    Ejemplo: p_win 0.55 a cuota 1.90 -> 0.045 / 0.90 = 0.05 (5% del bankroll).
    """
    if odds <= 1:
        raise ValueError(f"la cuota decimal debe ser mayor que 1; se recibio {odds}")
    ev = expected_value(p_win, odds, p_push)
    if ev <= 0:
        return 0.0
    return ev / ((odds - 1) * (1 - p_push))


def suggested_stake(bankroll: float, p_win: float, odds: float, p_push: float = 0.0) -> dict:
    """
    Monto sugerido en pesos enteros (hacia abajo), con 1/4 de Kelly y tope de 2%.

    Regresa {'monto', 'fraccion', 'motivo'}; motivo: 'ok', 'tope' o 'ev_bajo' (monto 0).
    Ejemplo: bankroll 1000, p_win 0.544, cuota 1.91 -> EV +3.9%, fraccion 1.07%, monto $10.
    """
    if bankroll < 0:
        raise ValueError(f"el bankroll no puede ser negativo; se recibio {bankroll}")
    # 1e-9: a la cuota minima exacta el redondeo de la computadora no debe tirar la apuesta
    if expected_value(p_win, odds, p_push) < MARGEN_EV - 1e-9:
        return {"monto": 0, "fraccion": 0.0, "motivo": "ev_bajo"}
    fraccion = FRACCION_KELLY * kelly_fraction(p_win, odds, p_push)
    motivo = "ok"
    if fraccion > TOPE_POR_APUESTA:
        fraccion, motivo = TOPE_POR_APUESTA, "tope"
    return {"monto": math.floor(bankroll * fraccion + 1e-9), "fraccion": fraccion, "motivo": motivo}


def load_bankroll(tipo: str, path: Path = BANKROLL_PATH) -> float | None:
    """
    Bankroll guardado para 'papel' o 'real' (cada uno aparte); None si no hay o no se puede leer.

    Ejemplo: load_bankroll('papel') -> 1000.0
    """
    try:
        valor = float(json.loads(Path(path).read_text(encoding="utf-8"))[tipo])
    except (FileNotFoundError, KeyError, TypeError, ValueError):
        return None
    return valor if valor > 0 else None


def save_bankroll(tipo: str, valor: float, path: Path = BANKROLL_PATH) -> None:
    """Guarda el bankroll de un tipo sin tocar el otro. Ejemplo: save_bankroll('papel', 1000)."""
    datos = {t: v for t in ("papel", "real") if (v := load_bankroll(t, path)) is not None}
    datos[tipo] = valor
    Path(path).write_text(json.dumps(datos), encoding="utf-8")


# --------------------------- comprobaciones ----------------------------------
if __name__ == "__main__":
    import tempfile

    from src.pricing.min_odds import min_odds

    # 1) Kelly del docstring y sin ventaja -> 0
    assert abs(kelly_fraction(0.55, 1.90) - 0.05) < 1e-12
    assert kelly_fraction(0.50, 1.91) == 0.0

    # 2) Es de verdad el optimo: maximiza el crecimiento promedio (con y sin empate)
    def crecimiento(f, p, o, e):
        return p * math.log(1 + f * (o - 1)) + (1 - p - e) * math.log(1 - f)

    for p, o, e in [(0.55, 1.90, 0.0), (0.53, 1.95, 0.022)]:
        k = kelly_fraction(p, o, e)
        assert crecimiento(k, p, o, e) > max(crecimiento(k + d, p, o, e) for d in (-0.002, 0.002))

    # 3) Monto sugerido: ejemplo, EV bajo, EV negativo y tope
    r = suggested_stake(1000, 0.544, 1.91)
    assert r["monto"] == 10 and r["motivo"] == "ok", r
    print(f"$1,000, p 0.544 a 1.91 -> {r['fraccion']:.2%} = ${r['monto']}")
    assert suggested_stake(1000, 0.526, 1.91)["motivo"] == "ev_bajo"  # EV +0.5%
    assert suggested_stake(1000, 0.50, 1.91)["monto"] == 0            # EV negativo
    assert suggested_stake(1000, 0.60, 1.91) == {"monto": 20, "fraccion": 0.02, "motivo": "tope"}

    # 4) A la cuota minima exacta (EV = MARGEN_EV) si sugiere apostar
    assert suggested_stake(10000, 0.55, min_odds(0.55))["monto"] > 0

    # 5) Bankroll: papel y real separados; archivo inexistente o danado -> None
    with tempfile.TemporaryDirectory() as tmp:
        ruta = Path(tmp) / "bankroll.json"
        assert load_bankroll("papel", ruta) is None
        save_bankroll("papel", 1000, ruta)
        save_bankroll("real", 500, ruta)
        assert (load_bankroll("papel", ruta), load_bankroll("real", ruta)) == (1000, 500)
        ruta.write_text("{roto")
        assert load_bankroll("papel", ruta) is None

    print("\nTodas las comprobaciones pasaron.")
