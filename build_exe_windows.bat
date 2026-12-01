@echo off
cd /d "%~dp0"
python -m pip install -q -r requirements.txt pyinstaller
pyinstaller --noconsole --onefile --name DragTranslator translator_app.py
echo.
echo Done: dist\DragTranslator.exe
pause
