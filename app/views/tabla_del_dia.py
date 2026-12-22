"""
Vista: tabla de cuotas minimas del dia (paso 1 de la app).

Usa las mismas funciones que `python src/pricing/daily_table.py`:
games_of_day -> game_pricing (mu, linea de Pinnacle, tabla), side_to_check
(que lado revisar) y line_prices (cuota minima de la linea que escribes). Aqui solo se dibuja; no se calcula nada nuevo.

Flujo con Draftea: escribe la linea central que ves en Draftea en la casilla del
partido. La app dice que lado revisar y la cuota minima de esa linea (EV >= 1%), y
resalta las cuotas minimas de ese lado. No hay distancia minima: decide la cuota.
Ej.: mu 224.6, Draftea 220.5 -> revisa OVER: en 220.5 necesitas cuota >= 1.72.

Si ademas escribes la cuota, arriba aparece "Mejor oportunidad del dia": los partidos
ordenados por EV con el monto de Kelly (evaluate_offer y rank_offers, src/bets/opportunities.py).
"""

import math
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from common import connect_snapshots
from src.bets.kelly import load_bankroll
from src.bets.opportunities import evaluate_offer, rank_offers
from src.pricing.config import get_sigma
from src.pricing.daily_table import CDMX, game_pricing, games_of_day
from src.pricing.min_odds import MARGEN_EV, line_prices, side_to_check

VERDE = "background-color: rgba(46, 160, 67, 0.18); font-weight: 600"  # lado a revisar


def hora_cdmx(momento: datetime) -> str:
    """datetime UTC -> '6:10 pm' en hora CDMX."""
    return momento.astimezone(CDMX).strftime("%I:%M %p").lstrip("0").lower()


def tabla_para_mostrar(tabla: pd.DataFrame, mu: float, lado: str | None):
    """
    Tabla de min_odds_table con nombres en espanol y color:
    verde = el lado a revisar, solo en las lineas
    de ese lado de mu (OVER: lineas debajo de mu; UNDER: lineas arriba).
    Ej.: mu 224.6 y lado over -> verde en 219.5, 220.5 y 221.5, no en 227.5.
    """
    vista = pd.DataFrame({
        "Línea": tabla["linea"],
        "P(over)": tabla["p_over"],
        "Cuota mín. over": tabla["min_over"],
        "P(under)": tabla["p_under"],
        "Cuota mín. under": tabla["min_under"],
    })
    columnas_lado = {"over": ["P(over)", "Cuota mín. over"],
                     "under": ["P(under)", "Cuota mín. under"]}.get(lado, [])

    def colorear(fila):
        estilos = []
        for col in vista.columns:
            if col in columnas_lado and (fila["Línea"] < mu) == (lado == "over"):
                estilos.append(VERDE)
            else:
                estilos.append("")
        return estilos

    return (vista.style.apply(colorear, axis=1)
            .format({"Línea": "{:.1f}", "P(over)": "{:.1%}", "P(under)": "{:.1%}",
                     "Cuota mín. over": "{:.3f}", "Cuota mín. under": "{:.3f}"}))


VEREDICTOS = {"apostar": "✅ Apostar", "revisar": "⚠️ Revisar antes", "papel": "📝 Solo papel"}


def mostrar_mejores(ofertas: list[dict]) -> None:
    """
    Resumen del dia: la mejor oferta y la lista ordenada por EV.

    Ej.: Raptors @ Wizards, OVER 219.5 a 1.91, EV +4.4%, monto $12.
    """
    st.subheader("Mejor oportunidad del día")
    if not ofertas:
        st.caption("Escribe la línea y la cuota de Draftea en uno o más partidos para compararlos.")
        return
    tipo = st.radio("Bankroll para el monto", ["papel", "real"], horizontal=True,
                    format_func=lambda t: "Papel" if t == "papel" else "Dinero real")
    bankroll = load_bankroll(tipo)
    lista = rank_offers(ofertas, bankroll)
    m = lista[0]
    apuesta = f"**{m['partido']}, {m['lado'].upper()} {m['linea']:.1f}** a {m['cuota']:.2f} (EV {m['ev']:+.1%})"
    if m["veredicto"] == "apostar":
        st.success(f"{apuesta}: pasa el mínimo de {MARGEN_EV:.0%}.")
    elif m["veredicto"] == "revisar":
        st.warning(f"{apuesta}: revísala antes de apostar. El EV es demasiado alto o la línea de Pinnacle "
                   "es vieja, y puede ser un error.")
    else:
        st.info(f"{apuesta}: es la mejor de las que escribiste, pero no llega al mínimo de {MARGEN_EV:.0%}. "
                "No apuestes dinero; si quieres seguirla, anótala en papel.")
    st.dataframe(pd.DataFrame({
        "Partido": [o["partido"] for o in lista],
        "Apuesta": [f"{o['lado'].upper()} {o['linea']:.1f}" for o in lista],
        "Cuota": [f"{o['cuota']:.2f}" for o in lista],
        "EV": [f"{o['ev']:+.1%}" for o in lista],
        "Monto sugerido": ["-" if o["monto"] is None else f"${o['monto']:,}" for o in lista],
        "Qué hacer": [VEREDICTOS[o["veredicto"]] for o in lista],
    }), hide_index=True, use_container_width=True)
    if bankroll is None:
        st.caption("Para ver el monto, escribe tu bankroll en Registrar apuesta.")


