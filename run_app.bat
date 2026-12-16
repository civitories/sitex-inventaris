@echo off
cd /d "%~dp0"
echo ============================================================
echo   Menjalankan SiteX Inventaris (Web Laptop & Mobile / HP)
echo   Port default: 5002
echo ============================================================
if exist "C:\Users\Admin\AppData\Local\Python\bin\python.exe" (
    "C:\Users\Admin\AppData\Local\Python\bin\python.exe" app.py
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        python app.py
    ) else (
        py app.py
    )
)
if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Gagal menjalankan aplikasi. Pastikan Python terpasang.
    pause
)
