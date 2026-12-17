@echo off
setlocal
cd /d "%~dp0"

if exist "ITS-IPD-Auto-Submit.exe" (
    start "" "ITS-IPD-Auto-Submit.exe"
    exit /b 0
)

if exist "dist\ITS-IPD-Auto-Submit.exe" (
    start "" "dist\ITS-IPD-Auto-Submit.exe"
    exit /b 0
)

where pythonw >nul 2>&1
if %ERRORLEVEL% equ 0 (
    start "" pythonw gui_app.py
    exit /b 0
)

where py >nul 2>&1
if %ERRORLEVEL% equ 0 (
    start "" py -3 gui_app.py
    exit /b 0
)

where python >nul 2>&1
if %ERRORLEVEL% equ 0 (
    python gui_app.py
    exit /b %ERRORLEVEL%
)

echo [ERROR] Python 3.10+ tidak ditemukan dan ITS-IPD-Auto-Submit.exe belum tersedia.
echo Pasang Python 3.10+ dari https://www.python.org/downloads/ atau jalankan file .exe rilis.
pause
exit /b 1
