"""
Vista: registrar una apuesta hecha en Draftea (paso 2 de la app).

Usa las funciones de src/bets/journal.py, las mismas de la terminal:
- reference_line_at + price_snapshot: vista previa del EV ANTES de guardar.
- record_bet: guarda en data/bitacora.db con la foto del precio y aplica las reglas
  (nada despues del inicio, una apuesta por partido, avisos de EV < 1% o >= 15%).
- suggested_stake (src/bets/kelly.py): monto sugerido con 1/4 de Kelly y tope de 2% del bankroll.

Concepto - vista previa del EV: con la ultima linea de Pinnacle se calcula la
probabilidad de ganar y el EV de la apuesta que vas a anotar.
Ej.: p_gana 0.55 a cuota 1.90 -> EV = 0.55 x 1.90 - 1 = +4.5% (pasa el 1%).
"""

from datetime import datetime, timezone

import streamlit as st

from common import connect_bets, connect_snapshots
from src.bets.journal import (EV_SOSPECHOSO, list_bets, price_snapshot, record_bet,
                              reference_line_at, to_utc_text)
from src.bets.kelly import load_bankroll, save_bankroll, suggested_stake
from src.pricing.config import get_sigma
from src.pricing.daily_table import CDMX, games_of_day, parse_utc
from src.pricing.min_odds import MARGEN_EV


def hora_cdmx(texto_utc: str) -> str:
    """'2026-12-21T01:10:00Z' -> '7:10 pm'."""
    return parse_utc(texto_utc).astimezone(CDMX).strftime("%I:%M %p").lstrip("0").lower()


def nombre_partido(g) -> str:
    """Fila de games_of_day -> 'Hawks @ Nuggets · 7:10 pm'."""
    return f"{g['away']} @ {g['home']} · {hora_cdmx(g['commence_time'])}"


def mostrar_vista_previa(foto: dict, odds: float) -> None:
    """Tarjetas con mu, p de ganar, cuota justa y EV, con color segun el EV."""
    if foto["ev"] is None:
        st.warning("No hay línea de Pinnacle antes de ahora: la apuesta se guardaría sin foto del precio.")
        return
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total justo μ", f"{foto['mu']:.1f}",
              help=f"Pinnacle {foto['ref_line']:.1f}, captura {hora_cdmx(foto['ref_captured_at'])}")
    c2.metric("P(ganar)", f"{foto['p_win']:.1%}",
              help=f"P(empate) {foto['p_push']:.1%}" if foto["p_push"] else None)
    c3.metric("Cuota justa", f"{foto['fair_odds']:.3f}")
    c4.metric("EV", f"{foto['ev']:+.1%}")
    if foto["ev"] >= EV_SOSPECHOSO:
        st.warning(f"EV {foto['ev']:+.1%} es sospechosamente alto: revisa la línea, la cuota y la hora de la captura.")
    elif foto["ev"] >= MARGEN_EV:
        st.success(f"EV {foto['ev']:+.1%} pasa el mínimo de {MARGEN_EV:.0%}: Draftea paga {odds:.2f} y la justa es {foto['fair_odds']:.3f}.")
    else:
        st.error(f"EV {foto['ev']:+.1%} es menor que el {MARGEN_EV:.0%} mínimo. Según MeewMa, esta apuesta no conviene.")


def mostrar_monto_sugerido(foto: dict, odds: float, bankroll: float | None, monto: float | None) -> None:
    """
    Monto sugerido por Kelly y aviso si el monto escrito es mayor.

    Ej.: bankroll $1,000, EV +3.9% a cuota 1.91 -> sugiere $10.
    """
    if foto["ev"] is None:
        return
    if bankroll is None:
        st.info("Escribe tu bankroll (el dinero que separaste para apostar) para ver el monto sugerido.")
        return
    s = suggested_stake(bankroll, foto["p_win"], odds, foto["p_push"])
    if s["motivo"] == "ev_bajo":
        st.info("Monto sugerido: **\\$0**. La ventaja no llega al mínimo; si quieres seguirla, anótala en papel.")
        return
    detalle = "tope de 2% por apuesta" if s["motivo"] == "tope" else "¼ de Kelly"
    st.info(f"Monto sugerido: **\\${s['monto']:,.0f}** ({s['fraccion']:.2%} de tu bankroll, {detalle}).")
    if monto is not None and monto > s["monto"]:
        st.warning(f"Escribiste \\${monto:,.0f}, más que lo sugerido.")


# ------------------------------- pagina --------------------------------------
st.header("Registrar apuesta")
st.caption("Anota aquí solo las apuestas que ya hiciste en Draftea (papel o real).")

snap = connect_snapshots()
bets = connect_bets()
ahora = datetime.now(timezone.utc)

