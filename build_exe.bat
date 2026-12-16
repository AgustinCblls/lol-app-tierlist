@echo off
title Compilador de LoL Companion
cd /d "%~dp0"

echo =======================================================
echo       Compilando LoL Companion a Ejecutable (.exe)
echo =======================================================
echo.

call "%~dp0setup_env.bat" || (pause & exit /b 1)

rem Si LoLCompanion.exe está abierto, Windows bloquea los archivos .pyd dentro de dist\LoLCompanion
tasklist /fi "imagename eq LoLCompanion.exe" 2>nul | find /i "LoLCompanion.exe" >nul
if %ERRORLEVEL% EQU 0 (
    echo [i] Cerrando instancia abierta de LoLCompanion.exe para poder recompilar...
    taskkill /f /im LoLCompanion.exe >nul 2>&1
    timeout /t 2 /nobreak >nul
)

".venv\Scripts\python.exe" -m PyInstaller --noconfirm LoLCompanion.spec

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
