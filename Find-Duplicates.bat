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
rem  Delayed expansion is OFF from here to the block at the end. With it
rem  on, a path pasted in with percent signs lost its "!": "D:\Wow! Photos"
rem  arrived as "D:\Wow Photos" and "!NAME!" became a variable's value.
rem  The block switches it on and reads every path late, which keeps the
rem  "!".
cd /d "%~dp0"

rem ----------------------------------------------------------------------
rem  Find-Duplicates.bat  -  the whole thing, once, on one folder.
rem
rem  Drag a folder onto this file (or double-click it to use the folder it
rem  sits in) and it runs all three stages in order, then opens the report.
rem  The per-stage .bat files still exist and still work; this is for the
rem  common case, which is "I have a folder of pictures, find the copies"
rem  and should not require knowing there are three stages at all.
rem
rem  The embedding stage is OPTIONAL and this says so rather than failing:
rem  without PyTorch the scan still finds duplicates by pixels, it just
rem  loses the semantic tier that catches recoloured and heavily cropped
rem  copies. So a machine with only Pillow and numpy gets a working tool,
rem  and is told what it is missing instead of being stopped by it.
rem
rem  Nothing is ever deleted here. The last stage writes a list and a
rem  separate recycler, and that recycler asks before it touches anything.
rem ----------------------------------------------------------------------

if not defined TARGET set "TARGET=%~dp0."
rem a trailing backslash (a dragged drive root, "D:\") would escape the
rem closing quote when passed on; "D:\." names the same folder and is safe
if "%TARGET:~-1%"=="\" set "TARGET=%TARGET%."

set "PROBE=from PIL import Image, ImageOps; Image.new('RGB',(2,2)).convert('L')"
rem  Functional, not name-only: _pick-python.bat requires it. A gutted
rem  install (folders survive, files deleted) still IMPORTS fine as an
rem  empty namespace package, and that has fooled this toolkit before.
rem  Same probe Embed-Images.bat and imgdedup.sh already use.
set "TPROBE=from PIL import Image; import torch, transformers; assert torch.__file__ and transformers.__file__; torch.zeros(1)"

rem  The folder is read late, as !TOOLDIR!. The loop puts its name in for
rem  "%%F" first, so a "%%F" in the folder's own path (a folder named
rem  "100%%Fun") is left as it is. Written with percent signs it was
rem  replaced too, and every file was reported missing. The bare name in
rem  the current folder would not do: cmd cannot change into a network path
rem  (\\server\share), so the cd above fails there.
setlocal EnableDelayedExpansion
for %%F in (collect-image-inventory.py analyze-inventory.py _pick-python.bat) do (
    if not exist "!TOOLDIR!%%F" (
        echo [FAIL] %%F was not found next to this .bat.
        echo        Keep the whole folder together.
        echo.
        pause
        if defined IMGDEDUP_DROP exit 1
        exit /b 1
    )
)
endlocal

call "%%TOOLDIR%%_pick-python.bat" "%PROBE%"

