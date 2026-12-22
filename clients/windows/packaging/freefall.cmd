@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Freefall
set "CLIENT=%~dp0bin\freefall-windows.exe"
set "ERRORLEVEL="
set "FREEFALL_OWNER_TOKEN="
set "FREEFALL_OWNER_BRAIN="

echo Windows preview: Freefall plans each task and shows what it would do.
echo It does not click or type yet.
echo.
if not exist "%CLIENT%" goto no_client
rem The foreground client owns the prompt and the bundled brain's stdin.
"%CLIENT%" --start-menu
set "CODE=%errorlevel%"
if "%CODE%"=="0" exit /b 0
if "%CODE%"=="3" goto other_freefall
echo Freefall exited with code %CODE%:
echo   "%CLIENT%"
goto stop

:other_freefall
echo Freefall is already running. Close the other Freefall window first.
goto stop

:no_client
echo Freefall cannot start: the Windows client is missing:
echo   "%CLIENT%"
echo Reinstall Freefall to put it back.

:stop
pause
exit /b 1
