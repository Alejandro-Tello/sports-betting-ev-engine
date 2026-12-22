@echo off
REM MeewMa 4.0 - abre la app con doble clic. No sube ni baja datos.
cd /d "%~dp0"
title MeewMa
if not exist ".venv\Scripts\activate.bat" (
    echo No encuentro el entorno .venv en esta carpeta.
    echo Crealo con:  uv venv   y luego:  uv pip install -r requirements.txt
    pause
    exit /b 1
)
call ".venv\Scripts\activate.bat"
streamlit run app\streamlit_app.py
pause
