@echo off
cd /d "%~dp0"
echo === Transia setup (Windows 11, Python 3.12 64-bit) ===
if exist .venv rmdir /s /q .venv
py -3.12 -m venv .venv || (echo Python 3.12 not found. Install it with: winget install Python.Python.3.12 & pause & exit /b 1)
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt || (echo pip install failed & pause & exit /b 1)
pip install --no-deps rapidocr_onnxruntime==1.4.4 || (echo rapidocr install failed & pause & exit /b 1)
echo.
echo Done. Start the app with "Run Transia.bat".
pause
