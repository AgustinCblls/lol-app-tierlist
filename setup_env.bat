@echo off
rem Prepara el entorno virtual .venv del proyecto (lo usan run_app.bat y build_exe.bat).
rem Lo crea si falta o si el Python con el que se creo ya no existe, e instala las
rem dependencias cuando requirements.txt cambia.
cd /d "%~dp0"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"

if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import sys" >nul 2>&1
    if errorlevel 1 (
        echo [*] El entorno .venv apunta a un Python que ya no existe. Se vuelve a crear...
        rmdir /s /q ".venv"
    )
)

if not exist "%VENV_PY%" (
    echo [*] Creando entorno virtual .venv...
    py -3 -m venv .venv >nul 2>&1 || python -m venv .venv
    if not exist "%VENV_PY%" (
        echo [!] No se encontro Python. Instalalo desde https://www.python.org/downloads/ y vuelve a intentarlo.
        exit /b 1
    )
    if exist ".venv\requirements.installed" del ".venv\requirements.installed"
)

fc /b "requirements.txt" ".venv\requirements.installed" >nul 2>&1
if errorlevel 1 (
    echo [*] Instalando dependencias...
    "%VENV_PY%" -m pip install --disable-pip-version-check -q -r requirements.txt
    if errorlevel 1 (
        echo [!] Fallo la instalacion de dependencias.
        exit /b 1
    )
    copy /y "requirements.txt" ".venv\requirements.installed" >nul
)
exit /b 0