rem  From here to the end this file is ONE block. cmd does not load a batch
rem  file: it keeps a byte offset and reads the next line from disk each
rem  time it needs one. A launcher replaced while it waited (an update
rem  unpacked over the folder is enough) was read on from the old offset
rem  in the new text: the scan started a second time, once with no folder
rem  at all, and a piece of a line ran as a command. cmd reads a block
rem  whole before it runs any of it, so from here on nothing is read from
rem  this file again, whatever it waits on: Python, the setup question or
rem  "Press any key". The helper that picks a Python is a file of its own
rem  and is still read line by line while it probes.
rem
rem  A value written with percent signs is pasted into a block when the
rem  block is read, before Python has run. So the exit code and the Python
rem  chosen for each stage are read late, as !NAME!, with delayed expansion
rem  on. Read late, a value is never parsed again: a folder name passes
rem  with every "!", percent sign, caret, "&" and ")" it holds.
rem
rem  Delayed expansion is off at every call of a helper that picks a
rem  Python. Those helpers set PYTHON_CMD in this file's own scope and run
rem  their probes with whatever is switched on here, and with delayed
rem  expansion on they would lose every "!" in a path.
rem
rem  Every way out is the LAST command of its branch, which is why the
rem  stages nest instead of following one another. An "exit /b 5" with any
rem  command after it in the same block ended "cmd /c" with exit code 0,
rem  whether or not that command ran. A run started from Explorer ends
rem  with "exit" for the reason the header gives: nothing after a split
rem  can run.
rem
rem  Every failure test is "not 0": a native crash ends with a NEGATIVE
rem  exit code (0xC0000005 is -1073741819), which "if errorlevel 1" reads
rem  as success. A crashed scan once went on to embed and analyze half an
rem  inventory, exit 0. Collect's 3 is its "no images in this folder":
rem  nothing to compare.
rem
rem  The pick for stage 2 clears PYTHON_CMD when no Python has PyTorch. So
rem  its result is kept as TORCH_CMD, and the interpreter that passed the
rem  Pillow probe is picked again straight after: stage 3 needs it whether
rem  or not stage 2 runs. Both picks come before the embedder starts, as
rem  they always have. The copy is made in a setlocal with delayed
rem  expansion on, to read the value late, and the second pick in one with
rem  it off, for the helper. Nothing set in them is needed after the exit.
rem
rem  Stage 3 is given the FOLDER, not a file name: a second scan of a
rem  folder is written to image-inventory-2.jsonl, and naming
rem  image-inventory.jsonl here made every re-run embed and analyze the
rem  first scan - stale results, over the user's edited list, and in a
rem  copied folder a recycler aimed at the original. Given a folder, both
rem  stages take the newest inventory. The report's name moves with it,
rem  so analyze opens the one it wrote.
rem
rem  Ctrl+C: cmd asks "Terminate batch job (Y/N)?" when it next reads a
rem  line of this file. That used to be straight after the stage. Now the
rem  stage's own "Aborted" line stays on screen and the block goes on: a
rem  stage stopped that way counts as failed, except the optional stage 2,
rem  after which stage 3 still starts and a second Ctrl+C stops it. cmd
rem  asks its question only at the very end, after "Press any key", and
rem  not at all in a run started from Explorer.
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

        echo ======================================================================
        echo   1 of 3   Scanning the folder
        echo ======================================================================
        !PYTHON_CMD! "!TOOLDIR!collect-image-inventory.py" "!TARGET!"
        set "EXIT_CODE=!ERRORLEVEL!"
        if !EXIT_CODE! equ 3 (
            echo.
            echo No images in this folder - nothing to compare.
            echo.
            pause
            if defined IMGDEDUP_DROP exit 0
            exit /b 0
        ) else if !EXIT_CODE! neq 0 (
            echo.
            echo Stage failed. The later stages were not run.
            echo.
            pause
            if defined IMGDEDUP_DROP exit !EXIT_CODE!
            exit /b !EXIT_CODE!
        ) else (
            endlocal

            echo.
            echo ======================================================================
            echo   2 of 3   Reading the pictures with CLIP  ^(optional^)
            echo ======================================================================
            call "%%TOOLDIR%%_pick-python.bat" "%TPROBE%"
            setlocal EnableDelayedExpansion
            set "TORCH_CMD="
            if defined PYTHON_CMD set "TORCH_CMD=!PYTHON_CMD!"
            setlocal DisableDelayedExpansion
            call "%%TOOLDIR%%_pick-python.bat" "%PROBE%"
            setlocal EnableDelayedExpansion
            if defined TORCH_CMD (
                !TORCH_CMD! "!TOOLDIR!embed-images.py" "!TARGET!"
                if !ERRORLEVEL! neq 0 (
                    echo.
                    echo [skip] Embedding did not finish. Continuing with pixels only.
                )
            ) else (
                echo PyTorch not installed for this Python - stage skipped.
                echo Pixel comparison still runs. Without CLIP, recoloured and heavily
                echo cropped copies are not detected. Run Check-Image-Tools.bat to add it.
            )

            echo.
            echo ======================================================================
            echo   3 of 3   Comparing and writing the report
            echo ======================================================================
            set "IMGDEDUP_OPEN_REPORT=1"
            !PYTHON_CMD! "!TOOLDIR!analyze-inventory.py" "!TARGET!"
            set "EXIT_CODE=!ERRORLEVEL!"
            if !EXIT_CODE! neq 0 (
                echo.
                echo Stage failed. The later stages were not run.
                echo.
                pause
                if defined IMGDEDUP_DROP exit !EXIT_CODE!
                exit /b !EXIT_CODE!
            ) else (
                echo.
                pause
                if defined IMGDEDUP_DROP exit 0
                exit /b 0
            )
        )
    )
)
