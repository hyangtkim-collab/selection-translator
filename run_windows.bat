@echo off
cd /d "%~dp0"
python -m pip install -q -r requirements.txt
start "" pythonw translator_app.py
