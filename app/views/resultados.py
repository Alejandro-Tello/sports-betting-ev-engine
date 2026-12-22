"""
Vista: resultados, ROI y CLV (paso 3 de la app).

Usa las funciones de la terminal, sin calculos nuevos:
- update_results (src/results/final_scores.py): baja marcadores finales con nba_api
  (solo funciona en tu PC, necesita internet) y los guarda en data/bitacora.db.
- settle_bets + summary (src/bets/settle.py): resultado, ganancia, ROI y CLV.
- exclude_tests: las apuestas con "PRUEBA" en la nota se ven en la tabla pero no
  cuentan para ROI ni CLV.

Papel y real se resumen por separado: mezclar ensayos con dinero real esconderia
como le va a cada uno.
"""

import altair as alt
import pandas as pd
import streamlit as st

from common import connect_bets, connect_snapshots
from src.bets.settle import (bankroll_curve, clv_trend, exclude_tests, is_test_bet,
                             settle_bets, summary)
from src.pricing.daily_table import CDMX, parse_utc
from src.results.final_scores import update_results

MINIMO_CONFIABLE = 100  # con menos apuestas, el ROI es casi pura suerte
AZUL = "#257de0"         # serie principal (paleta categorica, posicion 1)
GRIS_REF = "#8a8a8a"     # linea de referencia en cero
TINTA = "#666666"        # texto secundario


def pct(x: float | None, signo: bool = True) -> str:
    """0.045 -> '+4.5%'; None -> '—'."""
    if x is None or pd.isna(x):
        return "—"
    return f"{x:+.1%}" if signo else f"{x:.0%}"


def actualizar_resultados(snap, bets, liga: str) -> None:
    """Boton: llama a nba_api y reporta cuantos marcadores guardo y cuales no emparejo."""
    with st.spinner("Consultando nba_api…"):
        try:
            guardados, sin_pareja = update_results(snap, bets, liga)
        except ImportError:
            st.error("Falta la librería nba_api. Corre `uv pip install -r requirements.txt`.")
            return
        except Exception as error:  # red caida, stats.nba.com lento, etc.
            st.error(f"No se pudo consultar nba_api: {error}")
            return
    st.success(f"Marcadores nuevos guardados: {guardados}.")
    if sin_pareja:
        nombres = ", ".join(f"{p['away']} @ {p['home']}" for p in sin_pareja)
        st.warning(f"Sin pareja en nba_api ({len(sin_pareja)}): {nombres}. "
                   "Puede ser un partido pospuesto o que nba_api aún no lo publica.")


def mostrar_resumen(df: pd.DataFrame, titulo: str) -> None:
    """Fila de tarjetas con conteos, ganancia, ROI y CLV de un tipo (papel o real)."""
    r = summary(df)
    st.markdown(f"**{titulo}** · {r['liquidadas']} de {r['apuestas']} liquidadas "
                f"({r['ganadas']} G, {r['perdidas']} P, {r['empates']} E)")
    c1, c2, c3, c4 = st.columns(4)
    signo = "+" if r["ganancia"] >= 0 else "-"
    c1.metric("Ganancia", f"{signo}${abs(r['ganancia']):,.0f}", help=f"Sobre ${r['monto']:,.0f} apostados")
    c2.metric("ROI", pct(r["roi"]), help="Ganancia ÷ monto apostado. Ej.: +$45 en $1,000 = +4.5%.")
    c3.metric("CLV promedio", pct(r["clv_promedio"]),
              help="EV de tus apuestas medido con la línea de CIERRE de Pinnacle. "
                   "Positivo y constante = le ganas al mercado.")
    c4.metric("Apuestas con CLV > 0", pct(r["clv_positivo"], signo=False))
    if 0 < r["liquidadas"] < MINIMO_CONFIABLE:
        st.caption(f"Con {r['liquidadas']} apuestas el ROI todavía es casi pura suerte; "
                   "fíjate más en el CLV.")


def _fechas(df: pd.DataFrame) -> pd.DataFrame:
    """Agrega 'fecha' (hora CDMX) y 'partido' para el eje x y los tooltips."""
    return df.assign(
        fecha=df["commence_time"].map(lambda s: parse_utc(s).astimezone(CDMX).replace(tzinfo=None)),
        partido=df["away"].str.split().str[-1] + " @ " + df["home"].str.split().str[-1],
        apuesta=df["side"].str.upper() + " " + df["line"].map("{:.1f}".format),
    )


