@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=.venv\Scripts\python.exe"
if /i not "%~1"=="--check" if exist "%PY%" (
  "%PY%" -c "import socket; s=socket.socket(); s.settimeout(1); raise SystemExit(s.connect_ex(('127.0.0.1',8765)) != 0)"
  if not errorlevel 1 goto launch
)
where uv >nul 2>nul
if errorlevel 1 (
  echo Instalujem uv ^(spravca Pythonu^)...
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)
rem ONNX Runtime zdiela rovnake subory pre vsetky varianty. Pouzi prave jeden.
set "RUNTIME=cpu"
if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" (
  powershell -NoProfile -NonInteractive -Command "if ((Get-Command nvidia-smi -ErrorAction SilentlyContinue) -and ((nvidia-smi) -match 'CUDA.*Version:\s*(1[3-9]|[2-9][0-9])\.')) { exit 2 }; if ((Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue).Name -match 'Intel|AMD|Radeon|NVIDIA') { exit 1 }; exit 0"
  if errorlevel 2 (
    set "RUNTIME=cuda"
  ) else if errorlevel 1 (
    set "RUNTIME=directml"
  )
)
if /i "%PLATESMANIA_RUNTIME%"=="cpu" set "RUNTIME=cpu"
if /i "%PLATESMANIA_RUNTIME%"=="directml" set "RUNTIME=directml"
if /i "%PLATESMANIA_RUNTIME%"=="cuda" set "RUNTIME=cuda"
:sync
echo ONNX Runtime - %RUNTIME%
uv sync --locked --no-default-groups --group %RUNTIME%
if errorlevel 1 goto fallback
"%PY%" -c "import onnxruntime; print('ONNX', onnxruntime.__version__, onnxruntime.get_available_providers())"
if errorlevel 1 goto fallback
if /i "%~1"=="--check" exit /b 0
"%PY%" -c "from pathlib import Path; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); ok=Path(p.chromium.executable_path).is_file(); p.stop(); raise SystemExit(0 if ok else 1)"
if errorlevel 1 (
  echo Prvé spustenie: instalujem prehliadac pre nahravanie...
  "%PY%" -m playwright install chromium
)
:launch
"%PY%" -m app.main
if errorlevel 1 pause
exit /b

:fallback
if "%RUNTIME%"=="cpu" (
  echo Instalacia zlyhala. Skontrolujte pripojenie a miesto na disku.
  if /i not "%~1"=="--check" pause
  exit /b 1
)
echo GPU nie je dostupne. Skusam verziu pre CPU.
set "RUNTIME=cpu"
goto sync
