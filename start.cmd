@echo off
cd /d "%~dp0"
if not exist token.txt type nul > token.txt
for %%F in (token.txt) do if %%~zF EQU 0 start "" /wait notepad.exe token.txt
if not exist .venv\Scripts\python.exe python -m venv .venv
if errorlevel 1 goto end
.venv\Scripts\python.exe -c "import aiogram; assert aiogram.__version__=='3.29.0'" 2>nul
if errorlevel 1 (
  .venv\Scripts\python.exe -m pip install -r requirements.txt
  if errorlevel 1 goto end
)
.venv\Scripts\python.exe main.py
:end
pause
