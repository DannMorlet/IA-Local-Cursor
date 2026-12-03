@echo off
setlocal
pushd "%~dp0"
if exist "%~dp0Matick.exe" (
    start "" "%~dp0Matick.exe"
    popd
    exit /b 0
)
popd
exit /b 1
