"""
MeewMa 4.0 - Parametros por liga, en un solo lugar.

sigma: desviacion tipica del error (total real - linea de cierre), en puntos.
NBA = 18 es un supuesto inicial; se reemplaza cuando se mida con datos propios.
WNBA = None hasta medirla (no usar el valor de la NBA en la WNBA).
"""

LEAGUE_CONFIG = {
    "nba": {"minutos": 48, "sigma": 18.0},
    "wnba": {"minutos": 40, "sigma": None},
}


def get_sigma(league: str) -> float:
    """
    Sigma de una liga. Falla con un mensaje claro si aun no se ha definido.

    Ejemplo: get_sigma("nba") -> 18.0
    """
    sigma = LEAGUE_CONFIG[league]["sigma"]
    if sigma is None:
        raise ValueError(f"Sigma de {league} aun no esta definida en LEAGUE_CONFIG.")
    return sigma
