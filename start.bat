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

rem --- Local single-user mode by default: open the page, no invite code. -----
rem     To turn accounts back on, set this before running:
rem         set YINGFENG_AUTH_ENABLED=1
if not defined YINGFENG_AUTH_ENABLED set "YINGFENG_AUTH_ENABLED=0"
if not defined YINGFENG_INVITE_CODE set "YINGFENG_INVITE_CODE=YF-LOCAL-2026"

rem --- Prefer the bundled Python 3.14: it already has flask installed. ------
rem     Override with:  set YF_PYTHON=C:\Path\To\python.exe
if not defined YF_PYTHON set "YF_PYTHON=E:\Python3.14.7\pythonanzhaung\python.exe"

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
rem     The Python on PATH has no flask, so use 3.14 first; if it is missing,
rem     fall back to an absolute path resolved from PATH (so quoting works).
set "PY="
if exist "%YF_PYTHON%" set "PY=%YF_PYTHON%"
if not defined PY (
  for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
)
if not defined PY (
  for /f "delims=" %%P in ('where py 2^>nul') do if not defined PY set "PY=%%P"
)
if not defined PY goto nopython

rem --- 3. Expose the bundled .deps and the app folder to Python. ------------
set "PYTHONPATH=%CD%\.deps;%CD%;%PYTHONPATH%"

rem --- 4. Single-process mode: the debug reloader starts a second process ---
rem     that trips the port guard in app.py and exits. Force it off here. ----
set "YINGFENG_DEBUG=0"

rem --- 5. Start the server (this window must stay open). --------------------
echo Starting server... keep this window open, press Ctrl+C to stop.
echo   Python: %PY%
echo.
"%PY%" app.py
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
echo ERROR: No usable Python interpreter found.
echo Expected: %YF_PYTHON%
echo Or set YF_PYTHON to your Python 3.14 exe, then run start.bat again.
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
