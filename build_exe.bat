@echo off
title Compilador de LoL Companion
cd /d "%~dp0"

echo =======================================================
echo       Compilando LoL Companion a Ejecutable (.exe)
echo =======================================================
echo.

call "%~dp0setup_env.bat" || (pause & exit /b 1)

".venv\Scripts\python.exe" -m PyInstaller --noconfirm --onedir --windowed --name "LoLCompanion" ^
    --add-data "gui;gui" ^
    --add-data "champions_cache.json;." ^
    --add-data "champions_folder_cache.json;." ^
    app_gui.py

if %ERRORLEVEL% EQU 0 (
    rem La configuración (atajo y API keys) vive en %APPDATA%\LoLCompanion: no se copia nada al .exe
    rem build\ es una carpeta intermedia de PyInstaller: su .exe no funciona, asi que se borra
    if exist "build" rmdir /s /q "build"
    echo.
    echo =======================================================
    echo       [OK] Compilacion completada exitosamente!
    echo       El ejecutable se encuentra en:
    echo       dist\LoLCompanion\LoLCompanion.exe
    echo =======================================================
) else (
    echo.
    echo [!] Hubo un error durante la compilacion. Revisa los mensajes anteriores.
)

pause
