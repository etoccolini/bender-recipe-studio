@echo off
setlocal
cd /d "%~dp0"
if not exist "runtime\win-x64\node.exe" (
  echo Estrai tutti i file del pacchetto Bender in una cartella, poi riapri questo file.
  pause
  exit /b 1
)
set "BENDER_ACTION=upload"
if /i "%~1"=="recover" set "BENDER_ACTION=recover"
where py >nul 2>nul
if errorlevel 1 (
  python -X utf8 -m bender %BENDER_ACTION% fixtures\chili-con-carne-gourmet.json
) else (
  py -3 -X utf8 -m bender %BENDER_ACTION% fixtures\chili-con-carne-gourmet.json
)
set "BENDER_RESULT=%ERRORLEVEL%"
echo.
pause
exit /b %BENDER_RESULT%
