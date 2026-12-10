@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  python -X utf8 -m bender.studio --desktop-transfer --open
) else (
  py -3 -X utf8 -m bender.studio --desktop-transfer --open
)
set "BENDER_RESULT=%ERRORLEVEL%"
if not "%BENDER_RESULT%"=="0" pause
exit /b %BENDER_RESULT%
