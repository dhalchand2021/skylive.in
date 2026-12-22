@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
if not exist "clients\target\debug\freefall-windows.exe" (
    cargo build --locked --manifest-path clients\Cargo.toml -p freefall-windows --bin freefall-windows
    if errorlevel 1 goto setup
)
set "PYTHONPATH=%CD%\src"
start "" ".venv\Scripts\pythonw.exe" -m clients.windows.desktop
popd
exit /b 0

:setup
echo Freefall needs its Python environment and Windows client.
echo See the Windows desktop section in README.md for setup commands.
popd
pause
exit /b 1