def grafica_bankroll(df: pd.DataFrame) -> alt.Chart | None:
    """
    Linea de ganancia acumulada (bankroll relativo al inicio), una marca por apuesta.

    Ej.: +91, -100, +95 -> la linea pasa por 91, -9 y 86. La linea gris es el punto de partida.
    """
    curva = bankroll_curve(df)
    if curva.empty:
        return None
    datos = _fechas(curva)
    x = alt.X("n:Q", title="Apuesta n.º", axis=alt.Axis(format="d", grid=False, tickMinStep=1))
    origen = pd.DataFrame({"n": [0], "ganancia_acum": [0.0]})  # la curva arranca en $0
    linea = alt.Chart(pd.concat([origen, datos[["n", "ganancia_acum"]]])).mark_line(color=AZUL, strokeWidth=2)
    puntos = alt.Chart(datos).mark_circle(color=AZUL, size=70, opacity=1,
                                          stroke="white", strokeWidth=2)
    y = alt.Y("ganancia_acum:Q", title="Ganancia acumulada ($)",
              axis=alt.Axis(format="$,.0f", gridColor="#ececec", domain=False, tickCount=5))
    tooltip = [alt.Tooltip("bet_id:Q", title="#"), alt.Tooltip("fecha:T", format="%d-%b"),
               alt.Tooltip("partido:N"), alt.Tooltip("apuesta:N"), alt.Tooltip("resultado:N"),
               alt.Tooltip("ganancia:Q", title="ganancia", format="+$,.0f"),
               alt.Tooltip("ganancia_acum:Q", title="acumulada", format="+$,.0f")]
    cero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=GRIS_REF, strokeDash=[4, 4]).encode(y="y:Q")
    return (cero + linea.encode(x=x, y=y) + puntos.encode(x=x, y=y, tooltip=tooltip)) \
        .properties(height=280).configure_view(stroke=None) \
        .configure_axis(labelColor=TINTA, titleColor=TINTA, tickColor="#dddddd", domainColor="#dddddd")


def grafica_clv(df: pd.DataFrame) -> alt.Chart | None:
    """
    Puntos = CLV de cada apuesta; linea = CLV promedio acumulado; gris = cero.

    Si la linea se mantiene arriba de cero conforme hay mas apuestas, le estas ganando al cierre.
    """
    tendencia = clv_trend(df)
    if tendencia.empty:
        return None
    datos = _fechas(tendencia)
    x = alt.X("n:Q", title="Apuesta n.º", axis=alt.Axis(format="d", grid=False, tickMinStep=1))
    eje = alt.Axis(format="+.0%", gridColor="#ececec", domain=False, tickCount=5)
    tooltip = [alt.Tooltip("bet_id:Q", title="#"), alt.Tooltip("fecha:T", format="%d-%b"),
               alt.Tooltip("partido:N"), alt.Tooltip("apuesta:N"),
               alt.Tooltip("odds:Q", title="cuota", format=".2f"),
               alt.Tooltip("close_fair_odds:Q", title="justa al cierre", format=".3f"),
               alt.Tooltip("clv:Q", title="CLV", format="+.1%"),
               alt.Tooltip("clv_prom_acum:Q", title="promedio acumulado", format="+.1%")]
    puntos = alt.Chart(datos).mark_circle(color=AZUL, size=70, opacity=0.45,
                                          stroke="white", strokeWidth=2) \
        .encode(x=x, y=alt.Y("clv:Q", title="CLV", axis=eje), tooltip=tooltip)
    promedio = alt.Chart(datos).mark_line(color=AZUL, strokeWidth=2) \
        .encode(x=x, y="clv_prom_acum:Q", tooltip=tooltip)
    cero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=GRIS_REF, strokeDash=[4, 4]).encode(y="y:Q")
    return (cero + puntos + promedio).properties(height=280).configure_view(stroke=None) \
        .configure_axis(labelColor=TINTA, titleColor=TINTA, tickColor="#dddddd", domainColor="#dddddd")


