@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  echo Trascina un file JSON esportato dal ricettario sopra questo file.
  pause
  exit /b 1
)
where py >nul 2>nul
if errorlevel 1 (
  python -X utf8 -m bender upload "%~f1"
) else (
  py -3 -X utf8 -m bender upload "%~f1"
)
set "BENDER_RESULT=%ERRORLEVEL%"
pause
exit /b %BENDER_RESULT%