def mostrar_partido(d: dict, clave: str, sigma: float) -> dict | None:
    """
    Tarjeta de un partido: encabezado, mu, avisos, casillas de Draftea y tabla.

    Regresa la oferta evaluada (evaluate_offer) si hay linea y cuota y el partido no ha empezado.
    """
    with st.container(border=True):
        titulo = f"**{d['away']} @ {d['home']}** · {hora_cdmx(d['inicio'])}"
        if d["ya_empezo"]:
            titulo += " · ya empezó"
        st.markdown(titulo)

        ref, mu = d["ref"], d["mu"]
        if ref is None:
            st.error("Sin línea de Pinnacle antes del inicio: no hay precio justo, no apostar.")
            return None

        c1, c2, c3 = st.columns(3)
        c1.metric("Total justo μ", f"{mu:.1f}")
        c2.metric("Pinnacle", f"{ref['line']:.1f}",
                  help=f"Over {ref['over_odds']:.2f} / Under {ref['under_odds']:.2f}")
        c3.metric("Captura", hora_cdmx(d["capturada"]), help=f"Tipo: {ref['snapshot_type']}")
        if d["linea_vieja"]:
            st.warning(f"La línea tiene {d['edad_h']:.0f} h. Corre una captura pre_apuesta "
                       "(Run workflow) antes de apostar.")
        if d["apoyo"]:
            st.caption("Apoyo: " + ", ".join(f"{casa} {linea:.1f} (μ {m:.1f})"
                                             for casa, linea, m in d["apoyo"]))

        c1, c2 = st.columns(2)
        draftea = c1.number_input("Línea de Draftea", value=None, step=0.5,
                                  format="%.1f", key=f"draftea_{clave}",
                                  placeholder=f"ej. {round(mu) - 0.5:.1f}")
        cuota = c2.number_input("Cuota de Draftea", value=None, min_value=1.01, step=0.01,
                                format="%.2f", key=f"cuota_{clave}", placeholder="ej. 1.87",
                                help="La cuota del lado que te indica la app (OVER o UNDER) en esa línea.")
        lado = oferta = None
        if draftea is not None:
            lado = side_to_check(draftea, mu)
            if lado is None:
                st.info(f"{draftea:.1f} es igual a μ: ningún lado tiene ventaja.")
            else:
                minima = line_prices(draftea, mu, sigma)[f"min_{lado}"]
                # se redondea hacia arriba: a la cuota mostrada el EV nunca queda debajo del minimo
                st.success(f"Revisa **{lado.upper()} {draftea:.1f}**: apuesta solo si Draftea paga "
                           f"**{math.ceil(round(minima * 100, 6)) / 100:.2f} o más**. En otras líneas, usa la cuota "
                           "mínima de la tabla.")
                if cuota is not None and not d["ya_empezo"]:
                    oferta = evaluate_offer(f"{d['away']} @ {d['home']}", draftea, cuota, mu, sigma,
                                            d["linea_vieja"])
                    st.markdown(f"**{lado.upper()} {draftea:.1f} a {cuota:.2f}:** EV {oferta['ev']:+.1%} · "
                                f"{VEREDICTOS[oferta['veredicto']]}")
        else:
            st.caption(f"Si Draftea está debajo de {mu:.1f}, revisa OVER; si está arriba, UNDER.")

        alto = 35 * (len(d["tabla"]) + 1) + 3  # toda la tabla a la vista, sin barra de desplazamiento
        st.dataframe(tabla_para_mostrar(d["tabla"], mu, lado), hide_index=True,
                     use_container_width=True, height=alto)
    return oferta


# ------------------------------- pagina --------------------------------------
st.header("Tabla del día")
hoy = datetime.now(timezone.utc).astimezone(CDMX).date()
c1, c2, c3, c4 = st.columns([2, 1, 1, 2])
dia = c1.date_input("Fecha (hora CDMX)", value=hoy, format="DD/MM/YYYY")
liga = c2.selectbox("Liga", ["nba", "wnba"], format_func=str.upper)
ancho = c3.number_input("Puntos ± μ", min_value=2, max_value=12, value=6,
                        help="Cuántos puntos arriba y abajo de μ muestra la tabla.")
ocultar = c4.toggle("Ocultar partidos ya empezados", value=True)

conn = connect_snapshots()
sigma = get_sigma(liga)
ahora = datetime.now(timezone.utc)
juegos = [game_pricing(conn, liga, g, sigma, ancho, ahora) for g in games_of_day(conn, liga, dia)]
empezados = sum(d["ya_empezo"] for d in juegos)
visibles = [d for d in juegos if not (ocultar and d["ya_empezo"])]

st.caption(f"{len(juegos)} partido(s) · σ {sigma:g} · EV mínimo {MARGEN_EV:.0%}"
           + (f" · {empezados} ya empezado(s), ocultos" if ocultar and empezados else ""))
if not juegos:
    st.info("No hay partidos capturados para ese día en data/meewma.db. ¿Ya hiciste `git pull`?")
# El resumen va arriba, pero se llena al final: necesita lo que escribas en las tarjetas de abajo
resumen = st.container()
ofertas = [mostrar_partido(d, f"{liga}_{d['game_id']}", sigma) for d in visibles]
if any(not d["ya_empezo"] for d in visibles):
    with resumen:
        mostrar_mejores([o for o in ofertas if o is not None])