def tabla_bitacora(df: pd.DataFrame) -> pd.DataFrame:
    """Columnas legibles para la tabla de la bitacora liquidada."""
    return pd.DataFrame({
        "#": df["bet_id"],
        "fecha": df["placed_at"].map(lambda s: parse_utc(s).astimezone(CDMX).strftime("%d-%m %H:%M")),
        "partido": df["away"] + " @ " + df["home"],
        "apuesta": df["side"].str.upper() + " " + df["line"].map("{:.1f}".format),
        "cuota": df["odds"],
        "monto": df["stake"],
        "tipo": df["is_paper"].map({1: "papel", 0: "REAL"})
                + df["notes"].map(lambda n: " · prueba" if is_test_bet(n) else ""),
        "total real": df["total_real"],
        "resultado": df["resultado"],
        "ganancia": df["ganancia"],
        "EV al apostar": df["ev"],
        "cuota justa cierre": df["close_fair_odds"],
        "CLV": df["clv"],
        "nota": df["notes"].fillna(""),
    })


# ------------------------------- pagina --------------------------------------
st.header("Resultados, ROI y CLV")
snap = connect_snapshots()
bets = connect_bets()

c1, c2, c3 = st.columns([1, 2, 2])
liga = c1.selectbox("Liga", ["nba", "wnba"], format_func=str.upper)
c2.write("")  # alinea el boton con los demas controles
if c2.button("Actualizar resultados (nba_api)",
             help="Busca marcadores finales de partidos con más de 4 h de iniciados."):
    actualizar_resultados(snap, bets, liga)
incluir_pruebas = c3.toggle("Contar apuestas de PRUEBA en ROI/CLV", value=False)

df = settle_bets(bets, snap)
if not df.empty:
    df = df[df["league"] == liga].reset_index(drop=True)
if df.empty:
    st.info("Todavía no hay apuestas registradas en esta liga.")
    st.stop()

metricas = df if incluir_pruebas else exclude_tests(df)
fuera = len(df) - len(metricas)
if fuera:
    st.caption(f"{fuera} apuesta(s) de prueba se muestran en la tabla, pero no cuentan en el resumen.")

for valor, titulo in ((1, "Papel"), (0, "Dinero real")):
    parte = metricas[metricas["is_paper"] == valor]
    if not parte.empty:
        with st.container(border=True):
            mostrar_resumen(parte, titulo)

st.subheader("Gráficas")
tipos = [t for t, v in (("papel", 1), ("real", 0)) if (metricas["is_paper"] == v).any()]
if tipos:
    tipo_graf = st.radio("Gráficas de", tipos, horizontal=True,
                         format_func=lambda t: "Papel" if t == "papel" else "Dinero real",
                         help="Papel y real nunca se mezclan en una misma curva.")
    datos_graf = metricas[metricas["is_paper"] == (1 if tipo_graf == "papel" else 0)]
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Bankroll** · ganancia acumulada por apuesta liquidada")
        graf = grafica_bankroll(datos_graf)
        if graf is None:
            st.caption("Aún no hay apuestas liquidadas.")
        else:
            st.altair_chart(graf, use_container_width=True)
    with c2:
        st.markdown("**CLV** · puntos = cada apuesta, línea = promedio acumulado")
        graf = grafica_clv(datos_graf)
        if graf is None:
            st.caption("Aún no hay apuestas con línea de cierre.")
        else:
            st.altair_chart(graf, use_container_width=True)

st.subheader("Bitácora")
filtro = st.radio("Mostrar", ["todas", "papel", "real"], horizontal=True)
vista = df if filtro == "todas" else df[df["is_paper"] == (1 if filtro == "papel" else 0)]
st.dataframe(
    tabla_bitacora(vista), hide_index=True, use_container_width=True,
    column_config={
        "cuota": st.column_config.NumberColumn(format="%.2f"),
        "monto": st.column_config.NumberColumn(format="$%.0f"),
        "total real": st.column_config.NumberColumn(format="%d"),
        "ganancia": st.column_config.NumberColumn(format="$%+.0f"),
        "EV al apostar": st.column_config.NumberColumn(format="percent"),
        "cuota justa cierre": st.column_config.NumberColumn(format="%.3f"),
        "CLV": st.column_config.NumberColumn(format="percent"),
    },
)
