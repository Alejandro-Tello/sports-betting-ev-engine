# MeewMa 4.0

Sistema de valor esperado positivo (EV+) para **totales over/under de NBA y WNBA**. Toma como referencia el precio de
Pinnacle, le quita la comisión y calcula la cuota mínima a la que conviene apostar en una casa de apuestas recreativa.

*An EV+ pricing tool for NBA/WNBA totals: de-vigs Pinnacle lines, derives a fair total and computes minimum playable odds.*

## Cómo funciona

1. **Captura.** Guarda en SQLite las líneas de totales de The Odds API. Solo agrega filas, nunca sobrescribe.
2. **Precio justo.** Quita la comisión: `p_justa = (1/cuota) / suma(1/cuotas)`.
3. **Total justo (μ).** Lo despeja con una distribución Normal, con corrección de continuidad y empates en líneas enteras.
4. **Cuota mínima.** Pide un EV de al menos 1%. El EV es la ganancia promedio esperada por peso apostado.
5. **Monto.** Usa ¼ de Kelly, con tope de 2% del bankroll.
6. **Validación.** Mide el CLV: compara la cuota obtenida con el precio de cierre de Pinnacle.

La desviación σ = 18 para NBA es un supuesto inicial. Se reemplazará al medirla con datos propios.

## Instalación

```bash
git clone https://github.com/Alejandro-Tello/sports-betting-ev-engine.git
cd sports-betting-ev-engine
uv venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
uv pip install -r requirements.txt
```

Copia `.env.example` como `.env` y escribe tu clave de [The Odds API](https://the-odds-api.com/).

## Uso

```bash
python src/capture/capture_odds.py --league nba --type pre_apuesta   # guarda las líneas actuales
streamlit run app/streamlit_app.py                                   # abre la app
```

La app necesita al menos una captura. Este repositorio no incluye datos, claves ni apuestas.

## Estructura

| Carpeta | Contenido |
|---|---|
| `src/capture`, `src/storage` | Captura de líneas y base SQLite |
| `src/pricing` | Precio justo, total justo y cuotas mínimas |
| `src/bets` | Bitácora, Kelly, liquidación y CLV |
| `src/results` | Marcadores finales con `nba_api` |
| `app` | App web en Streamlit |
| `docs/captura.yml.example` | Ejemplo de captura automática con GitHub Actions |

Los módulos de cálculo traen sus propias comprobaciones. Por ejemplo: `python src/pricing/devig.py`.

## Aviso

Proyecto personal con fines educativos. No es asesoría financiera ni garantiza ganancias. Apostar implica riesgo de
perder dinero.

Copyright (c) 2026 Alejandro. Todos los derechos reservados.
