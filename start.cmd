@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import flask, bs4, feedparser, requests, playwright, dotenv, httpx, pypdf, pypdfium2, PIL, win32cred, bibtexparser, rispy" 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -i https://pypi.org/simple -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" serve.py --open
if errorlevel 1 goto failed
exit /b 0
:failed
echo PaperRadar could not start. Check Python 3.10+ and the messages above.
pause
exit /b 1
