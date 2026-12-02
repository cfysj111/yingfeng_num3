@echo off
rem ---------------------------------------------------------------------------
rem  Yingfeng #3 - Context Word Memory  /  launcher
rem
rem  IMPORTANT: keep this file pure ASCII with CRLF line endings.
rem  cmd.exe mis-parses UTF-8 text inside .bat files, which used to make this
rem  script die on its own echo lines before python was ever started.
rem ---------------------------------------------------------------------------
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

if "%~1"=="" (set "PORT=5175") else (set "PORT=%~1")
set "URL=http://127.0.0.1:%PORT%/"

rem --- v2.0: account mode is on by default. Override before running to go back:
rem     set YINGFENG_AUTH_ENABLED=0
if not defined YINGFENG_AUTH_ENABLED set "YINGFENG_AUTH_ENABLED=1"
if not defined YINGFENG_INVITE_CODE set "YINGFENG_INVITE_CODE=YF-LOCAL-2026"

echo ============================================================
echo   Yingfeng #3 - Context Word Memory
echo   Folder : %CD%
echo   URL    : %URL%
echo   Auth   : %YINGFENG_AUTH_ENABLED%   Invite: %YINGFENG_INVITE_CODE%
echo ============================================================
echo.

rem --- 1. Already running? Just open the browser and leave. ------------------
rem     Probe the TCP port, not /api/bootstrap: with accounts on, that URL
rem     answers 401 and an HTTP check would wrongly start a second server.
powershell -NoProfile -Command "$c = New-Object Net.Sockets.TcpClient; try { $c.Connect('127.0.0.1', %PORT%); $c.Close(); exit 0 } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 goto already

rem --- 2. Find a Python interpreter. ----------------------------------------
set "PY="
where python >nul 2>&1 && set "PY=python"
if not defined PY (
  where py >nul 2>&1 && set "PY=py -3"
)
if not defined PY goto nopython

rem --- 3. Start the server (this window must stay open). --------------------
echo Starting server... keep this window open, press Ctrl+C to stop.
echo.
%PY% app.py
if errorlevel 1 goto failed
echo.
echo Server stopped.
pause
exit /b 0


:already
echo A server is already running on port %PORT%.
echo Opening %URL% ...
start "" "%URL%"
exit /b 0


:nopython
echo.
echo ERROR: Python 3 was not found on PATH.
echo Install it from https://www.python.org/downloads/ and tick
echo "Add python.exe to PATH", then run:  pip install -r requirements.txt
echo.
pause
exit /b 1


:failed
echo.
echo ERROR: the server did not start - see the message above.
echo The usual cause is that port %PORT% is taken by another program.
echo Try another port:  start.bat 8000
echo.
pause
exit /b 1
