@echo off
rem ----------------------------------------------------------------------
rem  _offer-setup.bat  -  shared "you are missing something" handler
rem
rem  Every stage launcher calls THIS when _pick-python.bat found no
rem  interpreter that can actually run its stage. One place, so the four
rem  of them cannot drift apart again - and the thing that CHANGES the
rem  machine is the last place to allow that.
rem
rem  It never installs anything itself: it finds a Python and hands off to
rem  _setup.py, which detects the GPU, asks which PyTorch build you want,
rem  and shows every command before running it.
rem
rem  Usage:  call "%%TOOLDIR%%_offer-setup.bat" "<probe code>"
rem  On return PYTHON_CMD is set if the stage can now run.
rem
rem  No setlocal around the file: PYTHON_CMD must survive back into the
rem  caller. The one setlocal below, around the answer, is closed again
rem  before the re-probe sets PYTHON_CMD.
rem ----------------------------------------------------------------------
set "_OS_PROBE=%~1"
set "_OS_PY="
if not defined TOOLDIR set "TOOLDIR=%~dp0"

rem  A Python counts only if it RUNS. "where python" also finds the
rem  Microsoft Store stub that stock Windows ships with no Python at all,
rem  and a new user was told "A Python is installed" and handed a command
rem  that could not work. Exactly 0 passes: a crash exits below zero.
rem  The override is held to the same test. Taken on trust, one naming a
rem  file that does not exist gave the same false "A Python is installed"
rem  and a setup command that could not start.
if not defined IMGDEDUP_PYTHON goto :os_launcher
rem  A batch file is never run as the Python: see _pick-python.bat.
set "_OS_OV=%IMGDEDUP_PYTHON:"=%"
if not defined _OS_OV goto :os_launcher
if /i "%_OS_OV:~-4%"==".bat" goto :os_launcher
if /i "%_OS_OV:~-4%"==".cmd" goto :os_launcher
"%IMGDEDUP_PYTHON:"=%" -c "import sys" >nul 2>&1
if errorlevel 0 if not errorlevel 1 set _OS_PY="%IMGDEDUP_PYTHON:"=%"
:os_launcher
rem  "py -3" only when "py -0" lists some Python 3, and "where py" before
rem  the pipe: see _pick-python.bat.
if defined _OS_PY goto :os_path
where py >nul 2>&1
if errorlevel 1 goto :os_path
py -0 <nul 2>nul | findstr /r /c:"^ -V:3\.[0-9]" /c:"^ -3\.[0-9]" >nul
if errorlevel 1 goto :os_path
py -3 -c "import sys" <nul >nul 2>&1
if errorlevel 0 if not errorlevel 1 set "_OS_PY=py -3"
:os_path
set "_OS_EXT="
set "_OS_SEEN="
for /f "delims=" %%P in ('where python 2^>nul') do if not defined _OS_SEEN (
    set "_OS_SEEN=1"
    set "_OS_EXT=%%~xP"
)
if /i "%_OS_EXT%"==".bat" goto :os_picked
if /i "%_OS_EXT%"==".cmd" goto :os_picked
if not defined _OS_PY (
    python -c "import sys" >nul 2>&1
    if errorlevel 0 if not errorlevel 1 set "_OS_PY=python"
)
:os_picked

if not defined _OS_PY (
    rem No Python at all - nothing to install INTO. Show what each said.
    call "%%TOOLDIR%%_why-no-python.bat" "%_OS_PROBE%"
    exit /b 1
)

if not exist "%~dp0_setup.py" (
    echo.
    echo [FAIL] _setup.py is missing from this folder - keep the toolkit
    echo        together, or run Check-Image-Tools.bat for manual commands.
    echo.
    exit /b 1
)

echo.
echo ======================================================================
echo  A Python is installed, but this stage is missing some packages.
echo.
echo  Setup can install them. It detects your GPU (NVIDIA / AMD / Intel),
echo  asks which PyTorch build you want, and shows every command before
echo  running it - nothing is installed without your say-so.
echo ======================================================================
echo.
set "_OS_ANS="
set "_OS_SETUP=%~dp0_setup.py"
rem  One block from the question to the end, so that nothing is read from
rem  this file after a wait: see Find-Duplicates.bat. The answer and the
rem  setup command are read late, as !NAME!. That also keeps a typed quote
rem  out of the comparison: read with percent signs, a lone double quote
rem  unbalanced it, and the whole launcher died with "The syntax of the
rem  command is incorrect." Quotes still come out of the answer first, so
rem  a quoted Y counts, and only when there is an answer to take them out
rem  of. Delayed expansion is off again before the re-probe, which calls
rem  a helper.
(
    set /p _OS_ANS="Run setup now? (Y/N): "
    setlocal EnableDelayedExpansion
    if defined _OS_ANS set "_OS_ANS=!_OS_ANS:"=!"
    set "_OS_GO="
    if /I "!_OS_ANS!"=="Y" set "_OS_GO=1"
    if /I "!_OS_ANS!"=="YES" set "_OS_GO=1"
    if not defined _OS_GO (
        echo.
        echo Skipped. You can run it any time:
        echo    !_OS_PY! "!_OS_SETUP!"
        echo.
        exit /b 1
    ) else (
        !_OS_PY! "!_OS_SETUP!"
        endlocal
        echo.
        call "%%TOOLDIR%%_pick-python.bat" "%_OS_PROBE%"
        if defined PYTHON_CMD (
            echo Setup finished - continuing.
            echo.
            exit /b 0
        ) else (
            echo.
            echo Still not runnable. Run Check-Image-Tools.bat for a full report.
            echo.
            exit /b 1
        )
    )
)
