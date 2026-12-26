@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv" (
    echo Creating virtual environment...
    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
)

start "" http://localhost:8088
.venv\Scripts\python.exe roku_caster.py %*