c1, c2 = st.columns([1, 3])
liga = c1.selectbox("Liga", ["nba", "wnba"], format_func=str.upper)
hoy = ahora.astimezone(CDMX).date()
pendientes = [g for g in games_of_day(snap, liga, hoy) if g["commence_time"] > to_utc_text(ahora)]
if not pendientes:
    st.info("No hay partidos de hoy que aún no empiecen. Si debería haberlos, haz `git pull`.")
    st.stop()
# Streamlit necesita opciones simples: se elige el numero de partido y se muestra su nombre
i = c2.selectbox("Partido (solo los que no han empezado)", range(len(pendientes)),
                 format_func=lambda k: nombre_partido(pendientes[k]))
juego = pendientes[i]

c1, c2, c3, c4 = st.columns(4)
lado = c1.radio("Lado", ["over", "under"], horizontal=True, format_func=str.upper)
linea = c2.number_input("Línea de Draftea", value=None, step=0.5, format="%.1f", placeholder="ej. 224.5")
cuota = c3.number_input("Cuota decimal", value=None, min_value=1.01, step=0.01, format="%.2f",
                        placeholder="ej. 1.91")
monto = c4.number_input("Monto ($)", value=None, min_value=1.0, step=50.0, format="%.0f",
                        placeholder="ej. 100")

c1, c2, c3 = st.columns([1, 1, 2])
tipo = c1.radio("Tipo", ["papel", "real"], horizontal=True,
                format_func=lambda t: "Papel" if t == "papel" else "Dinero real")
guardado = load_bankroll(tipo)
bankroll = c2.number_input("Tu bankroll ($)", value=guardado, min_value=1.0, step=100.0, format="%.0f",
                           placeholder="ej. 1000", key=f"bankroll_{tipo}",
                           help="El dinero que separaste solo para apostar. Papel y real van aparte. "
                                "Actualízalo cuando cambie. Se guarda solo en esta computadora.")
if bankroll is not None and bankroll != guardado:
    save_bankroll(tipo, bankroll)
nota = c3.text_input("Nota (opcional)", placeholder="ej. línea movida, revisé 3 líneas")

if linea is None or cuota is None:
    st.info("Escribe la línea y la cuota para ver el EV.")
    st.stop()

st.subheader("Vista previa")
foto = price_snapshot(reference_line_at(snap, liga, juego["game_id"], to_utc_text(ahora)),
                      linea, lado, cuota, get_sigma(liga))
mostrar_vista_previa(foto, cuota)
mostrar_monto_sugerido(foto, cuota, bankroll, monto)

segunda = st.checkbox("Permitir una segunda apuesta de este partido",
                      help="Por regla es una por partido: las líneas de un mismo partido se mueven juntas.")
confirmo_real = True
if tipo == "real":
    confirmo_real = st.checkbox("Confirmo que esta apuesta es con **dinero real**")

if st.button("Guardar apuesta", type="primary", disabled=monto is None or not confirmo_real):
    try:
        bet_id, foto, avisos = record_bet(
            bets, snap, league=liga, game=juego, line=linea, side=lado, odds=cuota,
            stake=monto, is_paper=tipo == "papel", notes=nota or None, permitir_segunda=segunda)
    except ValueError as error:
        st.error(f"No se registró: {error}")
    else:
        st.success(f"Apuesta #{bet_id} guardada: {juego['away']} @ {juego['home']}, "
                   f"{lado} {linea:.1f} a {cuota:.2f} por ${monto:,.0f} ({tipo}).")
        for aviso in avisos:
            st.warning(aviso)

st.subheader("Últimas apuestas")
ultimas = list_bets(bets).head(5)
if ultimas.empty:
    st.caption("La bitácora está vacía.")
else:
    st.dataframe(
        ultimas.assign(
            fecha=ultimas["placed_at"].map(lambda s: parse_utc(s).astimezone(CDMX).strftime("%d-%m %H:%M")),
            partido=ultimas["away"] + " @ " + ultimas["home"],
            tipo=ultimas["is_paper"].map({1: "papel", 0: "REAL"}),
            notes=ultimas["notes"].fillna(""),
        )[["bet_id", "fecha", "partido", "side", "line", "odds", "stake", "tipo", "ev", "notes"]],
        hide_index=True, use_container_width=True,
        column_config={
            "bet_id": "#", "side": "lado", "line": st.column_config.NumberColumn("línea", format="%.1f"),
            "odds": st.column_config.NumberColumn("cuota", format="%.2f"),
            "stake": st.column_config.NumberColumn("monto", format="$%.0f"),
            "ev": st.column_config.NumberColumn("EV", format="percent"), "notes": "nota",
        },
    )
