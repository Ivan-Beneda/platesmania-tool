@echo off
rem Všetky testy, zostavenie inštalátora a jeho skúšobná inštalácia. Výsledok aj výpisy zostanú v priečinku dist.
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PY=.venv\Scripts\python.exe"
set "READY=1"
"%PY%" tests\run_all.py || set "READY="
"%PY%" tools\build_release.py && "%PY%" tools\verify_release.py || set "READY="
echo.
if defined READY (echo HOTOVO. Inštalátor je v priečinku dist.) else echo CHYBA. Podrobnosti sú vyššie a v priečinku dist.
pause
