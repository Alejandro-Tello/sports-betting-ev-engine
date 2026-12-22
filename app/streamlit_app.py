"""
MeewMa 4.0 - App web (Streamlit). Paso 0: esqueleto con menu de 3 paginas.

Streamlit vuelve a ejecutar este archivo de arriba abajo cada vez que tocas un
control de la pagina. Por eso aqui solo va lo comun (titulo, estado de las
capturas, menu); cada vista vive en app/views/.

Uso (desde la carpeta del repo, con el entorno activado):
    streamlit run app/streamlit_app.py
Se abre http://localhost:8501 en tu navegador. Para verla desde el celular en el
mismo wifi usa la "Network URL" que Streamlit imprime al arrancar.
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import connect_snapshots, describe_capture, last_capture  # noqa: E402

st.set_page_config(page_title="MeewMa", page_icon="🏀", layout="wide")

VISTAS = Path(__file__).resolve().parent / "views"
paginas = [
    st.Page(VISTAS / "tabla_del_dia.py", title="Tabla del día", icon="📋", default=True),
    st.Page(VISTAS / "registrar.py", title="Registrar apuesta", icon="✍️"),
    st.Page(VISTAS / "resultados.py", title="Resultados, ROI y CLV", icon="📈"),
]
navegacion = st.navigation(paginas)

with st.sidebar:
    st.title("MeewMa 4.0")
    try:
        texto, vieja = describe_capture(last_capture(connect_snapshots()))
    except FileNotFoundError as error:
        texto, vieja = str(error), True
    if vieja:
        st.warning(texto + "\n\nHaz `git pull` o revisa el robot de captura.")
    else:
        st.caption(texto)

navegacion.run()
