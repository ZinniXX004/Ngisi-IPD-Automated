@echo off
setlocal
cd /d "%~dp0"

where pyinstaller >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [ERROR] PyInstaller tidak ditemukan di PATH.
    echo Pasang dulu dengan: pip install pyinstaller
    exit /b 1
)

if not exist "certs\SectigoPublicServerAuthenticationCAOVR36.pem" (
    echo [ERROR] Sertifikat certs\SectigoPublicServerAuthenticationCAOVR36.pem tidak ditemukan.
    exit /b 1
)

echo [*] Membangun ITS-IPD-Auto-Submit.exe (hanya kode + sertifikat CA; settings.py/.env TIDAK ikut dibundel)...
pyinstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --windowed ^
    --name "ITS-IPD-Auto-Submit" ^
    --add-data "certs\SectigoPublicServerAuthenticationCAOVR36.pem;certs" ^
    gui_app.py

if %ERRORLEVEL% neq 0 (
    echo [-] Build gagal.
    exit /b %ERRORLEVEL%
)

echo.
echo [+] Build selesai: dist\ITS-IPD-Auto-Submit.exe
echo [!] File .exe ini tidak menyimpan cookie/settings Anda dan aman dibagikan ke pengguna lain.
exit /b 0
