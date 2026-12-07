@echo off
rem  Explorer quotes a dropped path only when it contains a space, so cmd
rem  splits "D:\Photos&Videos" at the "&" (and "D:\Paris,2019" at the
rem  comma) before this file starts: %1 is D:\Photos, a DIFFERENT folder,
rem  which then got scanned - and "Videos" runs as a command after it. The
rem  untouched command line is kept for the Python side, which takes the
rem  real path from it (IMGDEDUP_RAWCMD), and a run started from Explorer
rem  ends with "exit", so nothing after the split can run. It is read with
rem  delayed expansion on, which is switched off again at once: on, it
rem  eats every "!" in a path.
setlocal EnableExtensions EnableDelayedExpansion
set "IMGDEDUP_RAWCMD=!cmdcmdline!"
set "IMGDEDUP_DROP="
rem  Substitutions work on the COPY: one on cmdcmdline itself rewrites
rem  cmdcmdline in place, and the next comparison reads the altered text.
set "_IMG_A=!IMGDEDUP_RAWCMD:%~nx0=!"
set "_IMG_B=!IMGDEDUP_RAWCMD: /c =!"
if not "!_IMG_A!"=="!IMGDEDUP_RAWCMD!" if not "!_IMG_B!"=="!IMGDEDUP_RAWCMD!" set "IMGDEDUP_DROP=1"
setlocal EnableExtensions DisableDelayedExpansion
rem  "call" expands its line twice, so a toolkit folder with "%" or "^" in
rem  its name broke every helper call. The helpers are called through this
rem  variable, written %%TOOLDIR%% so the second pass inserts it untouched.
set "TOOLDIR=%~dp0"
rem  A relative path means the folder it was typed in: made absolute here,
rem  before the cd below moves away from it.
set "TARGET="
if not "%~1"=="" set "TARGET=%~f1"
cd /d "%~dp0"

rem ----------------------------------------------------------------------
rem  Collect-Image-Inventory.bat
rem  Scans the folder this .bat sits in, or drag a folder onto it.
rem  READ-ONLY for your pictures: it writes its own image-inventory*.jsonl
rem  files and changes nothing else.
rem  Interpreter choice is delegated to _pick-python.bat so that every
rem  launcher in this folder agrees on which Python to use.
rem ----------------------------------------------------------------------

set "SCRIPT=%~dp0collect-image-inventory.py"
set "PROBE=from PIL import Image, ImageOps; Image.new('RGB',(2,2)).convert('L')"
rem a trailing backslash (e.g. a dragged drive root "D:\") would escape the
rem closing quote when passed on; "D:\." names the same folder and is safe.
rem The test sits below its own "if not defined" line. On the same line as
rem an "if defined" it ran with no argument too: cmd expands and parses a
rem whole line before running any of it, and the substring of an empty
rem TARGET is text it cannot parse, so every double-click start died here
rem with "The syntax of the command is incorrect." before printing a word.
if not defined TARGET goto :target_ready
if "%TARGET:~-1%"=="\" set "TARGET=%TARGET%."
:target_ready

rem  Every way out of this file is the same two lines: "exit" for a run
rem  started from Explorer, "exit /b" for one typed at a prompt. A drop
rem  split at "&" leaves the rest of the name on cmd's line, and cmd runs
rem  it as a command once this file returns: a "no Python" run on a folder
rem  named "Tom&Jerry" went on to run "Jerry". The two lines sit inside
rem  the block that waits for the key, so nothing is read from this file
rem  after a wait: see Find-Duplicates.bat.
if not exist "%SCRIPT%" (
    echo [FAIL] collect-image-inventory.py was not found next to this .bat.
    echo        Keep the whole folder together.
    echo.
    pause
    if defined IMGDEDUP_DROP exit 1
    exit /b 1
)
if not exist "%~dp0_pick-python.bat" (
    echo [FAIL] _pick-python.bat is missing from this folder.
    echo.
    pause
    if defined IMGDEDUP_DROP exit 1
    exit /b 1
)

call "%%TOOLDIR%%_pick-python.bat" "%PROBE%"

rem  One block from here to the end, with every value read late as !NAME!:
rem  see Find-Duplicates.bat. When no interpreter can run this stage the
rem  shared handler offers setup, which detects the GPU and asks before
rem  installing. It is called before delayed expansion goes on.
(
    if not defined PYTHON_CMD call "%%TOOLDIR%%_offer-setup.bat" "%PROBE%"
    if not defined PYTHON_CMD (
        pause
        if defined IMGDEDUP_DROP exit 1
        exit /b 1
    ) else (
        setlocal EnableDelayedExpansion
        echo Using !PYTHON_CMD!
        echo.
        if defined TARGET (
            !PYTHON_CMD! "!SCRIPT!" "!TARGET!"
        ) else (
            !PYTHON_CMD! "!SCRIPT!"
        )
        set "EXIT_CODE=!ERRORLEVEL!"
        echo.
        pause
        if defined IMGDEDUP_DROP exit !EXIT_CODE!
        exit /b !EXIT_CODE!
    )
)
